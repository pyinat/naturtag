"""Adapted from examples in Python & Qt6 by Martin Fitzpatrick"""

import threading
import warnings
import weakref
from logging import getLogger
from threading import RLock
from typing import Callable, Optional

from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QPropertyAnimation,
    QRunnable,
    QThread,
    QThreadPool,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtWidgets import QGraphicsOpacityEffect, QProgressBar
from shiboken6 import delete as shiboken_delete
from shiboken6 import isValid

logger = getLogger(__name__)


# TODO: For loading taxa, set/increase progress bar max once up front, instead of once per taxon
class ThreadPool(QThreadPool):
    """Thread pool that enqueues jobs to ber run from separate thread(s), and updates a progress
    bar.

    Result handlers should be passed to :py:meth:`schedule` or :py:meth:`schedule_paginator`, so
    they are connected before the job starts. A fast job may finish before the scheduling method
    returns, so handlers connected to the returned signals afterward may miss results.
    """

    def __init__(self, num_workers: int = 0, **kwargs):
        super().__init__(**kwargs)
        self.progress = ProgressBar()
        self._group_workers: dict[str, set[BaseWorker]] = {}
        self._group_lock = RLock()
        # Keep worker references until final signal delivery, so queued signals stay live
        self._live_workers: set[BaseWorker] = set()
        if num_workers:
            self.setMaxThreadCount(num_workers)

    def schedule(
        self,
        callback: Callable,
        priority: QThread.Priority = QThread.NormalPriority,
        total_results: Optional[int] = None,
        increment_length: bool = False,
        group: str | None = None,
        *,
        on_result: Callable | None = None,
        on_error: Callable | None = None,
        on_finished: Callable | None = None,
        **kwargs,
    ) -> 'WorkerSignals':
        """Schedule a task to be run by the next available worker thread

        Args:
            callback: Function to run in a worker thread
            priority: Queue priority
            total_results: Number of progress units to reserve for this task
            increment_length: Advance progress by the length of a list result
            group: Optional group name, for cancelling queued tasks with :py:meth:`cancel`
            on_result: Called with the callback's return value
            on_error: Called with any exception raised by the callback
            on_finished: Called after the task has finished, whether or not it succeeded
            kwargs: Keyword arguments for the callback
        """
        worker = Worker(callback, increment_length=increment_length, **kwargs)
        return self._start_worker(
            worker,
            priority,
            total_results,
            group,
            on_result=on_result,
            on_error=on_error,
            on_finished=on_finished,
        )

    def schedule_paginator(
        self,
        callback: Callable,
        priority: QThread.Priority = QThread.NormalPriority,
        total_results: Optional[int] = None,
        group: str | None = None,
        *,
        on_result: Callable | None = None,
        on_error: Callable | None = None,
        on_complete: Callable | None = None,
        on_finished: Callable | None = None,
        **kwargs,
    ) -> 'WorkerSignals':
        """Schedule a paginated task to be run by the next available worker thread

        Args:
            callback: Generator function that yields pages of results
            on_result: Called with each page of results
            on_error: Called with any exception raised by the callback
            on_complete: Called after all pages were yielded successfully
            on_finished: Called after the task has finished, whether or not it succeeded

        See :py:meth:`schedule` for other arguments.
        """
        worker = PaginatedWorker(callback, **kwargs)
        return self._start_worker(
            worker,
            priority,
            total_results,
            group,
            on_result=on_result,
            on_error=on_error,
            on_complete=on_complete,
            on_finished=on_finished,
        )

    def _start_worker(
        self,
        worker: 'BaseWorker',
        priority: QThread.Priority,
        total_results: Optional[int],
        group: str | None,
        **handlers: Callable | None,
    ) -> 'WorkerSignals':
        """Connect handlers, progress, and cleanup to a worker, and then start it"""
        signals = worker.signals
        for signal_name, handler in handlers.items():
            if handler is not None:
                getattr(signals, signal_name).connect(handler)
        signals.on_progress.connect(self.progress.advance)
        self._register_worker(worker, group)

        self.progress.add(total_results or 1)
        # start() releases the GIL, and then PySide adds a reference from the pool to the worker,
        # which is removed when the worker is deleted. If a fast worker finished and was deleted
        # before start() returned, that reference would never be removed. So the worker waits for
        # start() to return before running.
        worker.start_gate.clear()
        self.start(worker, priority.value)
        worker.start_gate.set()
        return signals

    def _register_worker(self, worker: 'BaseWorker', group: str | None):
        """Pin worker until its final signal is delivered, and track group membership.

        The cleanup callback only holds a weak reference to the worker, since a strong reference
        from a signal connection back to its own worker would keep both alive indefinitely.
        """
        worker.group = group
        self._live_workers.add(worker)
        if group is not None:
            with self._group_lock:
                self._group_workers.setdefault(group, set()).add(worker)

        worker_ref = weakref.ref(worker)
        pool_ref = weakref.ref(self)

        def cleanup():
            pool = pool_ref()
            if (w := worker_ref()) is not None and pool is not None and isValid(pool):
                pool._release_worker(w)

        # Connected last, so it runs after all other handlers for the final signal
        worker.signals.on_finished.connect(cleanup)

    def _release_worker(self, worker: 'BaseWorker'):
        """Stop tracking a worker, and release its callback, arguments, and signal connections"""
        self._live_workers.discard(worker)
        if worker.group is not None:
            with self._group_lock:
                group_workers = self._group_workers.get(worker.group)
                if group_workers is not None:
                    group_workers.discard(worker)
                    if not group_workers:
                        del self._group_workers[worker.group]
        worker.release()

    def _take_worker(self, worker: 'BaseWorker') -> bool:
        """Remove a worker from the queue, if it hasn't started yet, and release it"""
        if not isValid(worker) or not self.tryTake(worker):
            return False
        self._release_worker(worker)
        # A taken auto-delete runnable is owned by the caller, so it must be deleted explicitly
        shiboken_delete(worker)
        return True

    def cancel(self, group: str | None = None):
        """Cancel queued and running tasks, and adjust the progress bar.

        Queued tasks are removed and released. Running tasks are asked to stop, and remain
        tracked until their final signal is delivered.

        Args:
            group: If provided, only cancel tasks in this group. Otherwise cancel all tasks.
        """
        if group is not None:
            self._cancel_group(group)
            return
        if (active_threads := self.activeThreadCount()) > 0:
            logger.debug(f'Cancelling {active_threads} active threads')
        with self._group_lock:
            self._group_workers.clear()
        for worker in list(self._live_workers):
            if not self._take_worker(worker):
                worker.cancel()
        self.progress.reset()

    def _cancel_group(self, group: str):
        """Cancel only queued tasks belonging to a specific group."""
        with self._group_lock:
            workers = list(self._group_workers.get(group, ()))
        cancelled = sum(1 for w in workers if self._take_worker(w))
        if cancelled:
            logger.debug(f'Cancelled {cancelled}/{len(workers)} queued tasks in group {group!r}')
            self.progress.remove(cancelled)


class BaseWorker(QRunnable):
    """Base for all worker types. Subclasses must emit ``on_finished`` as their
    very last signal emission in ``run()``.

    The thread pool deletes the C++ runnable after ``run()`` returns. The Python wrapper stays
    alive while the pool tracks it, and its references are released after final signal delivery.
    """

    def __init__(self, callback: Callable, **kwargs):
        super().__init__()
        self.setAutoDelete(True)
        self.callback: Callable | None = callback
        self.kwargs = kwargs
        self.signals = WorkerSignals()
        self.group: str | None = None
        self._cancelled = False
        #: Cleared by the thread pool while the worker is being started; see ThreadPool._start_worker
        self.start_gate = threading.Event()
        self.start_gate.set()

    def cancel(self):
        """Request cancellation. A running PaginatedWorker will stop between pages."""
        self._cancelled = True

    def wait_for_start(self):
        """Wait until the thread pool has finished starting this worker"""
        if not self.start_gate.wait(timeout=5):
            logger.warning('Timed out waiting for worker start')

    def release(self):
        """Release the callback, its arguments, and all signal connections"""
        self.callback = None
        self.kwargs = {}
        signals = self.signals
        if isValid(signals):
            with warnings.catch_warnings():
                # PySide warns when disconnecting a signal that has no connections
                warnings.simplefilter('ignore', RuntimeWarning)
                for signal in (
                    signals.on_error,
                    signals.on_result_total,
                    signals.on_result,
                    signals.on_progress,
                    signals.on_complete,
                    signals.on_finished,
                ):
                    signal.disconnect()
            # Delete from the GUI thread's event loop, rather than wherever the last reference
            # happens to be dropped
            signals.deleteLater()


class Worker(BaseWorker):
    """A worker thread that takes a callback (and optional args/kwargs), and updates progress when
    done.
    """

    def __init__(self, callback: Callable, increment_length: bool = False, **kwargs):
        super().__init__(callback, **kwargs)
        self.increment_length = increment_length

    def run(self):
        self.wait_for_start()
        signals = self.signals
        try:
            result = self.callback(**self.kwargs)  # type: ignore[misc]
        except Exception as e:
            logger.warning('Worker error:', exc_info=True)
            if isValid(signals):
                signals.on_error.emit(e)
                signals.on_progress.emit(1)
        else:
            if isValid(signals):
                signals.on_result.emit(result)
                increment = len(result) if self.increment_length and isinstance(result, list) else 1
                signals.on_progress.emit(increment)
        finally:
            if isValid(signals):
                signals.on_finished.emit()


class PaginatedWorker(BaseWorker):
    """A worker thread that specifically handles paginated requests via iNatClient/iNatDbClient"""

    def run(self):
        self.wait_for_start()
        signals = self.signals
        try:
            for next_page in self.callback(**self.kwargs):  # type: ignore[misc]
                if self._cancelled or not isValid(signals):
                    return
                signals.on_result.emit(next_page)
                signals.on_progress.emit(len(next_page))
        except Exception as e:
            logger.warning('Worker error:', exc_info=True)
            if isValid(signals):
                signals.on_error.emit(e)
        else:
            if isValid(signals):
                signals.on_complete.emit()
        # Always consume the reserved progress slot. If pages were yielded, their advances may
        # already have exceeded the reservation, so this extra '1' just caps at max.
        finally:
            if isValid(signals):
                signals.on_progress.emit(1)
                signals.on_finished.emit()


class WorkerSignals(QObject):
    """Signals used by a worker thread (can't be set directly on a QRunnable)"""

    on_error = Signal(Exception)  #: Return exception info on error
    on_result_total = Signal(int)  #: Return total results
    on_result = Signal(object)  #: Return result on completion
    on_progress = Signal(int)  #: Increment progress bar
    on_complete = Signal()  #: Emitted when the worker has finished successfully
    on_finished = Signal()  #: Always the last signal emitted; used for lifecycle cleanup


class ProgressBar(QProgressBar):
    """Shared progress bar, updated by ThreadPool"""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.setMaximum(0)
        self.setValue(0)
        self.lock = RLock()

        self.reset_timer = QTimer()
        self.reset_timer.timeout.connect(self.reset)
        self.op_effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self.op_effect)
        self.anim = QPropertyAnimation(self.op_effect, b'opacity')
        self.anim.setEasingCurve(QEasingCurve.InOutCubic)

    @Slot(int)
    def add(self, amount: int = 1):
        if not isValid(self):
            return
        self.fadein()
        with self.lock:
            self.setMaximum(self.maximum() + amount)

    @Slot(int)
    def advance(self, amount: int = 1):
        if not isValid(self):
            return
        with self.lock:
            new_value = min(self.value() + amount, self.maximum())
            self.setValue(new_value)
            if new_value == self.maximum():
                self.schedule_reset()

    def remove(self, amount: int):
        """Decrease maximum by ``amount`` to account for cancelled tasks."""
        with self.lock:
            new_max = max(self.maximum() - amount, self.value())
            self.setMaximum(new_max)
            if self.value() == new_max:
                self.schedule_reset()

    def schedule_reset(self):
        """After a delay, if no new tasks have been added, reset and hide the progress bar"""
        if self.value() > 0:
            self.reset_timer.start(2000)
            self.fadeout()

    def reset(self):
        if not isValid(self):
            return
        logger.debug(f'{self.value()}/{self.maximum()} tasks complete')
        self.reset_timer.stop()
        self.setValue(0)
        self.setMaximum(0)

    def fadeout(self):
        self.anim.stop()
        self.anim.setEndValue(0)
        self.anim.setDuration(2000)
        self.anim.start()

    def fadein(self):
        if self.anim.currentValue() != 1 or self.reset_timer.isActive():
            self.reset_timer.stop()
            self.anim.stop()
            self.anim.setEndValue(1)
            self.anim.setDuration(500)
            self.anim.start()

    # def show(self):
    #     self.reset_timer.stop()
    #     self.op_effect.setOpacity(1)

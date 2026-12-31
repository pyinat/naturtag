"""Adapted from examples in Python & Qt6 by Martin Fitzpatrick"""

import threading
import warnings
import weakref
from functools import partial
from logging import getLogger
from time import monotonic
from typing import Callable, Iterator, Optional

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

from naturtag.constants import PoolName, Priority

NETWORK_THREADS = 4

logger = getLogger(__name__)


# TODO: For loading taxa, set/increase progress bar max once up front, instead of once per taxon
class ThreadPool(QThreadPool):
    """Thread pool that enqueues jobs to ber run from separate thread(s), and updates a progress
    bar.

    Jobs run on one of three pools:

    * ``main``: This pool, used for most jobs
    * ``network``: For downloading images. These can spend several seconds waiting on a rate limit,
      so they use separate threads to avoid holding up other jobs.
    * ``background``: A single thread with low priority, for long-running jobs (like thumbnail
      pre-caching). These aren't shown in the progress bar.

    Result handlers should be passed to :py:meth:`schedule` or :py:meth:`schedule_paginator`, so
    they are connected before the job starts. A fast job may finish before the scheduling method
    returns, so handlers connected to the returned signals afterward may miss results.

    Each job emits ``on_finished`` exactly once, including jobs that are cancelled before they
    start.

    The pool's bookkeeping (live workers, groups, and page chains) is only used from the GUI
    thread. Handlers connected to :py:class:`WorkerSignals` run there, since the signals object is
    created on the GUI thread.
    """

    def __init__(self, num_workers: int = 0, **kwargs):
        super().__init__(**kwargs)
        self.progress = ProgressBar()
        self.network = QThreadPool()
        self.network.setMaxThreadCount(NETWORK_THREADS)
        self.background = QThreadPool()
        self.background.setMaxThreadCount(1)
        self.background.setThreadPriority(QThread.LowPriority)

        self._group_workers: dict[str, set[BaseWorker]] = {}
        # Keep worker references until final signal delivery, so queued signals stay live
        self._live_workers: set[BaseWorker] = set()
        self._live_chains: set[PageChain] = set()
        # Incremented when progress is reset, so progress from older jobs is ignored
        self._progress_epoch = 0
        if num_workers:
            self.setMaxThreadCount(num_workers)

    def schedule(
        self,
        callback: Callable,
        priority: Priority = Priority.NORMAL,
        total_results: Optional[int] = None,
        increment_length: bool = False,
        group: str | None = None,
        *,
        pool: PoolName = 'main',
        track_progress: bool = True,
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
            pool: Thread pool to run on
            track_progress: Show the task in the progress bar
            on_result: Called with the callback's return value
            on_error: Called with any exception raised by the callback
            on_finished: Called after the task has finished, whether or not it succeeded, including
                if it was cancelled before it started
            kwargs: Keyword arguments for the callback
        """
        worker = Worker(callback, increment_length=increment_length, **kwargs)
        return self._start_worker(
            worker,
            priority,
            total_results,
            group,
            pool,
            track_progress=track_progress,
            on_result=on_result,
            on_error=on_error,
            on_finished=on_finished,
        )

    def schedule_paginator(
        self,
        callback: Callable,
        priority: Priority = Priority.NORMAL,
        total_results: Optional[int] = None,
        group: str | None = None,
        *,
        pool: PoolName = 'main',
        yield_between_pages: bool = False,
        on_result: Callable | None = None,
        on_error: Callable | None = None,
        on_complete: Callable | None = None,
        on_finished: Callable | None = None,
        **kwargs,
    ) -> 'WorkerSignals':
        """Schedule a paginated task to be run by the next available worker thread

        Args:
            callback: Generator function that yields pages of results
            yield_between_pages: Fetch each page in a separate task, so other queued tasks can run
                between pages instead of waiting for all pages
            on_result: Called with each page of results
            on_error: Called with any exception raised by the callback
            on_complete: Called after all pages were yielded successfully
            on_finished: Called after the task has finished, whether or not it succeeded, including
                if it was cancelled before it started

        See :py:meth:`schedule` for other arguments.
        """
        handlers = {
            'on_result': on_result,
            'on_error': on_error,
            'on_complete': on_complete,
            'on_finished': on_finished,
        }
        if yield_between_pages:
            chain = PageChain(self, callback, kwargs, priority, group, pool)
            self._live_chains.add(chain)
            chain.start(total_results or 1, **handlers)
            return chain.signals

        worker = PaginatedWorker(callback, **kwargs)
        return self._start_worker(
            worker, priority, total_results, group, pool, track_progress=True, **handlers
        )

    def _start_worker(
        self,
        worker: 'BaseWorker',
        priority: Priority,
        total_results: Optional[int],
        group: str | None,
        pool: PoolName = 'main',
        track_progress: bool = True,
        **handlers: Callable | None,
    ) -> 'WorkerSignals':
        """Connect handlers, progress, and cleanup to a worker, and then start it"""
        signals = worker.signals
        _connect_handlers(signals, handlers)
        worker.pool = self._get_pool(pool)
        if track_progress and pool != 'background':
            worker.progress = self.reserve_progress(total_results or 1)
            signals.on_progress.connect(worker.progress.advance)
        self._register_worker(worker, group)

        # start() releases the GIL, and then PySide adds a reference from the pool to the worker,
        # which is removed when the worker is deleted. If a fast worker finished and was deleted
        # before start() returned, that reference would never be removed. So the worker waits for
        # start() to return before running.
        worker.start_gate.clear()
        worker.pool.start(worker, int(priority))
        worker.start_gate.set()
        return signals

    def _get_pool(self, name: PoolName) -> QThreadPool:
        if name == 'network':
            return self.network
        elif name == 'background':
            return self.background
        return self

    @property
    def _all_pools(self) -> tuple[QThreadPool, ...]:
        return (self, self.network, self.background)

    def reserve_progress(self, amount: int) -> 'ProgressReservation':
        """Reserve progress bar units for a job"""
        return ProgressReservation(self, amount, self._progress_epoch)

    def _register_worker(self, worker: 'BaseWorker', group: str | None):
        """Pin worker until its final signal is delivered, and track group membership.

        The cleanup callback only holds a weak reference to the worker, since a strong reference
        from a signal connection back to its own worker would keep both alive indefinitely.
        """
        worker.group = group
        self._live_workers.add(worker)
        if group is not None:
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
        """Stop tracking a worker, settle its progress, and release its callback, arguments, and
        signal connections
        """
        if worker not in self._live_workers:
            return
        self._untrack_worker(worker)
        if worker.progress:
            worker.progress.finish(worker.succeeded)
        worker.release()

    def _untrack_worker(self, worker: 'BaseWorker'):
        """Stop tracking a worker and its group membership"""
        self._live_workers.discard(worker)
        if worker.group is None:
            return
        group_workers = self._group_workers.get(worker.group)
        if group_workers is not None:
            group_workers.discard(worker)
            if not group_workers:
                del self._group_workers[worker.group]

    def _take_worker(self, worker: 'BaseWorker') -> bool:
        """Remove a worker from its pool's queue, if it hasn't started yet, and release it.

        Its tracking, progress, callback, and arguments are released immediately. Its
        ``on_finished`` signal is emitted from the event loop, as for a worker that ran (rather
        than from inside the caller's ``cancel()``, which may still be iterating over other jobs).
        """
        if not isValid(worker) or worker.pool is None:
            return False
        try:
            taken = worker.pool.tryTake(worker)
        # The worker may have finished and been deleted by its pool since it was checked
        except RuntimeError:
            return False
        if not taken:
            return False
        self._untrack_worker(worker)
        if worker.progress:
            worker.progress.finish(succeeded=False)
        worker.release_callback()
        signals = worker.signals
        # A taken auto-delete runnable is owned by the caller, so it must be deleted explicitly
        shiboken_delete(worker)
        # The deleted worker isn't used again; the timer is dropped if the signals are deleted
        QTimer.singleShot(0, signals, partial(_emit_final_signal, signals))
        return True

    def cancel(self, group: str | None = None):
        """Cancel queued and running tasks (in all pools), and adjust the progress bar.

        Queued tasks are removed and released, and their ``on_finished`` handlers are called from
        the event loop. Running tasks are asked to stop, and remain tracked until their final
        signal is delivered. A running paginated task stops between pages; other running tasks
        finish normally.

        Args:
            group: If provided, only cancel tasks in this group. Otherwise cancel all tasks.
        """
        if group is not None:
            self._cancel_group(group)
            return
        if (active_threads := sum(pool.activeThreadCount() for pool in self._all_pools)) > 0:
            logger.debug(f'Cancelling {active_threads} active threads')
        for chain in list(self._live_chains):
            chain.cancel()
        self._group_workers.clear()
        for worker in list(self._live_workers):
            if not self._take_worker(worker):
                worker.cancel()
        # Any progress from jobs that are still running will be ignored
        self._progress_epoch += 1
        self.progress.reset()

    def _cancel_group(self, group: str):
        """Cancel tasks belonging to a specific group: remove queued tasks, and ask running tasks
        (and page chains) in the group to stop
        """
        for chain in [c for c in self._live_chains if c.group == group]:
            chain.cancel()
        workers = list(self._group_workers.get(group, ()))
        cancelled = 0
        for worker in workers:
            if self._take_worker(worker):
                cancelled += 1
            else:
                worker.cancel()
        if cancelled:
            logger.debug(f'Cancelled {cancelled}/{len(workers)} queued tasks in group {group!r}')

    def wait_for_done(self, timeout_ms: int | None = None) -> bool:
        """Wait for queued and running tasks in all pools to finish

        Args:
            timeout_ms: Maximum total time to wait. If not specified, there is no limit.

        Returns:
            ``True`` if all tasks finished
        """
        if timeout_ms is None:
            return all(pool.waitForDone() for pool in self._all_pools)
        deadline = monotonic() + timeout_ms / 1000
        return all(
            pool.waitForDone(max(0, round((deadline - monotonic()) * 1000)))
            for pool in self._all_pools
        )


class ProgressReservation:
    """Progress bar units reserved for a single job. Advances are capped at the job's own
    remaining units, so a job can't consume another job's reservation. When the job finishes,
    remaining units are either completed (on success) or removed (on error or cancellation).
    Progress from before the last progress bar reset is ignored.
    """

    def __init__(self, pool: ThreadPool, amount: int, epoch: int):
        self.pool = pool
        self.remaining = amount
        self.epoch = epoch
        pool.progress.add(amount)

    @property
    def is_current(self) -> bool:
        return isValid(self.pool) and self.epoch == self.pool._progress_epoch

    def advance(self, amount: int = 1):
        amount = min(amount, self.remaining)
        if amount <= 0 or not self.is_current:
            return
        self.remaining -= amount
        self.pool.progress.advance(amount)

    def finish(self, succeeded: bool):
        remaining, self.remaining = self.remaining, 0
        if remaining <= 0 or not self.is_current:
            return
        if succeeded:
            self.pool.progress.advance(remaining)
        else:
            self.pool.progress.remove(remaining)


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
        self.pool: QThreadPool | None = None  #: The pool this worker was started on
        self.progress: ProgressReservation | None = None
        self.succeeded = False  #: Set before the final signal, if the worker finished successfully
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
        self.release_callback()
        _release_signals(self.signals)

    def release_callback(self):
        """Release the callback and its arguments"""
        self.callback = None
        self.kwargs = {}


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
        else:
            self.succeeded = True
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
            self.succeeded = True
            if isValid(signals):
                signals.on_complete.emit()
        finally:
            if isValid(signals):
                signals.on_finished.emit()


class PageChain:
    """Runs a paginated callback one page per task, so other queued tasks can run between pages
    (instead of the whole paginator occupying a thread until it's done). Emits the same signals
    as a :py:class:`PaginatedWorker`, including exactly one ``on_finished`` at the end.
    """

    _END = object()

    def __init__(
        self,
        pool: ThreadPool,
        callback: Callable,
        kwargs: dict,
        priority: Priority,
        group: str | None,
        pool_name: PoolName,
    ):
        self.pool = pool
        self.signals = WorkerSignals()
        self.priority = priority
        self.group = group
        self.pool_name = pool_name
        # The generator body runs lazily in worker threads, one page at a time
        self._pages: Iterator | None = iter(callback(**kwargs))
        self._step: BaseWorker | None = None
        self._progress: ProgressReservation | None = None
        self._cancelled = False
        self._completed = False
        self._failed = False
        self._finished = False

    def start(self, total_results: int, **handlers: Callable | None):
        _connect_handlers(self.signals, handlers)
        if self.pool_name != 'background':
            self._progress = self.pool.reserve_progress(total_results)
        self._next()

    def cancel(self):
        """Stop after the current page. If the next page hasn't started yet, release its progress
        now. The taken page's ``on_finished`` is emitted from the event loop, which then finishes
        the chain.
        """
        self._cancelled = True
        if self._step is not None and self.pool._take_worker(self._step) and self._progress:
            self._progress.finish(succeeded=False)

    def _next(self):
        step = Worker(self._next_page)
        self._step = step
        self.pool._start_worker(
            step,
            self.priority,
            None,
            self.group,
            self.pool_name,
            track_progress=False,
            on_result=self._on_page,
            on_error=self._on_error,
            on_finished=self._on_step_finished,
        )

    def _next_page(self):
        if self._cancelled:
            return self._END
        return next(self._pages, self._END)  # type: ignore[arg-type]

    def _on_page(self, page):
        if page is self._END:
            self._completed = not self._cancelled
        elif not self._cancelled:
            self.signals.on_result.emit(page)
            if self._progress:
                self._progress.advance(len(page))

    def _on_error(self, exc: Exception):
        self._failed = True
        self.signals.on_error.emit(exc)

    def _on_step_finished(self):
        self._step = None
        if self._completed:
            self.signals.on_complete.emit()
            self._finish()
        elif self._failed or self._cancelled:
            self._finish()
        else:
            self._next()

    def _finish(self):
        if self._finished:
            return
        self._finished = True
        self._pages = None
        if self._progress:
            self._progress.finish(self._completed)
        self.signals.on_finished.emit()
        self.pool._live_chains.discard(self)
        self.signals.deleteLater()


def _emit_final_signal(signals: 'WorkerSignals'):
    """Emit ``on_finished`` for a worker that was cancelled before it started, and then release
    its signal connections
    """
    if isValid(signals):
        signals.on_finished.emit()
        _release_signals(signals)


def _release_signals(signals: 'WorkerSignals'):
    """Disconnect all of a worker's signals, and schedule the signals object for deletion"""
    if not isValid(signals):
        return
    with warnings.catch_warnings():
        # PySide warns when disconnecting a signal that has no connections
        warnings.simplefilter('ignore', RuntimeWarning)
        for signal in (
            signals.on_error,
            signals.on_result,
            signals.on_progress,
            signals.on_complete,
            signals.on_finished,
        ):
            signal.disconnect()
    # Delete from the GUI thread's event loop, rather than wherever the last reference happens to
    # be dropped
    signals.deleteLater()


def _connect_handlers(signals: 'WorkerSignals', handlers: dict[str, Callable | None]):
    """Connect each handler (if any) to the signal with the same name"""
    for signal_name, handler in handlers.items():
        if handler is not None:
            getattr(signals, signal_name).connect(handler)


class WorkerSignals(QObject):
    """Signals used by a worker thread (can't be set directly on a QRunnable)"""

    on_error = Signal(Exception)  #: Return exception info on error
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

        self.reset_timer = QTimer(self)
        self.reset_timer.timeout.connect(self.reset)
        # The opacity effect makes the bar render offscreen, so it's only enabled while fading
        self.op_effect = QGraphicsOpacityEffect(self)
        self.op_effect.setEnabled(False)
        self.setGraphicsEffect(self.op_effect)
        self.anim = QPropertyAnimation(self.op_effect, b'opacity')
        self.anim.setEasingCurve(QEasingCurve.InOutCubic)
        self.anim.finished.connect(self._on_fade_finished)

    @Slot(int)
    def add(self, amount: int = 1):
        if not isValid(self):
            return
        self.fadein()
        self.setMaximum(self.maximum() + amount)

    @Slot(int)
    def advance(self, amount: int = 1):
        if not isValid(self):
            return
        new_value = min(self.value() + amount, self.maximum())
        self.setValue(new_value)
        if new_value == self.maximum():
            self.schedule_reset()

    def remove(self, amount: int):
        """Decrease maximum by ``amount`` to account for cancelled tasks."""
        if not isValid(self):
            return
        new_max = max(self.maximum() - amount, self.value())
        self.setMaximum(new_max)
        if self.value() == new_max:
            self.schedule_reset()

    def schedule_reset(self):
        """After a delay, if no new tasks have been added, reset and hide the progress bar"""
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
        self.op_effect.setEnabled(True)
        self.anim.setEndValue(0)
        self.anim.setDuration(2000)
        self.anim.start()

    def fadein(self):
        if self.op_effect.isEnabled() or self.reset_timer.isActive():
            self.reset_timer.stop()
            self.anim.stop()
            self.anim.setEndValue(1)
            self.anim.setDuration(500)
            self.anim.start()

    def _on_fade_finished(self):
        """Disable the opacity effect once fully faded in"""
        if self.anim.endValue() == 1:
            self.op_effect.setEnabled(False)

    # def show(self):
    #     self.reset_timer.stop()
    #     self.op_effect.setOpacity(1)

"""Tests for naturtag.app.threadpool"""

import gc
import threading
import time
import weakref
from collections.abc import Callable
from unittest.mock import MagicMock

import pytest
from pytestqt.qtbot import QtBot
from shiboken6 import delete as shiboken_delete

from naturtag.app.threadpool import PaginatedWorker, ProgressBar, ThreadPool, Worker
from naturtag.constants import PoolName, Priority


def _make_paginator(pages):
    def callback():
        yield from pages

    return callback


def test_worker_run():
    callback = MagicMock(return_value=42)
    worker = Worker(callback)
    on_result = MagicMock()
    worker.signals.on_result.connect(on_result)

    worker.run()

    callback.assert_called_once()
    on_result.assert_called_once_with(42)


def test_worker_run__exception():
    err = ValueError('boom')
    callback = MagicMock(side_effect=err)
    worker = Worker(callback)
    on_error = MagicMock()
    on_result = MagicMock()
    worker.signals.on_error.connect(on_error)
    worker.signals.on_result.connect(on_result)

    worker.run()

    on_error.assert_called_once_with(err)
    on_result.assert_not_called()


def test_worker_run__on_progress_emitted():
    worker = Worker(MagicMock(return_value='ok'))
    on_progress = MagicMock()
    worker.signals.on_progress.connect(on_progress)

    worker.run()

    on_progress.assert_called_once_with(1)


def test_worker_run__increment_length():
    worker = Worker(MagicMock(return_value=[1, 2, 3]), increment_length=True)
    on_progress = MagicMock()
    worker.signals.on_progress.connect(on_progress)

    worker.run()

    on_progress.assert_called_once_with(3)


def test_worker_run__increment_length__non_list():
    worker = Worker(MagicMock(return_value='scalar'), increment_length=True)
    on_progress = MagicMock()
    worker.signals.on_progress.connect(on_progress)

    worker.run()

    on_progress.assert_called_once_with(1)


def test_worker_run__kwargs_passed_through():
    callback = MagicMock(return_value=None)
    worker = Worker(callback, foo='bar', baz=99)

    worker.run()

    callback.assert_called_once_with(foo='bar', baz=99)


def test_paginated_worker_run():
    worker = PaginatedWorker(_make_paginator([[1, 2], [3, 4]]))
    on_result = MagicMock()
    worker.signals.on_result.connect(on_result)

    worker.run()

    assert on_result.call_count == 2
    on_result.assert_any_call([1, 2])
    on_result.assert_any_call([3, 4])


def test_paginated_worker_run__on_progress_per_page():
    worker = PaginatedWorker(_make_paginator([[1, 2], [3]]))
    on_progress = MagicMock()
    worker.signals.on_progress.connect(on_progress)

    worker.run()

    # One call per page with page length
    calls = [c.args[0] for c in on_progress.call_args_list]
    assert calls == [2, 1]


def test_paginated_worker_run__on_complete_not_emitted_on_error():
    def bad_callback():
        raise RuntimeError('fail')

    worker = PaginatedWorker(bad_callback)
    on_complete = MagicMock()
    worker.signals.on_complete.connect(on_complete)

    worker.run()

    on_complete.assert_not_called()


def test_paginated_worker_run__exception():
    err = RuntimeError('fail')

    def bad_callback():
        raise err

    worker = PaginatedWorker(bad_callback)
    on_error = MagicMock()
    worker.signals.on_error.connect(on_error)

    worker.run()

    on_error.assert_called_once_with(err)


def test_paginated_worker_run__empty_iterator():
    worker = PaginatedWorker(_make_paginator([]))
    on_complete = MagicMock()
    on_progress = MagicMock()
    worker.signals.on_complete.connect(on_complete)
    worker.signals.on_progress.connect(on_progress)

    worker.run()

    on_complete.assert_called_once()
    on_progress.assert_not_called()


def test_worker_run__on_finished_emitted():
    worker = Worker(MagicMock(return_value='ok'))
    on_finished = MagicMock()
    worker.signals.on_finished.connect(on_finished)

    worker.run()

    on_finished.assert_called_once()


def test_worker_run__on_finished_emitted_on_error():
    worker = Worker(MagicMock(side_effect=ValueError('boom')))
    on_finished = MagicMock()
    worker.signals.on_finished.connect(on_finished)

    worker.run()

    on_finished.assert_called_once()


def test_paginated_worker_run__on_finished_emitted():
    worker = PaginatedWorker(_make_paginator([[1, 2]]))
    on_finished = MagicMock()
    worker.signals.on_finished.connect(on_finished)

    worker.run()

    on_finished.assert_called_once()


def test_paginated_worker_run__on_finished_emitted_on_error():
    def bad_callback():
        raise RuntimeError('fail')

    worker = PaginatedWorker(bad_callback)
    on_finished = MagicMock()
    worker.signals.on_finished.connect(on_finished)

    worker.run()

    on_finished.assert_called_once()


def test_progress_bar__timer_parent(progress_bar):
    assert progress_bar.reset_timer.parent() is progress_bar


def test_progress_bar_add(progress_bar):
    progress_bar.add(5)
    assert progress_bar.maximum() == 5


def test_progress_bar_add__multiple(progress_bar):
    progress_bar.add(3)
    progress_bar.add(2)
    assert progress_bar.maximum() == 5


def test_progress_bar_advance(progress_bar):
    progress_bar.add(10)
    progress_bar.advance(3)
    assert progress_bar.value() == 3


def test_progress_bar_advance__caps_at_maximum(progress_bar):
    progress_bar.add(5)
    progress_bar.advance(10)
    assert progress_bar.value() == 5


def test_progress_bar_advance__triggers_schedule_reset(progress_bar):
    progress_bar.add(3)
    progress_bar.advance(3)
    assert progress_bar.reset_timer.isActive()


def test_progress_bar_remove(progress_bar):
    progress_bar.add(10)
    progress_bar.remove(3)
    assert progress_bar.maximum() == 7


def test_progress_bar_remove__floors_at_value(progress_bar):
    progress_bar.add(10)
    progress_bar.advance(6)
    progress_bar.remove(8)
    assert progress_bar.maximum() == 6


def test_progress_bar_remove__triggers_schedule_reset(progress_bar):
    progress_bar.add(10)
    progress_bar.advance(5)
    progress_bar.remove(5)
    assert progress_bar.reset_timer.isActive()


def test_progress_bar_remove__deleted(qapp):
    """Removing progress from a progress bar that was already deleted is ignored"""
    progress_bar = ProgressBar()
    shiboken_delete(progress_bar)
    progress_bar.remove(3)


def test_progress_bar_reset(progress_bar):
    progress_bar.add(10)
    progress_bar.advance(5)
    progress_bar.reset()
    assert progress_bar.value() == 0
    assert progress_bar.maximum() == 0


def test_schedule(thread_pool):
    signals = thread_pool.schedule(lambda: None)
    assert signals is not None
    assert thread_pool.progress.maximum() == 1


def test_schedule__total_results(thread_pool):
    thread_pool.schedule(lambda: None, total_results=5)
    assert thread_pool.progress.maximum() == 5


def test_schedule__result_emitted(thread_pool, qtbot):
    gate = threading.Event()

    def callback():
        gate.wait(timeout=5)
        return 42

    signals = thread_pool.schedule(callback)
    with qtbot.waitSignal(signals.on_result, timeout=3000) as blocker:
        gate.set()
    assert blocker.args == [42]


def test_schedule__group_tracks_worker(thread_pool):
    # Use a blocking callback so the worker is still alive when we check
    event = threading.Event()
    thread_pool.schedule(lambda: event.wait(timeout=3), group='g1')
    assert len(thread_pool._group_workers['g1']) == 1
    event.set()


def test_schedule__group_worker_removed_on_completion(thread_pool, qtbot):
    on_finished = MagicMock()
    thread_pool.schedule(lambda: 1, group='g1', on_finished=on_finished)
    qtbot.waitUntil(lambda: on_finished.called, timeout=3000)
    qtbot.waitUntil(lambda: 'g1' not in thread_pool._group_workers, timeout=3000)
    assert thread_pool._live_workers == set()


def _pages():
    yield [1, 2]
    yield [3, 4]


def test_schedule_paginator(thread_pool):
    signals = thread_pool.schedule_paginator(_pages, total_results=5)
    assert signals is not None
    assert thread_pool.progress.maximum() == 5


def test_schedule_paginator__results_emitted(thread_pool, qtbot):
    gate = threading.Event()

    def callback():
        gate.wait(timeout=5)
        yield from _pages()

    signals = thread_pool.schedule_paginator(callback)
    with qtbot.waitSignal(signals.on_complete, timeout=3000):
        gate.set()
    # If on_complete fired, pages were emitted successfully


def test_schedule_paginator__group_removed_on_complete(thread_pool, qtbot):
    on_finished = MagicMock()
    thread_pool.schedule_paginator(_pages, group='pg', on_finished=on_finished)
    qtbot.waitUntil(lambda: on_finished.called, timeout=3000)
    qtbot.waitUntil(lambda: 'pg' not in thread_pool._group_workers, timeout=3000)
    assert thread_pool._live_workers == set()


def test_cancel(thread_pool):
    thread_pool.progress.add(5)
    thread_pool.progress.advance(2)
    thread_pool.cancel()
    assert thread_pool.progress.value() == 0
    assert thread_pool.progress.maximum() == 0


def test_cancel__group(thread_pool):
    # Use 1 thread so queued workers stay queued
    thread_pool.setMaxThreadCount(1)
    blocker = threading.Event()
    thread_pool.schedule(lambda: blocker.wait(timeout=5))

    # Schedule workers in two groups while the thread is occupied
    thread_pool.schedule(lambda: 'a1', group='a')
    thread_pool.schedule(lambda: 'a2', group='a')
    thread_pool.schedule(lambda: 'b1', group='b')

    thread_pool.cancel(group='a')

    # Group 'a' should be cleared, group 'b' should be untouched
    assert len(thread_pool._group_workers.get('a', [])) == 0
    assert len(thread_pool._group_workers['b']) == 1
    blocker.set()


def test_cancel__group_adjusts_progress(thread_pool):
    thread_pool.setMaxThreadCount(1)
    blocker = threading.Event()
    thread_pool.schedule(lambda: blocker.wait(timeout=5))

    thread_pool.schedule(lambda: 'x', group='g')
    thread_pool.schedule(lambda: 'y', group='g')
    max_before = thread_pool.progress.maximum()

    thread_pool.cancel(group='g')
    max_after = thread_pool.progress.maximum()

    assert max_after == max_before - 2
    blocker.set()


def test_cancel__group_does_not_affect_other_groups(thread_pool):
    thread_pool.setMaxThreadCount(1)
    blocker = threading.Event()
    thread_pool.schedule(lambda: blocker.wait(timeout=5))

    thread_pool.schedule(lambda: 1, group='keep')
    thread_pool.schedule(lambda: 2, group='drop')

    thread_pool.cancel(group='drop')

    assert len(thread_pool._group_workers['keep']) == 1
    assert len(thread_pool._group_workers.get('drop', [])) == 0
    blocker.set()


def test_cancel__nonexistent_group(thread_pool):
    # Should be a no-op, no error
    thread_pool.cancel(group='does_not_exist')


def test_cancel__worker_deleted_during_take(thread_pool, monkeypatch):
    """If a queued worker finishes and is deleted while it's being cancelled, cancel() doesn't
    raise
    """
    thread_pool.setMaxThreadCount(1)
    blocker = threading.Event()
    thread_pool.schedule(lambda: blocker.wait(timeout=5))
    thread_pool.schedule(lambda: 'x', group='g')

    def try_take(_):
        raise RuntimeError('Internal C++ object already deleted')

    monkeypatch.setattr(thread_pool, 'tryTake', try_take)
    thread_pool.cancel(group='g')
    blocker.set()


# --- Signal delivery ---


def _raise():
    raise ValueError('boom')


def _empty_pages():
    yield from []


class _Recorder:
    """Records each handler call with its args and the thread it was called from"""

    def __init__(self):
        self.calls: list[tuple[str, tuple, threading.Thread]] = []

    def handler(self, name: str):
        def _handler(*args):
            self.calls.append((name, args, threading.current_thread()))

        return _handler

    def handlers(self, *names: str) -> dict:
        return {name: self.handler(name) for name in names}

    @property
    def names(self) -> list[str]:
        return [name for name, _, _ in self.calls]


@pytest.mark.parametrize(
    'method, callback, handler_names, expected_names',
    [
        ('schedule', lambda: 42, ('on_result', 'on_finished'), ['on_result', 'on_finished']),
        ('schedule', _raise, ('on_error', 'on_finished'), ['on_error', 'on_finished']),
        (
            'schedule_paginator',
            _empty_pages,
            ('on_result', 'on_complete', 'on_finished'),
            ['on_complete', 'on_finished'],
        ),
    ],
    ids=['success', 'error', 'empty_pagination'],
)
def test_schedule__finished_before_return(
    thread_pool, qtbot, monkeypatch, method, callback, handler_names, expected_names
):
    """Handlers passed to the scheduler receive signals from a worker that finishes before the
    scheduling method returns
    """

    # Run the worker synchronously from start(), so it finishes before schedule() returns.
    # The start gate normally holds a worker until start() returns, so open it first.
    def start(worker, priority=0):
        worker.start_gate.set()
        worker.run()

    monkeypatch.setattr(thread_pool, 'start', start)
    recorder = _Recorder()

    getattr(thread_pool, method)(callback, **recorder.handlers(*handler_names))
    qtbot.wait(10)

    assert recorder.names == expected_names
    assert all(thread is threading.main_thread() for _, _, thread in recorder.calls)
    assert thread_pool._live_workers == set()


@pytest.mark.parametrize(
    'method, callback, handler_names, expected_names',
    [
        ('schedule', lambda: 42, ('on_result', 'on_finished'), ['on_result', 'on_finished']),
        ('schedule', _raise, ('on_error', 'on_finished'), ['on_error', 'on_finished']),
        (
            'schedule_paginator',
            _pages,
            ('on_result', 'on_complete', 'on_finished'),
            ['on_result', 'on_result', 'on_complete', 'on_finished'],
        ),
    ],
    ids=['success', 'error', 'pagination'],
)
@pytest.mark.parametrize('pool', ['main', 'network', 'background'])
def test_schedule__fast_job(
    thread_pool, qtbot, method, callback, handler_names, expected_names, pool
):
    """A real fast job (without a gate) delivers each signal exactly once, on the GUI thread"""
    recorder = _Recorder()
    for _ in range(20):
        getattr(thread_pool, method)(callback, pool=pool, **recorder.handlers(*handler_names))

    qtbot.waitUntil(lambda: recorder.names.count('on_finished') == 20, timeout=3000)
    qtbot.wait(10)
    for name in set(expected_names):
        assert recorder.names.count(name) == expected_names.count(name) * 20
    assert all(thread is threading.main_thread() for _, _, thread in recorder.calls)


# --- Worker lifetime ---


class _Payload:
    pass


def _collect(qtbot):
    """Process queued signals and deferred deletes (via the event loop), then collect garbage"""
    for _ in range(3):
        qtbot.wait(10)
        gc.collect()


def _wait_collected(qtbot, refs: list[weakref.ref], timeout: int = 2000):
    """Wait until all referenced objects are collected. A pool thread deletes a finished runnable
    shortly after waitForDone() may return, which releases the pool's reference to it.
    """

    def all_collected() -> bool:
        _collect(qtbot)
        return all(ref() is None for ref in refs)

    qtbot.waitUntil(all_collected, timeout=timeout)


def _schedule_with_payload(
    thread_pool, callback_factory, **kwargs
) -> tuple[weakref.ref, weakref.ref]:
    """Schedule a job whose callback holds a payload, and return weak refs to both"""
    payload = _Payload()
    before = set(thread_pool._live_workers)
    thread_pool.schedule(callback_factory(payload), **kwargs)
    (worker,) = thread_pool._live_workers - before
    return weakref.ref(worker), weakref.ref(payload)


def _block_pool(thread_pool, pool: PoolName = 'main', **kwargs) -> threading.Event:
    """Occupy the only thread of a pool until the returned event is set"""
    thread_pool._get_pool(pool).setMaxThreadCount(1)
    ready, gate = threading.Event(), threading.Event()

    def block():
        ready.set()
        gate.wait(timeout=5)

    thread_pool.schedule(block, pool=pool, **kwargs)
    assert ready.wait(timeout=2)
    return gate


def _returns(payload):
    return lambda: payload


def _raises(payload):
    def callback():
        assert payload
        raise ValueError('boom')

    return callback


@pytest.mark.parametrize('pool', ['main', 'network', 'background'])
@pytest.mark.parametrize('callback_factory', [_returns, _raises], ids=['success', 'error'])
def test_worker_lifetime__finished(thread_pool, qtbot, monkeypatch, callback_factory, pool):
    """Workers and their payloads are collected after they finish"""
    # Captured log records would keep error tracebacks (and their frames) alive
    monkeypatch.setattr('naturtag.app.threadpool.logger', MagicMock())
    refs = [_schedule_with_payload(thread_pool, callback_factory, pool=pool) for _ in range(5)]
    assert thread_pool.wait_for_done(3000)

    _wait_collected(qtbot, [ref for pair in refs for ref in pair])
    assert thread_pool._live_workers == set()


def test_worker_lifetime__instant_jobs(thread_pool, qtbot):
    """Jobs that may finish before start() returns are also collected"""
    refs = [_schedule_with_payload(thread_pool, _returns) for _ in range(100)]
    assert thread_pool.waitForDone(3000)

    _wait_collected(qtbot, [ref for pair in refs for ref in pair])
    assert thread_pool._live_workers == set()


@pytest.mark.parametrize('pool', ['main', 'network', 'background'])
@pytest.mark.parametrize('group', ['cancel_me', None], ids=['group', 'global'])
def test_worker_lifetime__cancelled(thread_pool, qtbot, group, pool):
    """Queued workers and their payloads are collected after group or global cancellation"""
    gate = _block_pool(thread_pool, pool=pool)
    on_result = MagicMock()
    refs = [
        _schedule_with_payload(
            thread_pool, _returns, group='cancel_me', on_result=on_result, pool=pool
        )
        for _ in range(5)
    ]

    thread_pool.cancel(group=group)
    gate.set()
    assert thread_pool.wait_for_done(3000)

    _wait_collected(qtbot, [ref for pair in refs for ref in pair])
    on_result.assert_not_called()
    assert thread_pool._live_workers == set()
    assert thread_pool._group_workers == {}


@pytest.mark.parametrize('method', ['schedule', 'schedule_paginator'])
@pytest.mark.parametrize('pool', ['main', 'network', 'background'])
@pytest.mark.parametrize('group', ['cancel_me', None], ids=['group', 'global'])
def test_cancel__queued_job_finishes_later(thread_pool, qtbot, method, pool, group):
    """A job cancelled before it starts emits on_finished exactly once, from the event loop
    instead of from inside cancel(), and doesn't emit any results
    """
    gate = _block_pool(thread_pool, pool=pool)
    recorder = _Recorder()
    callback = _make_paginator([[1]]) if method == 'schedule_paginator' else lambda: 1
    getattr(thread_pool, method)(
        callback,
        group='cancel_me',
        pool=pool,
        **recorder.handlers('on_result', 'on_error', 'on_finished'),
    )

    thread_pool.cancel(group=group)
    assert recorder.names == []

    qtbot.waitUntil(lambda: 'on_finished' in recorder.names, timeout=3000)
    gate.set()
    assert thread_pool.wait_for_done(3000)
    qtbot.wait(20)
    assert recorder.names == ['on_finished']


def test_cancel__group_stops_running_paginator(thread_pool, qtbot):
    """Cancelling a group stops a running paginated job in that group between pages"""
    pages_started: list[int] = []
    in_first_page, release_first_page = threading.Event(), threading.Event()

    def pages():
        for i in range(5):
            pages_started.append(i)
            if i == 0:
                in_first_page.set()
                release_first_page.wait(timeout=5)
            yield [i]

    on_complete, on_finished = MagicMock(), MagicMock()
    thread_pool.schedule_paginator(
        pages, group='g', on_complete=on_complete, on_finished=on_finished
    )
    assert in_first_page.wait(timeout=2)

    thread_pool.cancel(group='g')
    release_first_page.set()
    qtbot.waitUntil(lambda: on_finished.called, timeout=3000)

    assert pages_started == [0]
    on_complete.assert_not_called()
    on_finished.assert_called_once()


def test_worker_lifetime__running_job_kept_until_complete(thread_pool, qtbot):
    """A running job survives global cancellation until its final signal is delivered"""
    thread_pool.setMaxThreadCount(1)
    started, gate = threading.Event(), threading.Event()
    on_result, on_finished = MagicMock(), MagicMock()

    def callback_factory(payload):
        def callback():
            started.set()
            gate.wait(timeout=5)
            return 'done'

        callback.payload = payload  # type: ignore[attr-defined]
        return callback

    worker_ref, payload_ref = _schedule_with_payload(
        thread_pool, callback_factory, on_result=on_result, on_finished=on_finished
    )
    assert started.wait(timeout=2)

    thread_pool.cancel()
    _collect(qtbot)
    assert worker_ref() is not None
    assert payload_ref() is not None

    gate.set()
    qtbot.waitUntil(lambda: on_finished.called, timeout=3000)
    assert thread_pool.waitForDone(3000)

    _wait_collected(qtbot, [worker_ref, payload_ref])
    on_result.assert_called_once_with('done')
    on_finished.assert_called_once()


# --- Separate pools ---


@pytest.mark.parametrize('pool, expected_progress', [('network', 2), ('background', 1)])
def test_separate_pools(thread_pool, qtbot, pool, expected_progress):
    """Jobs on other pools don't block jobs on the main pool, and background jobs don't add progress"""
    gate = _block_pool(thread_pool, pool=pool)
    on_result = MagicMock()

    thread_pool.schedule(lambda: 'main', on_result=on_result)
    qtbot.waitUntil(lambda: on_result.called, timeout=2000)

    on_result.assert_called_once_with('main')
    assert thread_pool._get_pool(pool).activeThreadCount() == 1
    assert thread_pool.progress.maximum() == expected_progress
    assert thread_pool.progress.value() == 1
    gate.set()


def test_wait_for_done__total_timeout(thread_pool):
    """The timeout applies to all pools combined, instead of to each one"""
    pools: tuple[PoolName, ...] = ('main', 'network', 'background')
    gates = [_block_pool(thread_pool, pool=pool) for pool in pools]

    start = time.monotonic()
    assert thread_pool.wait_for_done(200) is False
    assert 0.15 < time.monotonic() - start < 0.4

    for gate in gates:
        gate.set()
    assert thread_pool.wait_for_done() is True


# --- Progress reservations ---


def _wait_finished(thread_pool, qtbot, **kwargs) -> MagicMock:
    on_finished = MagicMock()
    thread_pool.schedule_paginator(on_finished=on_finished, **kwargs)
    qtbot.waitUntil(lambda: on_finished.called, timeout=3000)
    qtbot.wait(10)
    return on_finished


def _fail_after_page():
    yield [1]
    raise ValueError('boom')


@pytest.mark.parametrize(
    'method, callback, completed',
    [('schedule', _raise, 0), ('schedule_paginator', _fail_after_page, 1)],
)
def test_progress__failure_releases_unfinished_units(
    thread_pool: ThreadPool, qtbot: QtBot, method: str, callback: Callable, completed: int
) -> None:
    finished = MagicMock()
    getattr(thread_pool, method)(callback, total_results=4, on_finished=finished)
    qtbot.waitUntil(lambda: finished.called)

    progress = thread_pool.progress
    assert progress.value() == progress.maximum() == completed
    assert progress.reset_timer.isActive()


@pytest.mark.parametrize('yield_between_pages', [False, True], ids=['worker', 'chain'])
@pytest.mark.parametrize(
    'callback, total_results, pool',
    [
        (_make_paginator([[1, 2], [3]]), 5, 'main'),
        (_make_paginator([list(range(10))]), 2, 'main'),
        (_empty_pages, 3, 'main'),
        (_fail_after_page, 4, 'main'),
        (_make_paginator([[1], [2], [3]]), 3, 'background'),
    ],
    ids=['fewer_than_reserved', 'more_than_reserved', 'empty', 'failed', 'background'],
)
def test_progress__outstanding_job(
    thread_pool, qtbot, monkeypatch, callback, total_results, pool, yield_between_pages
):
    """While another foreground job is still running, a finished paginator never uses up that
    job's progress, so the progress bar doesn't reach its maximum or reset early
    """
    monkeypatch.setattr('naturtag.app.threadpool.logger', MagicMock())
    thread_pool.setMaxThreadCount(2)
    gate = _block_pool(thread_pool, total_results=1)
    thread_pool.setMaxThreadCount(2)

    _wait_finished(
        thread_pool,
        qtbot,
        callback=callback,
        total_results=total_results,
        pool=pool,
        yield_between_pages=yield_between_pages,
    )

    progress = thread_pool.progress
    assert progress.maximum() - progress.value() == 1
    assert not progress.reset_timer.isActive()

    gate.set()
    qtbot.waitUntil(lambda: progress.value() == progress.maximum() > 0, timeout=3000)


@pytest.mark.parametrize('yield_between_pages', [False, True], ids=['worker', 'chain'])
def test_progress__cancelled_queued_paginator(thread_pool, qtbot, yield_between_pages):
    """Cancelling a queued paginator releases its progress without completing anyone else's"""
    gate = _block_pool(thread_pool, total_results=1)
    on_result = MagicMock()
    thread_pool.schedule_paginator(
        _pages,
        total_results=5,
        group='cancel_me',
        yield_between_pages=yield_between_pages,
        on_result=on_result,
    )

    thread_pool.cancel('cancel_me')

    progress = thread_pool.progress
    assert (progress.value(), progress.maximum()) == (0, 1)
    gate.set()
    qtbot.waitUntil(lambda: progress.value() == progress.maximum() == 1, timeout=3000)
    on_result.assert_not_called()


def test_progress__late_progress_after_reset_ignored(thread_pool, qtbot):
    """After a global cancel resets progress, progress from jobs that were still running is
    ignored
    """
    gate = _block_pool(thread_pool, total_results=3)
    thread_pool.cancel()
    gate.set()
    assert thread_pool.wait_for_done(3000)
    qtbot.wait(20)

    assert (thread_pool.progress.value(), thread_pool.progress.maximum()) == (0, 0)


# --- Page chains ---


def test_page_chain__signals(thread_pool, qtbot):
    """A page chain delivers each page, then on_complete and exactly one on_finished"""
    recorder = _Recorder()
    thread_pool.schedule_paginator(
        _pages,
        yield_between_pages=True,
        **recorder.handlers('on_result', 'on_complete', 'on_error', 'on_finished'),
    )

    qtbot.waitUntil(lambda: 'on_finished' in recorder.names, timeout=3000)
    qtbot.wait(20)
    assert recorder.names == ['on_result', 'on_result', 'on_complete', 'on_finished']
    assert [args for name, args, _ in recorder.calls if name == 'on_result'] == [
        ([1, 2],),
        ([3, 4],),
    ]
    assert thread_pool._live_chains == set()
    assert thread_pool._live_workers == set()


def test_page_chain__error(thread_pool, qtbot, monkeypatch):
    monkeypatch.setattr('naturtag.app.threadpool.logger', MagicMock())
    recorder = _Recorder()
    thread_pool.schedule_paginator(
        _fail_after_page,
        yield_between_pages=True,
        **recorder.handlers('on_result', 'on_complete', 'on_error', 'on_finished'),
    )

    qtbot.waitUntil(lambda: 'on_finished' in recorder.names, timeout=3000)
    qtbot.wait(20)
    assert recorder.names == ['on_result', 'on_error', 'on_finished']


@pytest.mark.parametrize('num_workers', [1, 2])
def test_page_chain__other_jobs_run_between_pages(thread_pool, qtbot, num_workers):
    """With a slow paginator in progress, other jobs don't wait for all of its pages"""
    thread_pool.setMaxThreadCount(num_workers)
    order: list[str] = []
    first_page_started, release_first_page = threading.Event(), threading.Event()

    def slow_pages():
        first_page_started.set()
        release_first_page.wait(timeout=5)
        order.append('page 1')
        yield [1]
        order.append('page 2')
        yield [2]

    on_finished = MagicMock()
    thread_pool.schedule_paginator(slow_pages, yield_between_pages=True, on_finished=on_finished)
    assert first_page_started.wait(timeout=2)
    thread_pool.schedule(lambda: order.append('other job'), priority=Priority.HIGH)
    release_first_page.set()

    qtbot.waitUntil(lambda: on_finished.called, timeout=3000)
    assert order.index('other job') < order.index('page 2')


def test_page_chain__cancel_queued_finishes_later(thread_pool, qtbot):
    """Cancelling a page chain whose next page is still queued releases its progress immediately,
    but emits on_finished from the event loop instead of from inside cancel()
    """
    gate = _block_pool(thread_pool)
    on_finished = MagicMock()
    thread_pool.schedule_paginator(
        _pages,
        total_results=5,
        group='cancel_me',
        yield_between_pages=True,
        on_finished=on_finished,
    )

    thread_pool.cancel('cancel_me')
    on_finished.assert_not_called()
    assert thread_pool.progress.maximum() == 1

    qtbot.waitUntil(lambda: on_finished.called, timeout=3000)
    on_finished.assert_called_once()
    assert thread_pool._live_chains == set()

    # Cancelling again before or after it has finished is a no-op
    thread_pool.cancel('cancel_me')
    gate.set()
    assert thread_pool.wait_for_done(3000)
    qtbot.wait(20)
    on_finished.assert_called_once()


def test_page_chain__cancel_between_pages(thread_pool, qtbot):
    """Cancelling a page chain stops it before the next page, with a single on_finished"""
    pages_started: list[int] = []
    in_first_page, release_first_page = threading.Event(), threading.Event()

    def pages():
        for i in range(5):
            pages_started.append(i)
            if i == 0:
                in_first_page.set()
                release_first_page.wait(timeout=5)
            yield [i]

    on_complete, on_finished = MagicMock(), MagicMock()
    thread_pool.schedule_paginator(
        pages,
        group='sync',
        yield_between_pages=True,
        on_complete=on_complete,
        on_finished=on_finished,
    )
    assert in_first_page.wait(timeout=2)

    thread_pool.cancel('sync')
    release_first_page.set()
    qtbot.waitUntil(lambda: on_finished.called, timeout=3000)
    assert thread_pool.wait_for_done(3000)
    qtbot.wait(20)

    assert pages_started == [0]
    on_complete.assert_not_called()
    on_finished.assert_called_once()
    assert thread_pool._live_chains == set()


def test_progress_bar__opacity_effect_only_while_faded(progress_bar, qtbot):
    """The opacity effect is only enabled while fading out (or faded out), and while fading in"""
    assert not progress_bar.op_effect.isEnabled()
    progress_bar.add(1)
    assert not progress_bar.op_effect.isEnabled()

    progress_bar.advance(1)
    assert progress_bar.op_effect.isEnabled()

    progress_bar.add(1)
    qtbot.waitUntil(lambda: not progress_bar.op_effect.isEnabled(), timeout=2000)


def test_schedule__no_progress(thread_pool, qtbot):
    """Tasks can be left out of the progress bar"""
    on_finished = MagicMock()
    thread_pool.schedule(lambda: None, track_progress=False, on_finished=on_finished)
    assert thread_pool.progress.maximum() == 0

    qtbot.waitUntil(lambda: on_finished.called, timeout=3000)
    assert thread_pool.progress.maximum() == thread_pool.progress.value() == 0

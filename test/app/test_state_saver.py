"""Tests for saving app state from worker threads"""

import sqlite3
from threading import Lock
from time import monotonic

import pytest

from naturtag.app.state_saver import StateSaver
from naturtag.storage import AppState


@pytest.fixture
def state(tmp_path) -> AppState:
    state = AppState()
    state.db_path = tmp_path / 'naturtag.db'
    state.write()
    return state


@pytest.fixture
def write_lock() -> Lock:
    return Lock()


def test_save__coalesced(state, write_lock, mock_app):
    """Saves run one at a time, and only the latest one requested during a save is kept"""
    saver = StateSaver(state, mock_app.threadpool, write_lock)
    mock_app._futures.clear()
    for taxon_id in (1, 2, 3):
        state.update_history(taxon_id)
        saver.save()

    (first,) = mock_app._futures
    assert first.track_progress is False
    first.run()
    assert AppState.read(state.db_path).history == [1]
    first.on_finished.emit()

    _, second = mock_app._futures
    second.run()
    assert AppState.read(state.db_path).history == [1, 2, 3]
    second.on_finished.emit()
    assert len(mock_app._futures) == 2


def test_save__after_cancelled(state, write_lock, thread_pool, qtbot):
    """If a queued save is cancelled, later ones still run"""
    saver = StateSaver(state, thread_pool, write_lock)
    release = Lock()
    release.acquire()
    thread_pool.setMaxThreadCount(1)
    thread_pool.schedule(release.acquire)
    saver.save()
    thread_pool.cancel()
    release.release()
    state.update_history(1)
    saver.save()

    qtbot.waitUntil(lambda: AppState.read(state.db_path).history == [1], timeout=3000)
    qtbot.waitUntil(lambda: not saver._is_saving, timeout=3000)


@pytest.mark.parametrize('locked_by', ['task', 'connection'])
def test_save__database_in_use(state, write_lock, thread_pool, qtbot, locked_by):
    """The GUI isn't blocked while something else is writing to the database, and the state is saved
    once it's done
    """
    saver = StateSaver(state, thread_pool, write_lock)
    state.update_history(1)
    conn = sqlite3.connect(state.db_path, isolation_level=None)
    if locked_by == 'task':
        write_lock.acquire()
    else:
        conn.execute('BEGIN IMMEDIATE')

    start = monotonic()
    saver.save()
    qtbot.wait(50)
    assert monotonic() - start < 1
    assert AppState.read(state.db_path).history == []

    if locked_by == 'task':
        write_lock.release()
    else:
        conn.execute('ROLLBACK')
    conn.close()
    qtbot.waitUntil(lambda: AppState.read(state.db_path).history == [1], timeout=3000)
    qtbot.waitUntil(lambda: not saver._is_saving, timeout=3000)

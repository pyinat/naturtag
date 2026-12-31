"""Saves application state without blocking the GUI"""

from threading import Lock
from typing import Any

from naturtag.app.threadpool import ThreadPool
from naturtag.storage import AppState


class StateSaver:
    """Saves app state in a worker thread, since writing to the database may need to wait for other
    tasks that are using it.

    Each save uses a copy of the state from when it was requested. Saves run one at a time, so older
    state can't replace newer state. If more are requested in the meantime, only the latest is kept.

    This must only be used from the GUI thread.
    """

    def __init__(self, state: AppState, threadpool: ThreadPool, write_lock: Lock):
        """
        Args:
            state: App state to save
            threadpool: Thread pool to save from
            write_lock: Lock shared by other tasks that write to the database
        """
        self.state = state
        self.threadpool = threadpool
        self.write_lock = write_lock
        self._pending: dict[str, Any] | None = None  #: State to save after the current save
        self._is_saving = False

    def save(self):
        """Save a copy of the current state"""
        self._pending = self.state.snapshot()
        if not self._is_saving:
            self._start()

    def _start(self):
        snapshot, self._pending = self._pending, None
        self._is_saving = True
        self.threadpool.schedule(
            self._write,
            track_progress=False,
            on_finished=self._on_finished,
            snapshot=snapshot,
        )

    def _write(self, snapshot: dict[str, Any]):
        with self.write_lock:
            self.state.write_snapshot(snapshot)

    def _on_finished(self):
        self._is_saving = False
        if self._pending is not None:
            self._start()

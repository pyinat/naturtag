"""Helpers for tracking asynchronous requests made from GUI components"""

import weakref
from typing import Optional

from PySide6.QtCore import QObject
from shiboken6 import isValid


class RequestTracker:
    """Tracks the latest of a series of asynchronous requests (like loading the selected item), so
    results for superseded requests can be ignored.

    Example:
        >>> request_id = self.requests.new()
        >>> def on_result(result):
        ...     if self.requests.is_current(request_id):
        ...         ...

    Args:
        owner: Object that handles the results. If it's deleted, no request is current.
    """

    def __init__(self, owner: Optional[QObject] = None):
        # Weak reference, since the owner usually holds a reference to this tracker
        self._owner = weakref.ref(owner) if owner is not None else None
        self.latest = 0

    def new(self) -> int:
        """Start a new request, superseding any previous ones"""
        self.latest += 1
        return self.latest

    def is_current(self, request_id: int) -> bool:
        """Check if a request is still the latest one, and its owner still exists"""
        if self._owner is not None:
            owner = self._owner()
            if owner is None or not isValid(owner):
                return False
        return request_id == self.latest


def task_group(obj: object, prefix: str) -> str:
    """Get a thread pool group name for tasks that belong to a single object"""
    return f'{prefix}-{id(obj)}'

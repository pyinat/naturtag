"""Helpers for tracking asynchronous requests made from GUI components"""

import weakref
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject
from shiboken6 import isValid


class RequestTracker:
    """Tracks the latest of a series of asynchronous requests (like loading the selected item), so
    results for superseded requests can be ignored.

    Example:
        >>> on_result = self.requests.bind(self.show_result)
        >>> threadpool.schedule(load_result, on_result=on_result)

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

    def bind(
        self, callback: Callable[..., Any], request_id: Optional[int] = None
    ) -> Callable[..., None]:
        """Wrap a result handler so it's only called while its request is still current

        Args:
            callback: Function to call with the request's results
            request_id: The request that the results belong to. If not specified, a new request is
                started.
        """
        if request_id is None:
            request_id = self.new()

        def call_if_current(*args: Any) -> None:
            if self.is_current(request_id):
                callback(*args)

        return call_if_current


def task_group(obj: object, prefix: str) -> str:
    """Get a thread pool group name for tasks that belong to a single object"""
    return f'{prefix}-{id(obj)}'

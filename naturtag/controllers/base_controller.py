from typing import TYPE_CHECKING, Any, Callable, Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QApplication

from naturtag.constants import Priority
from naturtag.utils.tasks import RequestTracker
from naturtag.widgets.layouts import StylableWidget

if TYPE_CHECKING:
    from naturtag.app import NaturtagApp


class BaseController(StylableWidget):
    """Base class for controllers, typically in charge of a single tab/screen"""

    on_message = Signal(str)  #: Forward a message to status bar

    @property
    def app(self) -> 'NaturtagApp':
        return QApplication.instance()

    def info(self, message: str):
        self.on_message.emit(message)

    def lookup(
        self,
        callback: Callable[[], Any],
        requests: RequestTracker,
        on_result: Callable[[Any], Any],
        description: str,
        group: Optional[str] = None,
    ):
        """Look up a single record in a separate thread, superseding any previous requests from the
        same tracker. If the record doesn't exist or the lookup fails, show a message instead.

        Args:
            callback: Function that returns the record, or ``None`` if it doesn't exist
            requests: Tracker used to ignore results of superseded lookups
            on_result: Called with the record, if it exists
            description: Short description of the record, to use in messages
            group: Thread pool group name
        """

        def on_record(record: Any):
            if record is None:
                self.info(f'{description} not found')
            else:
                on_result(record)

        def on_error(_: Exception):
            self.info(f'Failed to load {description}')

        request_id = requests.new()
        self.app.threadpool.schedule(
            callback,
            priority=Priority.HIGH,
            group=group,
            on_result=requests.bind(on_record, request_id),
            on_error=requests.bind(on_error, request_id),
        )

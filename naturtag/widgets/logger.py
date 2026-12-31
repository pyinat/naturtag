from logging import FileHandler, Formatter, LogRecord, getLogger

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import QTextEdit
from rich.logging import RichHandler
from shiboken6 import isValid

from naturtag.constants import PathOrStr

MAX_LOG_BLOCKS = 500
FLUSH_INTERVAL_MS = 200

# Minimal wrapper for each exported record. Inline styles are used because rich's class-based
# styles reuse the same class names (.r1, .r2, ...) with different colours in each export, so
# several exports appended together would recolour each other.
RECORD_HTML_FORMAT = (
    "<pre style=\"font-family:Menlo,'DejaVu Sans Mono',consolas,'Courier New',monospace\">"
    '<code style="font-family:inherit">{code}</code></pre>'
)


def init_handler(
    level: str = 'DEBUG',
    root_level: str = 'INFO',
    logfile: PathOrStr = 'naturtag.log',
) -> 'QtRichHandler':
    """Initialize logging handler and attach to root logger

    Args:
        level: Logging level for naturtag
        root_level: Logging level for root logger (applies to other libraries)
        logfile: Optional log file to write to
    """
    qt_handler = QtRichHandler()
    root = getLogger()
    root.setLevel(root_level)
    root.addHandler(qt_handler)

    # If a logfile is specified, add a FileHandler with a separate formatter
    if logfile:
        handler = FileHandler(filename=str(logfile))
        handler.setFormatter(
            Formatter(
                '%(asctime)s [%(levelname)8s] [%(threadName)10s:%(name)s] %(message)s',
                datefmt='%Y-%m-%d %H:%M:%S',
            ),
        )
        root.addHandler(handler)

    getLogger('naturtag').setLevel(level)
    return qt_handler


class QtRichHandler(RichHandler):
    """Logging handler that writes to a Qt widget.

    Records may be logged from any thread. Each one is rendered to HTML on the calling thread,
    and then passed to the GUI thread via a :py:class:`LogBridge`, which appends them in batches.
    """

    def __init__(self):
        super().__init__()
        self.widget = QTextEdit()
        self.widget.setReadOnly(True)
        self.widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.widget.setAttribute(Qt.WA_StyledBackground, True)
        self.widget.setObjectName('log_container')
        self.widget.document().setMaximumBlockCount(MAX_LOG_BLOCKS)
        self.bridge = LogBridge(self.widget)

        self.console.record = True
        self.console.width = 120

    def emit(self, record: LogRecord):
        # logging.Handler.handle() holds self.lock here, so the recording console is serialized
        super().emit(record)
        html = self.console.export_html(
            clear=True, inline_styles=True, code_format=RECORD_HTML_FORMAT
        )
        if isValid(self.bridge):
            self.bridge.message.emit(html)


class LogBridge(QObject):
    """Receives rendered log records on the GUI thread, and appends them to a text widget in
    batches. A batch is flushed after a short delay, or as soon as it's full.
    """

    message = Signal(str)

    def __init__(self, widget: QTextEdit, max_pending: int = MAX_LOG_BLOCKS):
        super().__init__()
        self.widget = widget
        self.max_pending = max_pending
        self.pending: list[str] = []
        self.flush_timer = QTimer(self)
        self.flush_timer.setSingleShot(True)
        self.flush_timer.setInterval(FLUSH_INTERVAL_MS)
        self.flush_timer.timeout.connect(self.flush)
        self.message.connect(self.add)

    @Slot(str)
    def add(self, html: str):
        self.pending.append(html)
        if len(self.pending) >= self.max_pending:
            self.flush()
        # Only start the timer if it's inactive, so sustained traffic can't postpone flushing
        elif not self.flush_timer.isActive():
            self.flush_timer.start()

    @Slot()
    def flush(self):
        self.flush_timer.stop()
        if not self.pending:
            return
        pending, self.pending = self.pending, []
        if isValid(self.widget):
            self.widget.append('\n'.join(pending))

import re
from logging import getLogger

from pyinaturalist_convert import TaxonAutocompleter
from PySide6.QtCore import QEvent, QStringListModel, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import QCompleter, QLineEdit, QToolButton

from naturtag.widgets.style import fa_icon

INVALID_FTS5_CHARS = re.compile(r'[^\w\s\-\'\.]')

logger = getLogger(__name__)


class TaxonAutocomplete(QLineEdit):
    """Autocomplete search that gets results from a local SQLite database. Allows cycling through
    autocomplete results with tab key.
    """

    on_select = Signal(int)  #: An autocomplete result was selected
    on_tab = Signal()  #: Tab key was pressed

    def __init__(self):
        from naturtag.controllers import get_app

        super().__init__()
        self.setClearButtonEnabled(True)
        self.findChild(QToolButton).setIcon(fa_icon('mdi.backspace'))
        self.taxa: dict[str, int] = {}
        self._last_query: str = ''

        completer = QCompleter()
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        self.setCompleter(completer)
        self.on_tab.connect(self.next_result)

        # Results are fetched from FTS5, and passed to the completer via an intermediate model
        self.taxon_completer = TaxonAutocompleter(get_app().settings.db_path)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(150)
        self._search_timer.timeout.connect(self._do_search)
        self.textChanged.connect(self._schedule_search)
        self.model = QStringListModel()
        completer.activated.connect(self.select_taxon)
        completer.setModel(self.model)

    def event(self, event):
        if event.type() == QEvent.KeyPress and event.key() == Qt.Key_Tab:
            self.on_tab.emit()
            return True
        return super().event(event)

    def next_result(self):
        completer = self.completer()
        completer.popup().setCurrentIndex(completer.currentIndex())
        if not completer.setCurrentRow(completer.currentRow() + 1):
            completer.setCurrentRow(0)

    def _schedule_search(self, q: str):
        """Debounce search: restart the timer on each keystroke"""
        self._pending_query = q
        self._search_timer.start()

    def _do_search(self):
        """Execute the search after the debounce delay"""
        q = INVALID_FTS5_CHARS.sub('', self._pending_query).strip()
        if len(q) > 1 and q != self._last_query:
            from naturtag.controllers import get_app

            app = get_app()
            language = app.settings.locale if app.settings.search_locale else None
            results = self.taxon_completer.search(q, language=language)
            self._last_query = q
            self.taxa = {t.name: t.id for t in results}
            self.model.setStringList(self.taxa.keys())

    @Slot(str)
    def select_taxon(self, name: str):
        """Triggered by selecting a taxon name from the autocomplete list"""
        taxon_id = self.taxa.get(name)
        if taxon_id:
            self.on_select.emit(taxon_id)

from logging import getLogger
from typing import Optional

from pyinaturalist import Taxon, TaxonCount, TaxonCounts
from PySide6.QtCore import QSize, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import QTabWidget, QWidget
from shiboken6 import isValid

from naturtag.constants import MAX_DISPLAY_OBSERVED, Priority
from naturtag.controllers import (
    BaseController,
    TaxonInfoSection,
    TaxonomySection,
    TaxonSearch,
    get_app,
)
from naturtag.storage import AppState
from naturtag.utils.tasks import RequestTracker
from naturtag.widgets import HorizontalLayout, TaxonList, VerticalLayout
from naturtag.widgets.style import fa_icon

logger = getLogger(__name__)


class TaxonController(BaseController):
    """Controller for searching and viewing taxa"""

    on_select = Signal(Taxon)  #: A taxon was selected

    def __init__(self):
        super().__init__()
        self.user_taxa = self.app.state

        self.root = HorizontalLayout(self)
        self.root.setAlignment(Qt.AlignLeft)
        self.selected_taxon: Taxon = None
        # A new request is started for each taxon display request, to reject superseded lookups
        self._taxon_requests = RequestTracker(self)

        # Search inputs
        self.search = TaxonSearch()
        self.search.autocomplete.on_select.connect(self.display_taxon_by_id)
        self.search.on_results.connect(self.set_search_results)
        self.search.on_message.connect(self.on_message)
        self.search.iconic_taxon_filters.on_select.connect(self.display_taxon_by_id)
        self.on_select.connect(self.search.set_taxon)
        self.root.addWidget(self.search)

        # Search results & user taxa
        self.tabs = TaxonTabs(self.user_taxa)
        self.root.addWidget(self.tabs)
        self.on_select.connect(self.tabs.update_history)
        self.search.on_reset.connect(self.tabs.results.clear)

        # Selected taxon info
        self.taxon_info = TaxonInfoSection()
        self.taxon_info.on_view_taxon_by_id.connect(self.display_taxon_by_id)
        self.taxon_info.on_view_taxon.connect(self.display_taxon)
        self.taxonomy = TaxonomySection(self.user_taxa)
        taxon_layout = VerticalLayout()
        taxon_layout.addWidget(self.taxon_info)
        taxon_layout.addWidget(self.taxonomy)
        self.root.addLayout(taxon_layout)

        # Select a taxon from any of the taxon lists
        for taxon_list in (*self.tabs.taxon_lists, *self.taxonomy.taxon_lists):
            taxon_list.on_select.connect(self.display_taxon_by_id)

        # Navigation keyboard shortcuts
        self.add_shortcut('Ctrl+Left', self.taxon_info.prev)
        self.add_shortcut('Ctrl+Right', self.taxon_info.next)
        self.add_shortcut('Ctrl+Up', self.taxon_info.select_parent)
        self.add_shortcut('Ctrl+Shift+Enter', self.search.search)
        self.add_shortcut('Ctrl+Shift+X', self.search.reset)

    @Slot(int)
    def display_taxon_by_id(self, taxon_id: int):
        """Load a taxon by ID and update info display. Taxon API request will be sent from a
        separate thread, return to main thread, and then display info will be loaded from a separate
        thread.
        """
        # Supersede any pending lookups, even if this taxon is already selected. Results are
        # matched by request rather than by ID, since the API may return a different ID (for
        # merged or synonym taxa).
        request_id = self._taxon_requests.new()
        if self.selected_taxon and self.selected_taxon.id == taxon_id:
            return

        def on_result(taxon: Taxon):
            if self._taxon_requests.is_current(request_id):
                self._apply_taxon(taxon)

        # Fetch taxon record
        self.info(f'Loading taxon {taxon_id}')
        client = self.app.client
        if self.tabs._init_complete:
            self.app.threadpool.cancel(group='taxonomy')
        self.app.threadpool.schedule(
            lambda: client.taxa(taxon_id, locale=self.app.settings.locale),
            priority=Priority.HIGH,
            group='taxonomy',
            on_result=on_result,
        )

    @Slot(Taxon)
    def display_taxon(self, taxon: Taxon, notify: bool = True):
        """Display a taxon, superseding any pending lookups"""
        self._taxon_requests.new()
        self._apply_taxon(taxon, notify)

    def _apply_taxon(self, taxon: Taxon, notify: bool = True):
        self.selected_taxon = taxon
        if notify:
            self.on_select.emit(taxon)
        self.taxon_info.load(taxon)
        self.taxonomy.load(taxon)
        logger.debug(f'Loaded taxon {taxon.id}')
        self.info('')

    def set_search_results(self, taxa: list[Taxon]):
        """Load search results into Results tab"""
        if not taxa:
            self.on_message.emit('No results found')
        self.tabs.results.set_items(taxa)
        self.tabs.setCurrentWidget(self.tabs.results)


class TaxonTabs(QTabWidget):
    """Tabbed view for search results and user taxa"""

    def __init__(
        self,
        user_taxa: AppState,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setElideMode(Qt.ElideRight)
        self.setIconSize(QSize(32, 32))
        self.setMinimumWidth(240)
        self.setMaximumWidth(510)
        self.user_taxa = user_taxa
        self._init_complete = False
        self._init_pending: set[str] = set()

        self.results = self.add_tab(
            TaxonList(user_taxa),
            'mdi6.layers-search',
            'Results',
            'Search results',
        )
        self.recent = self.add_tab(
            TaxonList(user_taxa),
            'fa5s.history',
            'Recent',
            'Recently viewed taxa',
        )
        self.frequent = self.add_tab(
            TaxonList(user_taxa),
            'ri.bar-chart-fill',
            'Frequent',
            'Frequently viewed taxa',
        )
        self.observed = self.add_tab(
            TaxonList(user_taxa),
            'fa5s.binoculars',
            'Observed',
            'Taxa observed by you',
        )

        # Add a delay before loading user taxa on startup
        QTimer.singleShot(2, self.load_user_taxa)

    def add_tab(self, taxon_list: TaxonList, icon_str: str, label: str, tooltip: str) -> TaxonList:
        idx = super().addTab(taxon_list, fa_icon(icon_str), label)
        self.setTabToolTip(idx, tooltip)
        return taxon_list

    @property
    def taxon_lists(self) -> tuple[TaxonList, ...]:
        return (self.results, self.recent, self.frequent, self.observed)

    def load_user_taxa(self):
        logger.info('Fetching user-observed taxa')
        app = get_app()
        client = app.client
        display_ids = self.user_taxa.display_ids
        self._init_complete = False
        self._init_pending = {'recent', 'observed'}

        def get_recent_taxa():
            logger.info(f'Loading {len(display_ids)} user taxa')
            return client.taxa.from_ids(
                display_ids, locale=app.settings.locale, accept_partial=True
            ).all()

        app.threadpool.schedule(
            get_recent_taxa,
            priority=Priority.LOW,
            group='taxonomy',
            on_result=self.display_recent,
            on_finished=lambda: self._on_init_task_finished('recent') if isValid(self) else None,
        )
        app.threadpool.schedule(
            self.get_user_observed_taxa,
            priority=Priority.LOW,
            group='taxonomy',
            on_result=self.display_observed,
            on_finished=lambda: self._on_init_task_finished('observed') if isValid(self) else None,
        )

    @Slot(str)
    def _on_init_task_finished(self, task_name: str):
        """Mark initial user taxa load complete after all startup tasks finish."""
        if task_name in self._init_pending:
            self._init_pending.discard(task_name)
        if not self._init_pending:
            self._init_complete = True

    def get_user_observed_taxa(self) -> TaxonCounts:
        """Get counts of taxa observed by the user, ordered by number of observations descending"""
        app = get_app()
        if not app.settings.username:
            return []

        # False will return *only* casual observations
        verifiable = None if app.settings.casual_observations else True

        taxon_counts = app.client.observations.species_counts(
            user_login=app.settings.username,
            verifiable=verifiable,
        )
        logger.info(f'{len(taxon_counts)} user-observed taxa found')
        return sorted(taxon_counts, key=lambda x: x.count, reverse=True)

    @Slot(list)
    def display_recent(self, taxa: list[Taxon]):
        """After fetching taxon records for recent and frequent, add info cards for them in the
        appropriate tabs
        """
        taxa_by_id = {t.id: t for t in taxa}
        self.recent.set_items([taxa_by_id.get(taxon_id) for taxon_id in self.user_taxa.top_history])

        # Add counts to taxon cards in 'Frequent' tab, for sorting later
        def get_taxon_count(taxon_id: int) -> TaxonCount:
            taxon = TaxonCount.copy(taxa_by_id[taxon_id])
            taxon.count = self.user_taxa.view_count(taxon_id)
            return taxon

        self.frequent.set_items(
            [get_taxon_count(taxon_id) for taxon_id in self.user_taxa.top_frequent]
        )

    @Slot(object)
    def display_observed(self, taxon_counts: TaxonCounts):
        """After fetching observation taxon counts for the user, add info cards for them"""
        self.observed.set_items(list(taxon_counts)[:MAX_DISPLAY_OBSERVED])
        self.user_taxa.update_observed(taxon_counts)
        self.user_taxa.write()

    @Slot(Taxon)
    def update_history(self, taxon: Taxon):
        """Update history and frequent lists with the selected taxon. If it was already in one or
        both lists, update its position in the list(s).
        """
        self.user_taxa.update_history(taxon.id)
        self.recent.add_or_move(taxon)

        idx = self.user_taxa.frequent_idx(taxon.id)
        if idx is not None:
            self.frequent.add_or_move(taxon, idx)

    def resizeEvent(self, event):
        """On resize, show tab labels if there is enough room for at least a couple characters each
        (plus '...'), otherwise collapse to icons only
        """
        super().resizeEvent(event)
        if self.width() > (90 * self.count()):
            self.setTabText(self.indexOf(self.results), 'Results')
            self.setTabText(self.indexOf(self.recent), 'Recent')
            self.setTabText(self.indexOf(self.frequent), 'Frequent')
            self.setTabText(self.indexOf(self.observed), 'Observed')
        else:
            for tab_idx in range(self.count()):
                self.setTabText(tab_idx, '')

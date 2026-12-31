"""Components for searching for taxa"""

import html
from logging import getLogger
from typing import TYPE_CHECKING, Optional

from pyinaturalist import IconPhoto, Taxon
from PySide6.QtCore import QSize, Qt, Signal, Slot
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QLabel,
    QPushButton,
    QWidget,
)
from shiboken6 import isValid

from naturtag.constants import COMMON_RANKS, RANKS, SELECTABLE_ICONIC_TAXA, Priority
from naturtag.controllers import get_app
from naturtag.utils.tasks import RequestTracker
from naturtag.widgets import (
    CollapsiblePanel,
    GridLayout,
    HorizontalLayout,
    TaxonAutocomplete,
    ToggleSwitch,
    fetch_image_async,
)
from naturtag.widgets.images import FAIcon
from naturtag.widgets.style import fa_icon

if TYPE_CHECKING:
    from naturtag.storage import iNatDbClient

logger = getLogger(__name__)

CONTENT_WIDTH = 400
SEARCH_GROUP = 'taxon_search'


class TaxonSearch(CollapsiblePanel):
    on_results = Signal(list)  #: New search results were loaded
    on_reset = Signal()  #: Input fields were reset
    on_message = Signal(str)  #: Forward a message to status bar

    def __init__(self):
        super().__init__(content_width=CONTENT_WIDTH)
        self.selected_taxon: Taxon = None
        self._search_requests = RequestTracker(self)

        # Taxon name autocomplete
        self.autocomplete = TaxonAutocomplete()
        search_group = self.add_group('Search', self.content_layout, width=CONTENT_WIDTH)
        search_group.addWidget(self.autocomplete)
        self.autocomplete.returnPressed.connect(self.search)

        # Category inputs
        self.iconic_taxon_filters = IconicTaxonFilters()
        categories = self.add_group('Categories', self.content_layout, width=CONTENT_WIDTH)
        categories.addWidget(self.iconic_taxon_filters)

        # Rank inputs
        self.ranks = self.add_group('Rank', self.content_layout, width=CONTENT_WIDTH)
        all_ranks = get_app().settings.all_ranks
        self.exact_rank = RankList('Exact', 'fa5s.equals', all_ranks=all_ranks)
        self.min_rank = RankList('Minimum', 'fa5s.greater-than-equal', all_ranks=all_ranks)
        self.max_rank = RankList('Maximum', 'fa5s.less-than-equal', all_ranks=all_ranks)
        self.ranks.addLayout(self.exact_rank)
        self.ranks.addLayout(self.min_rank)
        self.ranks.addLayout(self.max_rank)

        # Clear exact rank after selecting min or max, and vice versa
        self.min_rank.dropdown.activated.connect(self.exact_rank.reset)
        self.max_rank.dropdown.activated.connect(self.exact_rank.reset)
        self.exact_rank.dropdown.activated.connect(self.min_rank.reset)
        self.exact_rank.dropdown.activated.connect(self.max_rank.reset)

        # Button to search for children of selected taxon
        # TODO: If more than one toggle filter is added, consolidate with settings_menu.ToggleSetting
        group_box = self.add_group('Parent', self.content_layout, width=CONTENT_WIDTH)
        button_layout = HorizontalLayout()
        button_layout.setAlignment(Qt.AlignLeft)
        button_layout.addWidget(FAIcon('mdi.file-tree', size=20))
        group_box.addLayout(button_layout)
        self.search_children_desc = QLabel('Search within children of selected taxon')
        self.search_children_desc.setTextFormat(Qt.RichText)
        button_layout.addWidget(self.search_children_desc)
        button_layout.addStretch()
        self.search_children_switch = ToggleSwitch()
        button_layout.addWidget(self.search_children_switch)

        # Search/reset buttons
        button_layout = HorizontalLayout()
        search_button = QPushButton('Search')
        search_button.setMaximumWidth(200)
        search_button.setIcon(fa_icon('fa5s.search'))
        search_button.clicked.connect(self.search)
        button_layout.addWidget(search_button)

        reset_button = QPushButton('Reset')
        reset_button.setMaximumWidth(200)
        reset_button.setIcon(fa_icon('mdi.backspace'))
        reset_button.clicked.connect(self.reset)
        button_layout.addWidget(reset_button)
        self.content_layout.addLayout(button_layout)

    def search(self):
        """Search for taxa with the currently selected filters, in a separate thread. Only the
        results of the latest search are shown.
        """
        app = get_app()
        taxon_ids = self.iconic_taxon_filters.selected_iconic_taxa
        if self.search_children_switch.isChecked() and self.selected_taxon:
            taxon_ids.append(self.selected_taxon.id)

        request_id = self._new_search_request()

        def on_result(taxa: list[Taxon]):
            if self._search_requests.is_current(request_id):
                logger.debug('\n'.join([str(t) for t in taxa[:10]]))
                self.on_results.emit(taxa)

        def on_error(exc: Exception):
            if self._search_requests.is_current(request_id):
                logger.warning(f'Taxon search failed: {exc}')
                self.on_message.emit('Taxon search failed')

        app.threadpool.schedule(
            _search_taxa,
            client=app.client,
            priority=Priority.HIGH,
            group=SEARCH_GROUP,
            on_result=on_result,
            on_error=on_error,
            q=self.autocomplete.text(),
            taxon_id=taxon_ids,
            rank=self.exact_rank.text,
            min_rank=self.min_rank.text,
            max_rank=self.max_rank.text,
            preferred_place_id=app.settings.preferred_place_id,
            locale=app.settings.locale,
            limit=30,
        )

    def _new_search_request(self) -> int:
        """Supersede any previous search, and drop it if it hasn't started yet"""
        get_app().threadpool.cancel(SEARCH_GROUP)
        return self._search_requests.new()

    def reset(self):
        """Reset all search filters, and ignore results from any search in progress"""
        self._new_search_request()
        self.autocomplete.setText('')
        self.iconic_taxon_filters.reset()
        self.reset_ranks()
        self.search_children_switch.setChecked(False)
        self.on_reset.emit()

    def reset_ranks(self):
        """Reset rank selections, and update available ranks from settings"""
        all_ranks = get_app().settings.all_ranks
        for rank_list in (self.exact_rank, self.min_rank, self.max_rank):
            rank_list.set_ranks(all_ranks)
            rank_list.reset()

    @Slot(Taxon)
    def set_taxon(self, taxon: Taxon):
        self.selected_taxon = taxon
        self.search_children_desc.setText(
            f'Search within children of <b><i>{html.escape(taxon.name)}</i></b>'
        )


def _search_taxa(client: 'iNatDbClient', **params) -> list[Taxon]:
    return client.taxa.search(**params).all()


class IconicTaxonFilters(QWidget):
    """Filters for iconic taxa"""

    on_select = Signal(int)  # A filter was selected

    def __init__(self):
        super().__init__()
        self.button_layout = GridLayout(self, n_columns=6)
        self.setFocusPolicy(Qt.StrongFocus)
        # Non-exclusive, since multiple filters can be selected with Ctrl-click
        self.button_group = QButtonGroup(self)
        self.button_group.setExclusive(False)
        self.button_group.idClicked.connect(self.on_click)

        for id, name in SELECTABLE_ICONIC_TAXA.items():
            button = IconicTaxonButton(id, name)
            self.button_group.addButton(button, id)
            self.button_layout.addWidget(button)

    @property
    def selected_iconic_taxa(self) -> list[int]:
        return [self.button_group.id(b) for b in self.button_group.buttons() if b.isChecked()]

    def reset(self, except_id: Optional[int] = None):
        """Reset all buttons, or all except one"""
        for button in self.button_group.buttons():
            if self.button_group.id(button) != except_id:
                button.setChecked(False)

    @Slot(int)
    def on_click(self, taxon_id: int):
        """Ctrl-click to select multiple buttons. Otherwise, when pressing a button, uncheck all
        other buttons and display the corresponding taxon.
        """
        if QApplication.keyboardModifiers() != Qt.ControlModifier:
            self.reset(except_id=taxon_id)
            self.on_select.emit(taxon_id)


class IconicTaxonButton(QPushButton):
    """Button used as a filter for iconic taxa"""

    def __init__(self, taxon_id: int, name: str):
        super().__init__()
        self.taxon_id = taxon_id
        self.name = name

        photo = IconPhoto.from_iconic_taxon(name)
        self.setIconSize(QSize(45, 45))
        fetch_image_async(self._set_icon, url=photo.thumbnail_url, on_error=self._set_fallback_text)

        self.setCheckable(True)
        self.setFixedSize(50, 50)
        self.setContentsMargins(0, 0, 0, 0)
        self.setToolTip(name)

    def _set_icon(self, image: QImage):
        if not isValid(self):
            return
        if image.isNull():
            self._set_fallback_text()
        else:
            self.setIcon(QIcon(QPixmap.fromImage(image)))

    def _set_fallback_text(self, exc: Optional[Exception] = None):
        if isValid(self):
            self.setText(self.name[:4])


class RankList(HorizontalLayout):
    """Taxonomic rank dropdown"""

    def __init__(self, label: str, icon_str: str, all_ranks: bool = False):
        super().__init__()
        self.setAlignment(Qt.AlignLeft)
        self.addWidget(FAIcon(icon_str, size=20))
        self.addWidget(QLabel(label))
        self.addStretch()

        self.dropdown = QComboBox()
        self.set_ranks(all_ranks)
        self.addWidget(self.dropdown)

    def set_ranks(self, all_ranks: bool = False):
        """Replace dropdown items with either all ranks or only common ranks"""
        ranks = RANKS if all_ranks else COMMON_RANKS
        self.dropdown.clear()
        # Workaround for miscalculated padding in pyqtdarktheme
        #   (which appears to a add a check icon to the left, but doesn't account for its width)
        self.dropdown.addItems([''] + [f'{r}   ' for r in ranks[::-1]])

    def reset(self):
        self.dropdown.setCurrentIndex(0)

    @property
    def text(self) -> Optional[str]:
        return self.dropdown.currentText() or None

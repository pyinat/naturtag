"""Tests for TaxonController and TaxonTabs."""

from unittest.mock import MagicMock, call, patch

import pytest
from pyinaturalist import Photo, TaxonCount
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImage, QResizeEvent

from naturtag.constants import SELECTABLE_ICONIC_TAXA, Priority
from naturtag.controllers.taxon_controller import TaxonController, TaxonTabs
from naturtag.controllers.taxon_search import IconicTaxonButton, IconicTaxonFilters, _search_taxa
from test.conftest import ScheduledTask, _make_taxon


@pytest.fixture
def controller(qtbot, mock_app):
    mock_app.state.frequent_idx.return_value = None
    with (
        patch('naturtag.controllers.taxon_controller.get_app', return_value=mock_app),
        patch('naturtag.controllers.taxon_search.get_app', return_value=mock_app),
    ):
        ctrl = TaxonController()
    qtbot.addWidget(ctrl)
    return ctrl


@pytest.fixture
def taxon_tabs(qtbot, mock_app):
    with patch('naturtag.controllers.taxon_controller.get_app', return_value=mock_app):
        tabs = TaxonTabs(mock_app.state)
    qtbot.addWidget(tabs)
    return tabs


# --- TaxonController ---


def test_init(controller):
    assert controller.selected_taxon is None


def test_display_taxon_by_id(controller, mock_app):
    mock_app._futures.clear()
    mock_app.threadpool.schedule.reset_mock()

    controller.display_taxon_by_id(42)

    mock_app.threadpool.schedule.assert_called_once()
    assert len(mock_app._futures) == 1


def test_display_taxon_by_id__same_id_skipped(controller, mock_app):
    """No work when same taxon already selected."""
    controller.selected_taxon = _make_taxon(id=42)
    mock_app._futures.clear()
    mock_app.threadpool.schedule.reset_mock()

    controller.display_taxon_by_id(42)

    mock_app.threadpool.schedule.assert_not_called()


@pytest.mark.parametrize(
    'notify, expected_signal_count',
    [(True, 1), (False, 0)],
    ids=['notify', 'no_notify'],
)
def test_display_taxon(controller, notify, expected_signal_count):
    taxon = _make_taxon(id=50)
    on_select = MagicMock()
    controller.on_select.connect(on_select)

    with patch.object(controller.taxon_info, 'load'), patch.object(controller.taxonomy, 'load'):
        controller.display_taxon(taxon, notify=notify)

    assert controller.selected_taxon is taxon
    assert on_select.call_count == expected_signal_count


def test_lookup_during_startup(controller: TaxonController, mock_app: MagicMock) -> None:
    """Cancelling an older lookup leaves both startup jobs alone."""
    controller.tabs.load_user_taxa()
    recent, observed = mock_app._futures[-2:]
    controller.display_taxon_by_id(1)
    first_lookup = mock_app._futures[-1]
    controller.display_taxon_by_id(2)

    mock_app.threadpool.cancel.assert_called_with(group=first_lookup.group)
    assert first_lookup.group is not None
    assert first_lookup.group not in (recent.group, observed.group)


def _start_search(controller: TaxonController, mock_app: MagicMock) -> ScheduledTask:
    controller.search.search()
    task = mock_app._futures[-1]
    assert task.callback is _search_taxa
    return task


def test_search_children(controller, mock_app):
    taxon = _make_taxon(id=99)
    controller.search.selected_taxon = taxon
    controller.search.search_children_switch.setChecked(True)
    task = _start_search(controller, mock_app)

    task.run()

    call_kwargs = mock_app.client.taxa.search.call_args.kwargs
    assert 99 in call_kwargs['taxon_id']
    assert task.priority == Priority.HIGH


def test_search_children__no_taxon_selected(controller, mock_app):
    """Searching with 'search children' checked but no taxon selected should not raise."""
    assert controller.search.selected_taxon is None
    controller.search.search_children_switch.setChecked(True)
    task = _start_search(controller, mock_app)
    task.run()


def test_search__only_latest_results(controller, mock_app):
    """When searching repeatedly, queued searches are cancelled, and only the latest search
    publishes results or errors
    """
    on_results = MagicMock()
    on_message = MagicMock()
    controller.search.on_results.connect(on_results)
    controller.search.on_message.connect(on_message)
    first = _start_search(controller, mock_app)
    second = _start_search(controller, mock_app)

    mock_app.threadpool.cancel.assert_called_with('taxon_search')
    first.on_result.emit([_make_taxon(id=1)])
    first.on_error.emit(RuntimeError('stale'))
    on_results.assert_not_called()
    on_message.assert_not_called()

    second.on_result.emit([_make_taxon(id=2)])
    assert [t.id for t in on_results.call_args.args[0]] == [2]


@pytest.mark.parametrize('outcome', ['result', 'error'])
def test_search__reset_ignores_pending_search(controller, mock_app, outcome):
    on_results = MagicMock()
    on_message = MagicMock()
    controller.search.on_results.connect(on_results)
    controller.search.on_message.connect(on_message)
    signals = _start_search(controller, mock_app)

    controller.search.reset()
    if outcome == 'result':
        signals.on_result.emit([_make_taxon()])
    else:
        signals.on_error.emit(RuntimeError('offline'))

    on_results.assert_not_called()
    on_message.assert_not_called()


def test_search__error_shows_message(controller, mock_app):
    on_message = MagicMock()
    controller.on_message.connect(on_message)
    signals = _start_search(controller, mock_app)

    signals.on_error.emit(RuntimeError('offline'))

    on_message.assert_called_once_with('Taxon search failed')


@pytest.mark.parametrize(
    'outcome, expect_icon',
    [('image', True), ('null_image', False), ('error', False)],
)
def test_iconic_taxon_button__icon_or_fallback_text(qtbot, outcome, expect_icon):
    """The iconic taxon icon is loaded asynchronously, with text from the name if it fails"""
    with patch('naturtag.controllers.taxon_search.fetch_image_async') as mock_fetch:
        button = IconicTaxonButton(3, 'Aves')
    qtbot.addWidget(button)
    on_image = mock_fetch.call_args.args[0]
    on_error = mock_fetch.call_args.kwargs['on_error']

    if outcome == 'image':
        image = QImage(10, 10, QImage.Format_RGB32)
        image.fill(0)
        on_image(image)
    elif outcome == 'null_image':
        on_image(QImage())
    else:
        on_error(RuntimeError('offline'))

    assert (not button.icon().isNull()) is expect_icon
    assert button.text() == ('' if expect_icon else 'Aves')
    assert button.toolTip() == 'Aves'


@pytest.fixture
def iconic_filters(qtbot):
    filters = IconicTaxonFilters()
    qtbot.addWidget(filters)
    return filters


def _click_filter(qtbot, filters: IconicTaxonFilters, taxon_id: int, ctrl: bool = False):
    modifiers = Qt.ControlModifier if ctrl else Qt.NoModifier
    with patch(
        'naturtag.controllers.taxon_search.QApplication.keyboardModifiers', return_value=modifiers
    ):
        qtbot.mouseClick(filters.button_group.button(taxon_id), Qt.LeftButton)


def test_iconic_taxon_filters__click_selects_one(qtbot, iconic_filters):
    """A plain click selects only that filter, and displays its taxon"""
    first_id, second_id = list(SELECTABLE_ICONIC_TAXA)[:2]
    on_select = MagicMock()
    iconic_filters.on_select.connect(on_select)

    _click_filter(qtbot, iconic_filters, first_id)
    _click_filter(qtbot, iconic_filters, second_id)

    assert iconic_filters.selected_iconic_taxa == [second_id]
    assert [c.args[0] for c in on_select.call_args_list] == [first_id, second_id]


def test_iconic_taxon_filters__ctrl_click_selects_multiple(qtbot, iconic_filters):
    first_id, second_id, third_id = list(SELECTABLE_ICONIC_TAXA)[:3]
    on_select = MagicMock()
    iconic_filters.on_select.connect(on_select)

    _click_filter(qtbot, iconic_filters, first_id)
    _click_filter(qtbot, iconic_filters, second_id, ctrl=True)
    _click_filter(qtbot, iconic_filters, third_id, ctrl=True)

    assert iconic_filters.selected_iconic_taxa == [first_id, second_id, third_id]
    on_select.assert_called_once_with(first_id)

    iconic_filters.reset()
    assert iconic_filters.selected_iconic_taxa == []


def test_set_taxon__name_escaped(controller):
    controller.search.set_taxon(_make_taxon(id=1, name='<b>Danaus</b>'))
    assert '&lt;b&gt;Danaus&lt;/b&gt;' in controller.search.search_children_desc.text()


def test_set_search_results(controller):
    taxa = [_make_taxon(id=i) for i in range(3)]

    controller.set_search_results(taxa)

    assert controller.tabs.results.model().ids == [0, 1, 2]
    assert controller.tabs.currentWidget() is controller.tabs.results


def test_set_search_results__empty(controller):
    on_message = MagicMock()
    controller.on_message.connect(on_message)

    controller.set_search_results([])

    on_message.assert_any_call('No results found')


@pytest.mark.parametrize('list_name', ['results', 'recent', 'frequent', 'observed'])
def test_list_selection(controller, mock_app, list_name):
    """Selecting a card in any taxon list displays that taxon"""
    mock_app.threadpool.schedule.reset_mock()
    getattr(controller.tabs, list_name).on_select.emit(7)
    assert mock_app.threadpool.schedule.call_count == 1
    assert mock_app.threadpool.schedule.call_args.kwargs['group'] == 'taxonomy'


# --- TaxonTabs ---


def test_tabs_init(taxon_tabs):
    assert taxon_tabs.count() == 4


def test_display_recent(taxon_tabs, mock_app):
    """Populates recent and frequent tabs from taxa list."""
    t1 = _make_taxon(id=10)
    t2 = _make_taxon(id=20)
    mock_app.state.top_history = [10, 20]
    mock_app.state.top_frequent = [20]
    mock_app.state.view_count.return_value = 5

    taxon_tabs.display_recent([t1, t2])

    assert taxon_tabs.recent.model().ids == [10, 20]
    assert taxon_tabs.frequent.model().ids == [20]


@pytest.mark.parametrize(
    'viewed_id, top_history, top_frequent, expected_recent, expected_frequent',
    [
        (30, [10, 30], [30, 10], [10, 30], [30, 10]),
        (None, [10, 99], [99, 10], [10], [10]),
    ],
    ids=['viewed_while_loading', 'missing_from_results'],
)
def test_display_recent__ids_not_fetched(
    taxon_tabs, mock_app, viewed_id, top_history, top_frequent, expected_recent, expected_frequent
):
    """A taxon viewed while user taxa were loading stays in Recent and Frequent, and IDs without a
    taxon record are skipped
    """
    if viewed_id:
        mock_app.state.frequent_idx.return_value = 0
        taxon_tabs.update_history(_make_taxon(id=viewed_id))
    mock_app.state.top_history = top_history
    mock_app.state.top_frequent = top_frequent
    mock_app.state.view_count.return_value = 1

    taxon_tabs.display_recent([_make_taxon(id=10)])

    assert taxon_tabs.recent.model().ids == expected_recent
    assert taxon_tabs.frequent.model().ids == expected_frequent


def test_display_observed(taxon_tabs, mock_app):
    """Populates observed tab, calls update_observed on AppState, and saves it."""
    tc = TaxonCount(id=10, name='Species A', rank='species', count=5)

    taxon_tabs.display_observed([tc])

    assert taxon_tabs.observed.model().ids == [10]
    mock_app.state.update_observed.assert_called_once()
    mock_app.state_saver.save.assert_called_once()


@pytest.mark.parametrize(
    'frequent_idx, expect_in_frequent',
    [(None, False), (0, True)],
    ids=['new_taxon', 'frequent_taxon'],
)
def test_update_history(taxon_tabs, mock_app, frequent_idx, expect_in_frequent):
    taxon = _make_taxon(id=300)
    mock_app.state.frequent_idx.return_value = frequent_idx

    taxon_tabs.update_history(taxon)

    mock_app.state.update_history.assert_called_once_with(300)
    assert taxon_tabs.recent.contains(300)
    assert taxon_tabs.frequent.contains(300) == expect_in_frequent


def test_resize__wide(taxon_tabs):
    """Tab labels shown when width > 90*count."""
    taxon_tabs.resize(500, 400)

    assert taxon_tabs.tabText(0) == 'Results'
    assert taxon_tabs.tabText(1) == 'Recent'


def test_resize__narrow(taxon_tabs):
    """Tab labels hidden when width <= 90*count."""
    taxon_tabs.setMinimumWidth(0)
    taxon_tabs.setFixedWidth(100)
    taxon_tabs.resizeEvent(QResizeEvent(QSize(100, 400), QSize(500, 400)))

    for i in range(taxon_tabs.count()):
        assert taxon_tabs.tabText(i) == ''


@pytest.mark.parametrize('all_ranks', [False, True])
def test_search__reset_ranks(controller, mock_app, all_ranks):
    """After resetting ranks, the same rank lists are updated in place, and selecting a min/max
    rank still clears the exact rank (and vice versa)
    """
    search = controller.search
    exact_rank, min_rank = search.exact_rank, search.min_rank
    exact_rank.dropdown.setCurrentIndex(2)
    mock_app.settings.all_ranks = all_ranks

    with patch('naturtag.controllers.taxon_search.get_app', return_value=mock_app):
        search.reset_ranks()

    assert search.exact_rank is exact_rank
    assert exact_rank.dropdown.currentIndex() == 0
    assert (exact_rank.dropdown.count() > 20) is all_ranks

    exact_rank.dropdown.setCurrentIndex(2)
    min_rank.dropdown.activated.emit(1)
    assert exact_rank.dropdown.currentIndex() == 0

    min_rank.dropdown.setCurrentIndex(2)
    exact_rank.dropdown.activated.emit(1)
    assert min_rank.dropdown.currentIndex() == 0


# --- Stale taxon lookups ---


def _start_lookups(controller, mock_app, *taxon_ids: int) -> list:
    """Request each taxon by ID, and return the signals for each scheduled lookup"""
    mock_app._futures.clear()
    for taxon_id in taxon_ids:
        controller.display_taxon_by_id(taxon_id)
    return list(mock_app._futures)


def test_display_taxon_by_id__out_of_order(controller, mock_app):
    """If lookups for A and B finish in reverse order, B stays displayed"""
    lookup_a, lookup_b = _start_lookups(controller, mock_app, 1, 2)

    lookup_b.on_result.emit(_make_taxon(id=2))
    lookup_a.on_result.emit(_make_taxon(id=1))

    assert controller.selected_taxon.id == 2


def test_display_taxon_by_id__reselect_displayed(controller, mock_app):
    """Showing B, selecting A, then B again: A's late result doesn't replace B"""
    controller.display_taxon(_make_taxon(id=2))
    (lookup_a,) = _start_lookups(controller, mock_app, 1, 2)

    lookup_a.on_result.emit(_make_taxon(id=1))

    assert controller.selected_taxon.id == 2


def test_display_taxon_by_id__different_result_id(controller, mock_app):
    """A lookup result is accepted even if the API returns a different ID (e.g., merged taxa)"""
    (lookup,) = _start_lookups(controller, mock_app, 1)
    lookup.on_result.emit(_make_taxon(id=1001))
    assert controller.selected_taxon.id == 1001


def test_display_taxon__supersedes_lookup(controller, mock_app):
    """A direct display (e.g., from history or the observations tab) supersedes a pending lookup"""
    (lookup_a,) = _start_lookups(controller, mock_app, 1)
    controller.display_taxon(_make_taxon(id=3), notify=False)

    lookup_a.on_result.emit(_make_taxon(id=1))

    assert controller.selected_taxon.id == 3


@pytest.mark.parametrize('superseded', [False, True])
@pytest.mark.parametrize(
    'signal, value, message',
    [
        ('on_result', None, 'Taxon 1 not found'),
        ('on_error', OSError('offline'), 'Failed to load Taxon 1'),
    ],
    ids=['not_found', 'error'],
)
def test_display_taxon_by_id__failed(controller, mock_app, signal, value, message, superseded):
    """Show a message if a record doesn't exist or can't be loaded, unless the lookup was superseded"""
    mock_app._futures.clear()
    controller.display_taxon_by_id(1)
    lookup = mock_app._futures[-1]
    if superseded:
        controller.display_taxon_by_id(2)
    on_message = MagicMock()
    controller.on_message.connect(on_message)

    getattr(lookup, signal).emit(value)

    if superseded:
        on_message.assert_not_called()
    else:
        on_message.assert_called_once_with(message)
    assert controller.selected_taxon is None


def test_taxon_info_load__image_group(controller, mock_app):
    """The main photo and thumbnails are in the same group, and queued requests for the previous
    taxon's images are cancelled before requesting new ones
    """
    photos = [Photo(id=i, url=f'https://example.com/photos/{i}/square.jpg') for i in range(3)]
    info = controller.taxon_info
    calls = MagicMock()
    mock_app.threadpool.cancel = calls.cancel
    with patch('naturtag.controllers.taxon_view.set_pixmap_async', calls.set_pixmap):
        info.load(_make_taxon(id=1, default_photo=photos[0], taxon_photos=photos))

    assert calls.mock_calls[0] == call.cancel(info.thumbnail_group)
    assert calls.cancel.call_count == 1
    groups = [c.kwargs['group'] for c in calls.set_pixmap.call_args_list]
    assert groups == [info.thumbnail_group] * 3

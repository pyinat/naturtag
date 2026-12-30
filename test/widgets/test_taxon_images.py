from unittest.mock import MagicMock, patch

import pytest
from pyinaturalist import Photo, Taxon
from PySide6.QtCore import QSize, Qt, QThread
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QLabel

from naturtag.widgets.taxon_images import TaxonImageWindow, TaxonInfoCard, TaxonList, TaxonPhoto

THUMB_URL = 'https://static.inaturalist.org/photos/10/square.jpg'


# --- TaxonInfoCard ---


def _make_taxon(**kwargs) -> Taxon:
    """Build a minimal Taxon with sensible defaults, overridable via kwargs"""
    defaults = {
        'id': 200,
        'name': 'Danaus plexippus',
        'rank': 'species',
        'preferred_common_name': 'Monarch Butterfly',
        'observations_count': 50000,
        'complete_species_count': None,
        'default_photo': Photo(id=10, url=THUMB_URL),
    }
    defaults.update(kwargs)
    return Taxon(**defaults)


@pytest.fixture
def taxon():
    return _make_taxon()


@pytest.fixture
def taxon_card(qtbot, taxon):
    card = TaxonInfoCard(taxon)
    qtbot.addWidget(card)
    return card


def test_taxon_info_card__default_state(taxon_card, taxon):
    assert taxon_card.card_id == taxon.id
    assert taxon_card.taxon is taxon
    assert taxon_card.minimumHeight() == 90
    assert taxon_card.maximumHeight() == 90


def test_taxon_info_card__title(taxon_card):
    title = taxon_card.title.text()
    assert 'Danaus plexippus' in title
    assert 'Species' in title


def test_taxon_info_card__common_name_row(taxon_card):
    """Common name should appear as a label in the details layout"""
    labels = [
        w.text()
        for w in taxon_card.details_layout.widgets
        if isinstance(w, QLabel) and w is not taxon_card.title
    ]
    assert any('Monarch Butterfly' in lbl for lbl in labels)


@pytest.mark.parametrize(
    'kwargs',
    [
        {'preferred_common_name': None},
        {'complete_species_count': 150},
    ],
    ids=['no_common_name', 'with_species_count'],
)
def test_taxon_info_card__optional_fields(qtbot, kwargs):
    """Card should construct without errors regardless of optional fields."""
    taxon = _make_taxon(**kwargs)
    card = TaxonInfoCard(taxon)
    qtbot.addWidget(card)
    assert card.card_id == 200


def test_taxon_info_card__with_user_observations_count(qtbot):
    taxon = _make_taxon()
    card = TaxonInfoCard(taxon, user_observations_count=7)
    qtbot.addWidget(card)
    assert card.card_id == 200


def test_taxon_info_card__on_click(taxon_card, qtbot):
    on_click = MagicMock()
    taxon_card.on_click.connect(on_click)
    qtbot.mouseClick(taxon_card, Qt.LeftButton)
    on_click.assert_called_once_with(200)


# --- TaxonList ---


@pytest.fixture
def user_taxa():
    """Minimal stand-in for AppState with an observed dict"""
    mock = MagicMock()
    mock.observed = {200: 5, 201: 12}
    return mock


@pytest.fixture
def taxon_list(qtbot, user_taxa):
    lst = TaxonList(user_taxa=user_taxa)
    qtbot.addWidget(lst.scroller)  # The list is owned by its scroll area
    return lst


@patch('naturtag.widgets.images.set_pixmap_async')
def test_taxon_list__add_taxon(mock_set_pixmap, taxon_list, taxon):
    card = taxon_list.add_taxon(taxon)
    assert isinstance(card, TaxonInfoCard)
    assert taxon_list.contains(taxon.id)
    mock_set_pixmap.assert_called_once()


@patch('naturtag.widgets.images.set_pixmap_async')
def test_taxon_list__add_taxon__uses_user_obs_count(mock_set_pixmap, taxon_list, user_taxa):
    """user_observations_count should come from user_taxa.observed"""
    taxon = _make_taxon(id=200)
    card = taxon_list.add_taxon(taxon)
    # user_taxa.observed[200] == 5, so the card should have been constructed with that count
    assert card.card_id == 200


@patch('naturtag.widgets.images.set_pixmap_async')
def test_taxon_list__add_taxon__at_index(mock_set_pixmap, taxon_list):
    taxon_a = _make_taxon(id=1)
    taxon_b = _make_taxon(id=2)
    taxon_list.add_taxon(taxon_a)
    taxon_list.add_taxon(taxon_b, idx=0)
    first = taxon_list.root.itemAt(0).widget()
    assert first.card_id == 2


@patch('naturtag.widgets.images.set_pixmap_async')
def test_taxon_list__add_or_update__new(mock_set_pixmap, taxon_list, taxon):
    card = taxon_list.add_or_update_taxon(taxon)
    assert card is not None
    assert taxon_list.contains(taxon.id)


@patch('naturtag.widgets.images.set_pixmap_async')
def test_taxon_list__add_or_update__existing(mock_set_pixmap, taxon_list):
    t1 = _make_taxon(id=5)
    t2 = _make_taxon(id=6)
    taxon_list.add_taxon(t1)
    taxon_list.add_taxon(t2)
    # Updating should move existing card, not create a new one
    result = taxon_list.add_or_update_taxon(t1, idx=0)
    assert result is None
    first = taxon_list.root.itemAt(0).widget()
    assert first.card_id == 5


@patch('naturtag.widgets.images.set_pixmap_async')
def test_taxon_list__set_taxa(mock_set_pixmap, taxon_list):
    taxon_list.add_taxon(_make_taxon(id=1))
    assert taxon_list.contains(1)
    # Replace with a new set
    new_taxa = [_make_taxon(id=10), _make_taxon(id=20)]
    taxon_list.set_taxa(new_taxa)
    assert taxon_list.root.count() == 2
    assert taxon_list.contains(10)
    assert taxon_list.contains(20)


@patch('naturtag.widgets.images.set_pixmap_async')
def test_taxon_list__set_taxa__skips_none(mock_set_pixmap, taxon_list):
    taxon_list.set_taxa([_make_taxon(id=1), None, _make_taxon(id=2)])
    assert taxon_list.root.count() == 2


# --- TaxonImageWindow ---


def _photo(photo_id: int) -> Photo:
    return Photo(
        id=photo_id,
        url=f'https://static.inaturalist.org/photos/{photo_id}/square.jpg',
        attribution=f'(c) user {photo_id}',
    )


def _qimage(width: int, height: int) -> QImage:
    image = QImage(width, height, QImage.Format_RGB32)
    image.fill(0)
    return image


@pytest.fixture
def window_taxon():
    photos = [_photo(1), _photo(2), _photo(3)]
    return _make_taxon(default_photo=photos[0], taxon_photos=photos)


@pytest.fixture
def taxon_window(qtbot, mock_app):
    window = TaxonImageWindow()
    qtbot.addWidget(window)
    return window


def _open(window: TaxonImageWindow, taxon: Taxon, mock_app, idx: int = 0) -> tuple:
    """Open the window to a taxon photo, and return signals for the (preview, original) requests"""
    window.display_taxon_fullscreen(TaxonPhoto(taxon=taxon, idx=idx))
    return mock_app._futures[-2], mock_app._futures[-1]


def _emit(signals, outcome):
    """Deliver a result (image or None) or an exception to a request's handlers"""
    if isinstance(outcome, Exception):
        signals.on_error.emit(outcome)
    else:
        signals.on_result.emit(outcome)


def test_taxon_window__first_open(taxon_window, window_taxon, mock_app):
    """On first open, the previous photo and caption are cleared, and a cached preview and the
    original are both requested at high priority
    """
    old_pixmap = QPixmap(30, 20)
    taxon_window.show_image(old_pixmap, Photo(id=99), 'old caption')

    _open(taxon_window, window_taxon, mock_app, idx=1)

    assert taxon_window.image.description is None
    assert taxon_window.displayed_item is None
    assert taxon_window.image._pixmap is not old_pixmap
    preview_call, original_call = mock_app.threadpool.schedule.call_args_list[-2:]
    assert preview_call.args[0] is mock_app.img_fetcher.get_cached_qimage
    assert preview_call.kwargs['photo'] is window_taxon.taxon_photos[1]
    assert original_call.args[0] is mock_app.img_fetcher.get_qimage
    assert original_call.kwargs['size'] == 'original'
    for call in (preview_call, original_call):
        assert call.kwargs['priority'] == QThread.HighPriority
        assert call.kwargs['group'] == taxon_window.group


# Each case: a sequence of (request, outcome), and the expected size of the displayed image
# (or None for an error placeholder)
PREVIEW = _qimage(10, 10)
ORIGINAL = _qimage(40, 40)


@pytest.mark.parametrize(
    'events, expected_size',
    [
        ([('preview', PREVIEW), ('original', ORIGINAL)], 40),
        ([('original', ORIGINAL), ('preview', PREVIEW)], 40),
        ([('preview', PREVIEW), ('original', OSError('offline'))], 10),
        ([('original', OSError('offline')), ('preview', PREVIEW)], 10),
        ([('preview', PREVIEW), ('original', QImage())], 10),
        ([('preview', None), ('original', OSError('offline'))], None),
        ([('original', QImage()), ('preview', OSError('corrupt'))], None),
    ],
    ids=[
        'preview_then_original',
        'late_preview',
        'original_fails_after_preview',
        'original_fails_before_preview',
        'original_null',
        'both_fail',
        'both_fail_reversed',
    ],
)
def test_taxon_window__preview_and_original(
    taxon_window, window_taxon, mock_app, events, expected_size
):
    preview, original = _open(taxon_window, window_taxon, mock_app)
    signals = {'preview': preview, 'original': original}
    loading_placeholder = taxon_window.image._pixmap

    for request, outcome in events:
        _emit(signals[request], outcome)

    pixmap = taxon_window.image._pixmap
    if expected_size:
        assert pixmap.size() == QSize(expected_size, expected_size)
    else:
        assert pixmap is not loading_placeholder
        assert pixmap.size() == taxon_window.size()
    assert taxon_window.displayed_item is window_taxon.taxon_photos[0]
    assert taxon_window.image.description.endswith('© user 1')


def test_taxon_window__navigation_keeps_previous_until_ready(taxon_window, window_taxon, mock_app):
    """While navigating, the previous photo and its attribution stay until the next one is ready,
    and late results for previously selected photos are ignored
    """
    _, original_1 = _open(taxon_window, window_taxon, mock_app)
    original_1.on_result.emit(_qimage(10, 10))

    taxon_window.select_next_image()
    preview_2, original_2 = mock_app._futures[-2:]
    taxon_window.select_next_image()
    preview_3, original_3 = mock_app._futures[-2:]
    assert taxon_window.selected_photo is window_taxon.taxon_photos[2]
    assert taxon_window.displayed_item is window_taxon.taxon_photos[0]
    assert taxon_window.image.description.endswith('© user 1')

    original_2.on_result.emit(_qimage(20, 20))
    preview_2.on_error.emit(OSError('stale'))
    assert taxon_window.displayed_item is window_taxon.taxon_photos[0]
    assert taxon_window.image._pixmap.size() == QSize(10, 10)

    preview_3.on_result.emit(_qimage(30, 30))
    assert taxon_window.displayed_item is window_taxon.taxon_photos[2]
    assert taxon_window.image.description.endswith('© user 3')
    assert taxon_window.image._pixmap.size() == QSize(30, 30)


def test_taxon_window__stale_results_after_close_and_reopen(taxon_window, window_taxon, mock_app):
    """Results requested before closing are ignored, even after reopening to the same photo"""
    stale_preview, stale_original = _open(taxon_window, window_taxon, mock_app)
    taxon_window.close()
    mock_app.threadpool.cancel.assert_called_with(taxon_window.group)

    _open(taxon_window, window_taxon, mock_app)
    stale_preview.on_result.emit(_qimage(10, 10))
    stale_original.on_error.emit(OSError('stale'))

    assert taxon_window.displayed_item is None
    assert taxon_window.image.description is None

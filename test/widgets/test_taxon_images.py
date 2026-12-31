from unittest.mock import MagicMock

import pytest
from pyinaturalist import Photo, Taxon
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImage, QPixmap

from naturtag.constants import Priority
from naturtag.widgets.item_views import DetailRowsRole, IdRole, ObjectRole, SubtitleRole
from naturtag.widgets.taxon_images import TaxonImageWindow, TaxonList, TaxonPhoto

THUMB_URL = 'https://static.inaturalist.org/photos/10/square.jpg'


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
    qtbot.addWidget(lst)
    return lst


def _row_data(taxon_list: TaxonList, row: int = 0, role=Qt.DisplayRole):
    model = taxon_list.model()
    return model.data(model.index(row), role)


def test_taxon_list__card_data(taxon_list, taxon):
    taxon_list.set_items([taxon])
    assert _row_data(taxon_list) == 'Species: Danaus plexippus'
    assert _row_data(taxon_list, role=SubtitleRole) == 'Monarch Butterfly'
    assert _row_data(taxon_list, role=IdRole) == 200
    assert _row_data(taxon_list, role=ObjectRole) is taxon
    assert taxon_list.model().card_height == 90


@pytest.mark.parametrize(
    'kwargs, expected_row',
    [
        ({}, [('fa6s.binoculars', '50K'), ('fa5s.user', '5')]),
        (
            {'complete_species_count': 150},
            [('fa6s.binoculars', '50K'), ('mdi.leaf', '150'), ('fa5s.user', '5')],
        ),
        ({'id': 300, 'observations_count': None}, [('fa6s.binoculars', '0')]),
    ],
    ids=['with_user_count', 'with_species_count', 'no_counts'],
)
def test_taxon_list__detail_rows(taxon_list, kwargs, expected_row):
    taxon_list.set_items([_make_taxon(**kwargs)])
    assert _row_data(taxon_list, role=DetailRowsRole) == [expected_row]


def test_taxon_list__no_common_name(taxon_list):
    taxon_list.set_items([_make_taxon(preferred_common_name=None)])
    assert _row_data(taxon_list, role=SubtitleRole) == ''


def test_taxon_list__title_escaped(taxon_list):
    taxon_list.set_items([_make_taxon(name='<b>Danaus</b>')])
    assert _row_data(taxon_list) == 'Species: <b>Danaus</b>'


def test_taxon_list__add_or_move(taxon_list):
    taxon_list.set_items([_make_taxon(id=5), _make_taxon(id=6)])
    assert taxon_list.add_or_move(_make_taxon(id=7)) is True
    assert taxon_list.add_or_move(_make_taxon(id=6), idx=0) is False
    assert taxon_list.model().ids == [6, 7, 5]
    assert taxon_list.contains(7)
    assert not taxon_list.contains(8)


def test_taxon_list__set_items__skips_none(taxon_list):
    taxon_list.set_items([_make_taxon(id=1), None, _make_taxon(id=2)])
    assert taxon_list.model().ids == [1, 2]


def test_taxon_list__on_select(qtbot, taxon_list, taxon):
    taxon_list.resize(400, 300)
    taxon_list.show()
    taxon_list.set_items([taxon])
    on_select = MagicMock()
    taxon_list.on_select.connect(on_select)
    rect = taxon_list.visualRect(taxon_list.model().index(0))
    qtbot.mouseClick(taxon_list.viewport(), Qt.LeftButton, pos=rect.center())
    on_select.assert_called_once_with(200)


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
        assert call.kwargs['priority'] == Priority.HIGH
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

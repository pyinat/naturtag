import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import shiboken6
from PIL import Image
from pyinaturalist import Photo
from PySide6.QtCore import QSize, Qt, QThread
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import QLabel

from naturtag.widgets.images import (
    FAIcon,
    FrameKey,
    ImageWindow,
    InfoCard,
    InfoCardList,
    PixmapLabel,
    SwappableIcon,
    format_int,
    get_cached_pixmap,
    load_local_frame,
    load_local_image,
    rounded_pixmap,
    set_pixmap_async,
)
from naturtag.widgets.style import fa_pixmap, set_theme
from test.conftest import SAMPLE_DATA_DIR, _make_rotated_jpeg


@pytest.fixture
def pixmap_label(qtbot):
    label = PixmapLabel()
    qtbot.addWidget(label)
    return label


@pytest.fixture
def sample_pixmap():
    """A small non-null pixmap for testing"""
    return QPixmap(200, 100)


@pytest.fixture
def info_card(qtbot):
    card = InfoCard(card_id=42)
    qtbot.addWidget(card)
    return card


@pytest.fixture
def image_window(qtbot, mock_app):
    window = ImageWindow()
    qtbot.addWidget(window)
    return window


@pytest.fixture
def info_card_list(qtbot):
    card_list = InfoCardList()
    # The list is owned by its scroll area, so register the scroll area instead. Otherwise
    # deleting the list could also free the scroll area, which would delete the list again.
    qtbot.addWidget(card_list.scroller)
    return card_list


@pytest.mark.parametrize(
    'value, expected',
    [
        (0, '0'),
        (999, '999'),
        (1000, '1000'),
        (9999, '9999'),
        (10000, '10K'),
        (50000, '50K'),
        (999999, '999K'),
        (1000000, '1M'),
        (5000000, '5M'),
    ],
)
def test_format_int(value, expected):
    assert format_int(value) == expected


# --- SwappableIcon ---


@pytest.fixture
def swappable_icon(qtbot, mock_app):
    icon = SwappableIcon('mdi.bird', secondary=True, size=20)
    qtbot.addWidget(icon)
    return icon


def test_swappable_fa_icon__set_primary__changes_pixmap(swappable_icon):
    """set_primary() swaps between primary and secondary pixmaps."""
    secondary_pixmap = swappable_icon.pixmap().toImage()

    swappable_icon.set_primary(True)
    primary_pixmap = swappable_icon.pixmap().toImage()

    swappable_icon.set_primary(False)
    restored_pixmap = swappable_icon.pixmap().toImage()

    assert primary_pixmap != secondary_pixmap
    assert restored_pixmap == secondary_pixmap


# --- PixmapLabel ---


def test_pixmap_label__default_state(pixmap_label):
    assert pixmap_label._pixmap is not None
    assert pixmap_label._pixmap.isNull()
    assert pixmap_label.path is None
    assert pixmap_label.description is None
    assert pixmap_label.rounded is False
    assert pixmap_label.scale is True
    assert pixmap_label.idx == 0


def test_pixmap_label__init_with_pixmap(qtbot, sample_pixmap):
    label = PixmapLabel(pixmap=sample_pixmap)
    qtbot.addWidget(label)
    assert not label._pixmap.isNull()
    assert label._pixmap.width() == 200
    assert label._pixmap.height() == 100


def test_pixmap_label__init_with_options(qtbot):
    label = PixmapLabel(description='test desc', rounded=True, scale=False, idx=5)
    qtbot.addWidget(label)
    assert label.description == 'test desc'
    assert label.rounded is True
    assert label.scale is False
    assert label.idx == 5


def test_pixmap_label__set_pixmap(pixmap_label, sample_pixmap):
    pixmap_label.setPixmap(sample_pixmap)
    assert not pixmap_label._pixmap.isNull()
    assert pixmap_label._pixmap.width() == 200
    assert pixmap_label._pixmap.height() == 100


def test_pixmap_label__clear(pixmap_label, sample_pixmap):
    pixmap_label.setPixmap(sample_pixmap)
    assert not pixmap_label._pixmap.isNull()
    pixmap_label.clear()
    assert pixmap_label._pixmap.isNull()


def test_pixmap_label__height_for_width(pixmap_label, sample_pixmap):
    """heightForWidth should preserve the original aspect ratio (200:100 = 2:1)"""
    pixmap_label.setPixmap(sample_pixmap)
    assert pixmap_label.heightForWidth(400) == 200
    assert pixmap_label.heightForWidth(100) == 50


def test_pixmap_label__height_for_width__no_pixmap(pixmap_label):
    """Without a pixmap, heightForWidth falls back to current widget height"""
    pixmap_label.resize(300, 150)
    assert pixmap_label.heightForWidth(999) == 150


def test_pixmap_label__scaled_pixmap__null(pixmap_label):
    """Null pixmap is returned as-is"""
    result = pixmap_label.scaledPixmap()
    assert result.isNull()


def test_pixmap_label__scaled_pixmap__no_scale(qtbot, sample_pixmap):
    """With scale=False, the original pixmap is returned unmodified"""
    label = PixmapLabel(pixmap=sample_pixmap, scale=False)
    qtbot.addWidget(label)
    label.resize(50, 50)
    result = label.scaledPixmap()
    assert result.width() == 200
    assert result.height() == 100


def test_pixmap_label__scaled_pixmap__with_scale(pixmap_label, sample_pixmap):
    """With scale=True (default), the pixmap is scaled to fit the widget"""
    pixmap_label.resize(100, 100)
    pixmap_label.setPixmap(sample_pixmap)
    result = pixmap_label.scaledPixmap()
    # Scaled to fit 100x100 while keeping 2:1 aspect ratio → 100x50
    assert result.width() == 100
    assert result.height() == 50


def test_pixmap_label__size_hint(pixmap_label, sample_pixmap):
    pixmap_label.resize(100, 100)
    pixmap_label.setPixmap(sample_pixmap)
    hint = pixmap_label.sizeHint()
    assert hint == QSize(100, 50)


@pytest.mark.parametrize(
    'button, expect_called',
    [(Qt.LeftButton, True), (Qt.RightButton, False)],
    ids=['left_click', 'right_click_ignored'],
)
def test_pixmap_label__on_click(pixmap_label, qtbot, button, expect_called):
    on_click = MagicMock()
    pixmap_label.on_click.connect(on_click)
    qtbot.mouseClick(pixmap_label, button)
    assert on_click.called == expect_called


# --- ImageWindow ---


def _qimage(width: int, height: int) -> QImage:
    image = QImage(width, height, QImage.Format_RGB32)
    image.fill(0)
    return image


def _current_request(mock_app) -> tuple:
    """Get the call and signals for the most recent image request to be displayed (rather than
    preloaded)
    """
    calls = mock_app.threadpool.schedule.call_args_list
    idx = max(i for i, c in enumerate(calls) if c.kwargs['priority'] == QThread.HighPriority)
    return calls[idx], mock_app._futures[idx]


def _run_decode(mock_app):
    """Run the current local image decode, like a worker would, and deliver its result"""
    call, signals = _current_request(mock_app)
    kwargs = {k: call.kwargs[k] for k in ('path', 'target_size', 'cached')}
    signals.on_result.emit(call.args[0](**kwargs))


def _complete(window, mock_app, image: QImage, signals=None):
    """Deliver a decoded image for the current request (or other given request signals)"""
    call, current = _current_request(mock_app)
    signals = signals or current
    path = call.kwargs['path'] if signals is current else Path('other')
    signals.on_result.emit((FrameKey(path, 0, 0, window.target_size()[0]), image))


def test_image_window__display_image_fullscreen__exif_orientation(image_window, mock_app, tmp_path):
    img_path = _make_rotated_jpeg(tmp_path / 'rotated.jpg')
    image_window.display_image_fullscreen(img_path, [img_path])
    _run_decode(mock_app)
    assert image_window.image._pixmap.size() == QSize(100, 200)


def test_image_window__display_image_fullscreen__non_raw(image_window, mock_app, tmp_path):
    img_path = tmp_path / 'test.jpg'
    Image.new('RGB', (50, 50), color='red').save(img_path)

    image_window.display_image_fullscreen(img_path, [img_path])
    _run_decode(mock_app)

    assert image_window.image._pixmap.size() == QSize(50, 50)
    assert image_window.image.description == str(img_path)
    assert image_window.displayed_item == img_path


@pytest.mark.parametrize('raw', [False, True])
def test_image_window__display_image_fullscreen__first_open_shows_placeholder(
    image_window, mock_app, raw
):
    """On first open, the previous image and caption are cleared, and the image is decoded at
    high priority in a separate thread
    """
    path = SAMPLE_DATA_DIR / 'IMG20210310_120958.ORF' if raw else Path('img.jpg')
    old_pixmap = QPixmap(30, 20)
    image_window.show_image(old_pixmap, Path('old.jpg'), 'old.jpg')

    image_window.display_image_fullscreen(path, [path])

    assert image_window.image.description is None
    assert image_window.displayed_item is None
    assert image_window.image._pixmap is not old_pixmap
    assert not image_window.image._pixmap.isNull()
    assert len(mock_app._futures) == 1
    call = mock_app.threadpool.schedule.call_args
    assert call.args[0] is load_local_frame
    assert call.kwargs['priority'] == QThread.HighPriority
    assert call.kwargs['group'] == image_window.group


def test_image_window__raw_applies_result_on_completion(image_window, mock_app):
    raw_path = SAMPLE_DATA_DIR / 'raw_without_sidecar.ORF'
    image_window.display_image_fullscreen(raw_path, [raw_path])

    _complete(image_window, mock_app, _qimage(30, 20))

    assert image_window.image._pixmap.size() == QSize(30, 20)
    assert image_window.displayed_item == raw_path


@pytest.mark.parametrize('failure', ['null', 'error'])
def test_image_window__decode_failure_shows_error_placeholder(image_window, mock_app, failure):
    """A failed or null decode shows an error placeholder with the requested path"""
    path = Path('broken.jpg')
    image_window.display_image_fullscreen(path, [path])
    loading_placeholder = image_window.image._pixmap

    if failure == 'null':
        _complete(image_window, mock_app, QImage())
    else:
        _current_request(mock_app)[1].on_error.emit(OSError('unreadable'))

    assert image_window.image._pixmap is not loading_placeholder
    assert not image_window.image._pixmap.isNull()
    assert image_window.image.description == str(path)
    assert image_window.displayed_item == path


def test_image_window__navigation_keeps_previous_until_ready(image_window, mock_app):
    """While navigating, the previous image and its caption stay until the next one is ready, and
    a late result for a previously selected image is ignored
    """
    path_1, path_2, path_3 = Path('1.jpg'), Path('2.jpg'), Path('3.jpg')
    image_window.display_image_fullscreen(path_1, [path_1, path_2, path_3])
    _complete(image_window, mock_app, _qimage(10, 10))

    image_window.select_next_image()
    _, future_2 = _current_request(mock_app)
    image_window.select_next_image()
    assert image_window.selected_path == path_3
    assert image_window.displayed_item == path_1
    assert image_window.image.description == str(path_1)
    assert image_window.image._pixmap.size() == QSize(10, 10)

    future_2.on_result.emit(
        (FrameKey(path_2, 0, 0, image_window.target_size()[0]), _qimage(20, 20))
    )
    future_2.on_error.emit(OSError('stale'))
    assert image_window.displayed_item == path_1
    assert image_window.image._pixmap.size() == QSize(10, 10)

    _complete(image_window, mock_app, _qimage(30, 30))
    assert image_window.displayed_item == path_3
    assert image_window.image.description == str(path_3)
    assert image_window.image._pixmap.size() == QSize(30, 30)


def test_image_window__stale_result_after_close_and_reopen(image_window, mock_app):
    """Closing cancels queued requests, and a result from before closing is ignored, even after
    reopening at the same path
    """
    path = Path('1.jpg')
    image_window.display_image_fullscreen(path, [path])
    _, stale_future = _current_request(mock_app)

    image_window.close()
    mock_app.threadpool.cancel.assert_called_with(image_window.group)
    image_window.display_image_fullscreen(path, [path])
    stale_future.on_result.emit(
        (FrameKey(path, 1, 1, image_window.target_size()[0]), _qimage(30, 20))
    )

    assert image_window.displayed_item is None

    _complete(image_window, mock_app, _qimage(40, 20))
    assert image_window.image._pixmap.size() == QSize(40, 20)


def test_image_window__remove_image(image_window, mock_app):
    """Delete is ignored while the next image is still loading, and otherwise removes only the
    displayed image
    """
    path_1, path_2, path_3 = Path('1.jpg'), Path('2.jpg'), Path('3.jpg')
    on_remove = MagicMock()
    image_window.on_remove.connect(on_remove)
    image_window.display_image_fullscreen(path_1, [path_1, path_2, path_3])

    # Nothing displayed yet
    image_window.remove_image()
    on_remove.assert_not_called()

    _complete(image_window, mock_app, _qimage(10, 10))
    image_window.select_next_image()
    # Path 2 selected, but path 1 still displayed
    image_window.remove_image()
    on_remove.assert_not_called()

    _complete(image_window, mock_app, _qimage(10, 10))
    image_window.remove_image()
    on_remove.assert_called_once_with(path_2)
    assert image_window.image_paths == [path_1, path_3]
    assert image_window.selected_path == path_3


@pytest.mark.parametrize('raw', [False, True])
def test_load_local_image(raw, tmp_path):
    if raw:
        path = SAMPLE_DATA_DIR / 'IMG20210310_120958.ORF'
    else:
        path = tmp_path / 'test.png'
        Image.new('RGB', (30, 20)).save(path)

    image = load_local_image(path)

    assert isinstance(image, QImage)
    assert not image.isNull()


# --- InfoCard ---


def test_info_card__default_state(info_card):
    assert info_card.card_id == 42
    assert info_card.title.text() == ''
    assert info_card.thumbnail is not None


def test_info_card__init_without_id(qtbot):
    card = InfoCard()
    qtbot.addWidget(card)
    assert card.card_id is None


def test_info_card__title(info_card):
    info_card.title.setText('Species Name')
    assert info_card.title.text() == 'Species Name'


def test_info_card__add_row__widget(info_card):
    label = QLabel('extra info')
    info_card.add_row(label)
    assert label.parent() is not None


def test_info_card__add_row__layout(info_card):
    from naturtag.widgets.layouts import HorizontalLayout

    layout = HorizontalLayout()
    layout.addWidget(QLabel('a'))
    info_card.add_row(layout)
    assert info_card.details_layout.count() > 1


@pytest.mark.parametrize(
    'button, expect_called',
    [(Qt.LeftButton, True), (Qt.RightButton, False)],
    ids=['left_click', 'right_click_ignored'],
)
def test_info_card__on_click(info_card, qtbot, button, expect_called):
    on_click = MagicMock()
    info_card.on_click.connect(on_click)
    qtbot.mouseClick(info_card, button)
    assert on_click.called == expect_called


def test_info_card__hover__shows_overlay(info_card, qtbot):
    # Use isHidden() since isVisible() requires all ancestors to be shown
    assert info_card.thumbnail.overlay.isHidden()
    info_card.enterEvent(None)
    assert not info_card.thumbnail.overlay.isHidden()
    info_card.leaveEvent(None)
    assert info_card.thumbnail.overlay.isHidden()


# --- InfoCardList ---


def _make_card(qtbot, card_id):
    card = InfoCard(card_id=card_id)
    qtbot.addWidget(card)
    return card


@patch('naturtag.widgets.images.set_pixmap_async')
def test_info_card_list__add_card(mock_set_pixmap, info_card_list, qtbot):
    card = _make_card(qtbot, 1)
    info_card_list.add_card(card, thumbnail_url='https://example.com/img.jpg')
    assert info_card_list.contains(1)
    mock_set_pixmap.assert_called_once()


@patch('naturtag.widgets.images.set_pixmap_async')
def test_info_card_list__add_card__at_index(mock_set_pixmap, info_card_list, qtbot):
    card_a = _make_card(qtbot, 1)
    card_b = _make_card(qtbot, 2)
    info_card_list.add_card(card_a, thumbnail_url='https://example.com/a.jpg')
    info_card_list.add_card(card_b, thumbnail_url='https://example.com/b.jpg', idx=0)
    # card_b was inserted at index 0, so it should be the first widget
    first = info_card_list.root.itemAt(0).widget()
    assert first.card_id == 2


@patch('naturtag.widgets.images.set_pixmap_async')
def test_info_card_list__get_card_by_id(mock_set_pixmap, info_card_list, qtbot):
    card = _make_card(qtbot, 7)
    info_card_list.add_card(card, thumbnail_url='https://example.com/img.jpg')
    assert info_card_list.get_card_by_id(7) is card
    assert info_card_list.get_card_by_id(999) is None


@patch('naturtag.widgets.images.set_pixmap_async')
def test_info_card_list__contains(mock_set_pixmap, info_card_list, qtbot):
    card = _make_card(qtbot, 3)
    info_card_list.add_card(card, thumbnail_url='https://example.com/img.jpg')
    assert info_card_list.contains(3)
    assert not info_card_list.contains(99)


@patch('naturtag.widgets.images.set_pixmap_async')
def test_info_card_list__clear(mock_set_pixmap, info_card_list, qtbot):
    for i in range(3):
        info_card_list.add_card(_make_card(qtbot, i), thumbnail_url='https://example.com/img.jpg')
    assert info_card_list.root.count() == 3
    info_card_list.clear()
    assert info_card_list.root.count() == 0


@patch('naturtag.widgets.images.set_pixmap_async')
def test_info_card_list__move_card(mock_set_pixmap, info_card_list, qtbot):
    for i in range(3):
        info_card_list.add_card(_make_card(qtbot, i), thumbnail_url='https://example.com/img.jpg')
    # Move card 2 to position 0
    assert info_card_list.move_card(2, idx=0)
    first = info_card_list.root.itemAt(0).widget()
    assert first.card_id == 2


@patch('naturtag.widgets.images.set_pixmap_async')
def test_info_card_list__move_card__not_found(mock_set_pixmap, info_card_list):
    assert not info_card_list.move_card(999)


@patch('naturtag.widgets.images.set_pixmap_async')
def test_info_card_list__cards_iterator(mock_set_pixmap, info_card_list, qtbot):
    for i in range(3):
        info_card_list.add_card(_make_card(qtbot, i), thumbnail_url='https://example.com/img.jpg')
    card_ids = [c.card_id for c in info_card_list.cards]
    assert card_ids == [0, 1, 2]


# --- Async image requests ---


@pytest.mark.real_pixmap
def test_set_pixmap_async__superseded_request(pixmap_label, mock_app):
    """If two requests for the same label finish in reverse order, the second image is shown"""
    mock_app._futures.clear()
    set_pixmap_async(pixmap_label, url='https://example.com/1.jpg')
    set_pixmap_async(pixmap_label, url='https://example.com/2.jpg')
    first, second = mock_app._futures

    second.on_result.emit(QImage(20, 10, QImage.Format_RGB32))
    first.on_result.emit(QImage(30, 30, QImage.Format_RGB32))

    assert pixmap_label._pixmap.size() == QSize(20, 10)


@pytest.mark.real_pixmap
def test_set_pixmap_async__deleted_label(qtbot, mock_app):
    """Results and errors for a deleted label are ignored"""
    label = PixmapLabel()
    mock_app._futures.clear()
    set_pixmap_async(label, url='https://example.com/1.jpg')
    (signals,) = mock_app._futures
    shiboken6.delete(label)

    signals.on_result.emit(QImage(20, 10, QImage.Format_RGB32))
    signals.on_error.emit(RuntimeError('failed'))


# --- Painting ---


@pytest.mark.parametrize('dpr', [1.0, 2.0])
def test_rounded_pixmap(qapp, dpr):
    """Rounded corners are transparent, and size and pixel ratio are preserved"""
    pixmap = QPixmap(100, 60)
    pixmap.fill(Qt.red)
    pixmap.setDevicePixelRatio(dpr)

    result = rounded_pixmap(pixmap, 6)

    assert result.size() == QSize(100, 60)
    assert result.devicePixelRatio() == dpr
    image = result.toImage()
    assert image.pixelColor(0, 0).alpha() == 0
    assert image.pixelColor(50, 30).alpha() == 255


@pytest.mark.parametrize('fast', [True, False], ids=['fast', 'smooth'])
@pytest.mark.parametrize('rounded', [False, True])
def test_pixmap_label__scaled_at_2x(qtbot, fast, rounded):
    """Scaled pixmaps keep full physical resolution on a 2x screen, and the label's logical size"""
    label = PixmapLabel(pixmap=QPixmap(400, 400), rounded=rounded)
    qtbot.addWidget(label)
    label.resize(100, 50)

    with patch.object(PixmapLabel, 'devicePixelRatioF', return_value=2.0):
        scaled = label.scaledPixmap(Qt.FastTransformation if fast else None)

    assert scaled.size() == QSize(100, 100)
    assert scaled.devicePixelRatio() == 2.0
    assert scaled.deviceIndependentSize().toSize() == QSize(50, 50)


def test_pixmap_label__rounded_without_scaling(qtbot):
    label = PixmapLabel(pixmap=QPixmap(80, 80), rounded=True, scale=False)
    qtbot.addWidget(label)
    assert label.pixmap().toImage().pixelColor(0, 0).alpha() == 0


def test_fa_pixmap__cached(qapp):
    first = fa_pixmap('fa5s.check', 20)
    assert fa_pixmap('fa5s.check', (20, 20)) is first
    assert fa_pixmap('fa5s.check', 20, secondary=True) is not first
    assert fa_pixmap('fa5s.check', 20, mode=QIcon.Mode.Disabled) is not first


def test_fa_pixmap__device_pixel_ratio(qapp):
    pixmap = fa_pixmap('fa5s.check', 20, dpr=2.0)
    assert pixmap.size() == QSize(40, 40)
    assert pixmap.devicePixelRatio() == 2.0
    assert fa_pixmap('fa5s.check', 20, dpr=1.0).size() == QSize(20, 20)


def test_set_theme__clears_icon_pixmaps(qapp):
    first = fa_pixmap('fa5s.check', 20)
    set_theme(dark_mode=True)
    assert fa_pixmap('fa5s.check', 20) is not first


def test_fa_icon__set_enabled__skips_unchanged(qtbot, mock_app):
    icon = FAIcon('fa5s.check')
    qtbot.addWidget(icon)
    with patch.object(icon, 'setPixmap') as mock_set_pixmap:
        icon.set_enabled(True)
        mock_set_pixmap.assert_not_called()
        icon.set_enabled(False)
        icon.set_enabled(False)
        mock_set_pixmap.assert_called_once()


# --- In-memory pixmap cache ---


PHOTO_1 = Photo(id=1, url='https://static.inaturalist.org/photos/1/square.jpg')
PHOTO_2 = Photo(id=2, url='https://static.inaturalist.org/photos/2/square.jpg')


@pytest.mark.real_pixmap
@pytest.mark.parametrize(
    'first_request, second_request, expect_hit',
    [
        ({'photo': PHOTO_1, 'size': 'medium'}, {'photo': PHOTO_1, 'size': 'medium'}, True),
        ({'photo': PHOTO_1, 'size': 'medium'}, {'url': PHOTO_1.url_size('medium')}, True),
        ({'photo': PHOTO_1, 'size': 'medium'}, {'photo': PHOTO_2, 'size': 'medium'}, False),
        ({'photo': PHOTO_1, 'size': 'medium'}, {'photo': PHOTO_1, 'size': 'square'}, False),
    ],
    ids=['same_request', 'equivalent_url', 'different_photo', 'different_size'],
)
def test_set_pixmap_async__memory_cache(qtbot, mock_app, first_request, second_request, expect_hit):
    """A cached image is applied immediately without scheduling work, and different photos or
    sizes don't share cache entries
    """
    first_label, second_label = PixmapLabel(), PixmapLabel()
    qtbot.addWidget(first_label)
    qtbot.addWidget(second_label)
    mock_app._futures.clear()
    set_pixmap_async(first_label, **first_request)
    mock_app._futures[-1].on_result.emit(_qimage(20, 10))

    signals = set_pixmap_async(second_label, **second_request)

    assert (signals is None) is expect_hit
    assert len(mock_app._futures) == (1 if expect_hit else 2)
    assert (second_label._pixmap.size() == QSize(20, 10)) is expect_hit


@pytest.mark.real_pixmap
def test_set_pixmap_async__cache_hit_supersedes_pending_request(qtbot, mock_app):
    label, other_label = PixmapLabel(), PixmapLabel()
    qtbot.addWidget(label)
    qtbot.addWidget(other_label)
    mock_app._futures.clear()
    set_pixmap_async(other_label, url='https://example.com/cached.jpg')
    mock_app._futures[-1].on_result.emit(_qimage(20, 10))

    set_pixmap_async(label, url='https://example.com/slow.jpg')
    slow_request = mock_app._futures[-1]
    set_pixmap_async(label, url='https://example.com/cached.jpg')
    slow_request.on_result.emit(_qimage(30, 30))

    assert label._pixmap.size() == QSize(20, 10)


@pytest.mark.real_pixmap
def test_set_pixmap_async__invalid_image_not_cached(qtbot, mock_app):
    label = PixmapLabel()
    qtbot.addWidget(label)
    mock_app._futures.clear()
    set_pixmap_async(label, url='https://example.com/invalid.jpg')
    mock_app._futures[-1].on_result.emit(QImage())

    assert get_cached_pixmap(url='https://example.com/invalid.jpg') is None
    assert set_pixmap_async(label, url='https://example.com/invalid.jpg') is not None


# --- Fullscreen frame cache ---


def _write_image(path: Path, size: tuple[int, int] = (40, 30)) -> Path:
    Image.new('RGB', size).save(path)
    return path


def _run_all_decodes(mock_app, start: int = 0):
    """Run all scheduled frame decodes from the given index, like workers would"""
    calls = mock_app.threadpool.schedule.call_args_list
    for call, signals in list(zip(calls, mock_app._futures, strict=False))[start:]:
        kwargs = {k: call.kwargs[k] for k in ('path', 'target_size', 'cached')}
        signals.on_result.emit(call.args[0](**kwargs))


def test_image_window__preloads_neighbors(image_window, mock_app, tmp_path):
    """The next and previous images are preloaded at low priority, and then displayed from the
    cache without decoding them again
    """
    paths = [_write_image(tmp_path / f'{i}.jpg') for i in range(4)]
    image_window.display_image_fullscreen(paths[0], paths)

    calls = mock_app.threadpool.schedule.call_args_list
    assert [c.kwargs['path'] for c in calls] == [paths[0], paths[1], paths[3]]
    assert [c.kwargs['priority'] for c in calls] == [
        QThread.HighPriority,
        QThread.LowPriority,
        QThread.LowPriority,
    ]
    _run_all_decodes(mock_app)
    assert len(image_window._frames) == 3

    with patch('naturtag.widgets.images.load_local_image') as mock_load:
        image_window.select_next_image()
        _run_decode(mock_app)
    mock_load.assert_not_called()
    assert image_window.displayed_item == paths[1]
    assert image_window.image._pixmap.size() == QSize(40, 30)


@pytest.mark.parametrize('n_paths, expected_preloads', [(1, 0), (2, 1), (3, 2)])
def test_image_window__preloads_distinct_neighbors(
    image_window, mock_app, n_paths, expected_preloads
):
    paths = [Path(f'{i}.jpg') for i in range(n_paths)]
    image_window.display_image_fullscreen(paths[0], paths)
    assert len(mock_app._futures) == 1 + expected_preloads


def test_image_window__frame_cache_eviction(image_window, mock_app, tmp_path):
    """Only the most recently used frames are kept"""
    paths = [_write_image(tmp_path / f'{i}.jpg') for i in range(5)]
    image_window.image_paths = paths
    for path in paths:
        image_window.set_pixmap_path(path)
        _run_decode(mock_app)

    assert [key.path for key in image_window._frames] == paths[-3:]


def test_image_window__file_replaced(image_window, mock_app, tmp_path):
    """If an image file changes, it's decoded again, and the old frame is discarded"""
    path = _write_image(tmp_path / 'image.jpg', (40, 30))
    image_window.display_image_fullscreen(path, [path])
    _run_decode(mock_app)

    _write_image(path, (60, 20))
    os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 1_000_000))
    image_window.set_pixmap_path(path)
    _run_decode(mock_app)

    assert image_window.image._pixmap.size() == QSize(60, 20)
    assert len(image_window._frames) == 1


def test_image_window__screen_change(image_window, mock_app, tmp_path):
    """Frames decoded for a different screen size are discarded"""
    path = _write_image(tmp_path / 'image.jpg')
    image_window.display_image_fullscreen(path, [path])
    with patch.object(ImageWindow, 'target_size', return_value=((10, 10), 1.0)):
        _run_decode(mock_app)

    assert image_window.displayed_item == path
    assert len(image_window._frames) == 0


def test_image_window__evicted_frame_decoded_again(image_window, mock_app, tmp_path):
    """If a cached frame is evicted before a request for it completes, it's decoded again"""
    path = _write_image(tmp_path / 'image.jpg')
    image_window.display_image_fullscreen(path, [path])
    _run_decode(mock_app)
    image_window.set_pixmap_path(path)
    image_window._frames.clear()

    _run_decode(mock_app)
    assert image_window.displayed_item == path
    assert len(mock_app._futures) == 3
    _run_decode(mock_app)
    assert len(image_window._frames) == 1


def test_image_window__close_cancels_preloads(image_window, mock_app, tmp_path):
    paths = [_write_image(tmp_path / f'{i}.jpg') for i in range(3)]
    image_window.display_image_fullscreen(paths[0], paths)
    mock_app.threadpool.cancel.reset_mock()

    image_window.close()

    mock_app.threadpool.cancel.assert_called_once_with(image_window.group)
    assert len(image_window._frames) == 0

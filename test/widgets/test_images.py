from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import shiboken6
from PIL import Image
from PySide6.QtCore import QSize, Qt, QThread
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QLabel

from naturtag.widgets.images import (
    ImageWindow,
    InfoCard,
    InfoCardList,
    PixmapLabel,
    SwappableIcon,
    format_int,
    load_local_image,
    set_pixmap_async,
)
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


def _run_decode(mock_app, idx: int = -1):
    """Run a scheduled local image decode, like a worker would, and deliver its result"""
    call = mock_app.threadpool.schedule.call_args_list[idx]
    mock_app._futures[idx].on_result.emit(call.args[0](path=call.kwargs['path']))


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
    assert call.args[0] is load_local_image
    assert call.kwargs['priority'] == QThread.HighPriority
    assert call.kwargs['group'] == image_window.group


def test_image_window__raw_applies_result_on_completion(image_window, mock_app):
    raw_path = SAMPLE_DATA_DIR / 'raw_without_sidecar.ORF'
    image_window.display_image_fullscreen(raw_path, [raw_path])

    mock_app._futures[-1].on_result.emit(_qimage(30, 20))

    assert image_window.image._pixmap.size() == QSize(30, 20)
    assert image_window.displayed_item == raw_path


@pytest.mark.parametrize('failure', ['null', 'error'])
def test_image_window__decode_failure_shows_error_placeholder(image_window, mock_app, failure):
    """A failed or null decode shows an error placeholder with the requested path"""
    path = Path('broken.jpg')
    image_window.display_image_fullscreen(path, [path])
    loading_placeholder = image_window.image._pixmap

    if failure == 'null':
        mock_app._futures[-1].on_result.emit(QImage())
    else:
        mock_app._futures[-1].on_error.emit(OSError('unreadable'))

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
    mock_app._futures[-1].on_result.emit(_qimage(10, 10))

    image_window.select_next_image()
    future_2 = mock_app._futures[-1]
    image_window.select_next_image()
    future_3 = mock_app._futures[-1]
    assert image_window.selected_path == path_3
    assert image_window.displayed_item == path_1
    assert image_window.image.description == str(path_1)
    assert image_window.image._pixmap.size() == QSize(10, 10)

    future_2.on_result.emit(_qimage(20, 20))
    future_2.on_error.emit(OSError('stale'))
    assert image_window.displayed_item == path_1
    assert image_window.image._pixmap.size() == QSize(10, 10)

    future_3.on_result.emit(_qimage(30, 30))
    assert image_window.displayed_item == path_3
    assert image_window.image.description == str(path_3)
    assert image_window.image._pixmap.size() == QSize(30, 30)


def test_image_window__stale_result_after_close_and_reopen(image_window, mock_app):
    """Closing cancels queued requests, and a result from before closing is ignored, even after
    reopening at the same path
    """
    path = Path('1.jpg')
    image_window.display_image_fullscreen(path, [path])
    stale_future = mock_app._futures[-1]

    image_window.close()
    mock_app.threadpool.cancel.assert_called_with(image_window.group)
    image_window.display_image_fullscreen(path, [path])
    stale_future.on_result.emit(_qimage(30, 20))

    assert image_window.displayed_item is None

    mock_app._futures[-1].on_result.emit(_qimage(40, 20))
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

    mock_app._futures[-1].on_result.emit(_qimage(10, 10))
    image_window.select_next_image()
    # Path 2 selected, but path 1 still displayed
    image_window.remove_image()
    on_remove.assert_not_called()

    mock_app._futures[-1].on_result.emit(_qimage(10, 10))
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

"""Tests for ImageGallery, ImageGalleryModel, ImageGalleryView, ThumbnailDelegate, and
ThumbnailContextMenu
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import QEvent, QMimeData, QModelIndex, QPoint, Qt, QUrl
from PySide6.QtGui import QHelpEvent, QImage
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from naturtag.constants import Priority
from naturtag.controllers.image_gallery import (
    PENDING_TOOLTIP,
    PULSE_DURATION_MS,
    ErrorRole,
    FlagsRole,
    ImageGallery,
    ImageGalleryModel,
    MetadataRole,
    MetadataState,
    PathRole,
    PendingRole,
    PulseRole,
    RawPathRole,
    WriteErrorRole,
    load_thumbnail_meta,
)
from naturtag.utils import ImagePair

ALL_KEYS = frozenset({'taxon', 'observation', 'geo', 'tags', 'sidecar'})


@pytest.fixture
def gallery(qtbot, mock_app):
    gallery = ImageGallery()
    gallery.resize(900, 700)
    qtbot.addWidget(gallery)
    gallery.show()
    return gallery


@pytest.fixture
def image_files(tmp_path):
    """Create temporary image files for testing."""
    paths = []
    for name in ['photo1.jpg', 'photo2.jpg', 'photo3.jpg']:
        p = tmp_path / name
        p.write_bytes(b'\xff\xd8\xff\xe0')
        paths.append(p)
    return paths


def _metadata(taxon_id: int | None = 42, observation_id: int | None = 99) -> MagicMock:
    meta = MagicMock()
    meta.has_taxon = taxon_id is not None
    meta.has_observation = observation_id is not None
    meta.taxon_id = taxon_id
    meta.observation_id = observation_id
    meta.taxon_url = f'https://www.inaturalist.org/taxa/{taxon_id}'
    meta.observation_url = f'https://www.inaturalist.org/observations/{observation_id}'
    meta.keyword_meta.flickr_tags = 'tag1 tag2'
    return meta


def _state(summary: str = 'summary', flags=ALL_KEYS, **kwargs) -> MetadataState:
    return MetadataState(metadata=_metadata(**kwargs), flags=frozenset(flags), summary=summary)


def _thumbnail() -> QImage:
    image = QImage(250, 250, QImage.Format_RGB32)
    image.fill(Qt.darkGreen)
    return image


def _scan(gallery, mock_app, paths: list[Path]):
    """Request images to load, and return the signals for the scan that finds them"""
    mock_app._futures.clear()
    gallery.load_images(paths)
    (scan,) = mock_app._futures
    mock_app._futures.clear()
    return scan


def _finish_scan(mock_app, scan) -> list:
    """Finish scanning for images, and return the signals for each scheduled load"""
    mock_app._futures.clear()
    scan.on_result.emit(scan.run())
    return list(mock_app._futures)


def _load(gallery, mock_app, paths: list[Path]) -> list:
    """Load images, and return the signals for each scheduled load"""
    return _finish_scan(mock_app, _scan(gallery, mock_app, paths))


def _finish_load(signals, state=None, image=None, error=None):
    signals.on_result.emit((image or _thumbnail(), state or _state(), error))


def _load_all(gallery, mock_app, paths: list[Path]):
    for signals in _load(gallery, mock_app, paths):
        _finish_load(signals)


def _index(gallery, path: Path) -> QModelIndex:
    return gallery.model.index(gallery.model.row_of(path))


def _pending(gallery, path: Path) -> frozenset:
    return _index(gallery, path).data(PendingRole)


# --- Loading and removing images ---


def test_init(gallery):
    assert gallery.paths == []
    assert gallery.view.help.isVisible()


def test_load_images(gallery, mock_app, image_files):
    on_load_images = MagicMock()
    gallery.on_load_images.connect(on_load_images)
    on_rows_inserted = MagicMock()
    gallery.model.rowsInserted.connect(on_rows_inserted)

    futures = _load(gallery, mock_app, list(reversed(image_files)))

    assert gallery.paths == image_files
    assert len(futures) == 3
    assert all(task.priority == Priority.LOW for task in futures)
    on_rows_inserted.assert_called_once()
    on_load_images.assert_called_once_with(image_files)
    assert not gallery.view.help.isVisible()
    assert gallery.is_loading


def test_load_images__scans_in_worker(gallery, mock_app, tmp_path, image_files):
    """Folders are scanned (including subfolders) in a high-priority task, and images are only
    added when it finishes
    """
    nested = tmp_path / 'nested'
    nested.mkdir()
    raw = nested / 'photo4.ORF'
    raw.write_bytes(b'')
    (tmp_path / 'notes.txt').write_text('')

    scan = _scan(gallery, mock_app, [tmp_path])
    assert scan.priority == Priority.HIGH
    assert gallery.paths == []

    _finish_scan(mock_app, scan)
    assert gallery.paths == [raw, *image_files]


def test_load_images__clear_during_scan(gallery, mock_app, image_files):
    """A scan that finishes after the gallery is cleared doesn't add its images, but later scans
    (and consecutive ones) do
    """
    stale = _scan(gallery, mock_app, image_files[:1])
    gallery.clear()
    first = _scan(gallery, mock_app, image_files[1:2])
    second = _scan(gallery, mock_app, image_files[2:])

    assert _finish_scan(mock_app, stale) == []
    _finish_scan(mock_app, second)
    _finish_scan(mock_app, first)
    assert gallery.paths == [image_files[2], image_files[1]]


def test_load_images__deduplicates(gallery, mock_app, image_files):
    _load(gallery, mock_app, image_files[:2])
    futures = _load(gallery, mock_app, image_files)
    assert gallery.paths == image_files
    assert len(futures) == 1


def test_model__add_paths_deduplicates(image_files: list[Path]) -> None:
    model = ImageGalleryModel()
    first, second, third = image_files
    model.add_paths([first])
    operations = model.add_paths([third, first, third, second])

    assert model.paths == [first, third, second]
    assert list(operations) == [third, second]
    state = _state()
    model.apply_load(operations[second], None, state, None)
    assert model.metadata(second) is state.metadata
    assert model.add_paths(image_files) == {}


@pytest.mark.parametrize('paths', [[], [Path('/nonexistent/image.jpg')]], ids=['empty', 'missing'])
def test_load_images__nothing_to_load(gallery, mock_app, paths):
    on_load_images = MagicMock()
    gallery.on_load_images.connect(on_load_images)
    assert _load(gallery, mock_app, paths) == []
    on_load_images.assert_not_called()


def test_load_images__results(gallery, mock_app, image_files):
    """Load results provide the thumbnail, metadata, icon flags, and tooltip"""
    (signals,) = _load(gallery, mock_app, image_files[:1])
    state = _state(summary='Image summary', flags={'taxon', 'geo'})

    _finish_load(signals, state=state)

    index = _index(gallery, image_files[0])
    assert not index.data(Qt.DecorationRole).isNull()
    assert index.data(MetadataRole) is state.metadata
    assert index.data(FlagsRole) == {'taxon', 'geo'}
    assert index.data(Qt.ToolTipRole) == 'Image summary'
    assert index.data(ErrorRole) is None
    assert index.data(PathRole) == image_files[0]
    assert index.data(Qt.DisplayRole) == 'photo1.jpg'
    assert not gallery.is_loading


@pytest.mark.parametrize('failure', ['thumbnail', 'worker'])
def test_load_images__error(gallery, mock_app, image_files, failure):
    """A failed load shows an error, and the row is no longer considered loading"""
    on_message = MagicMock()
    gallery.on_message.connect(on_message)
    (signals,) = _load(gallery, mock_app, image_files[:1])

    if failure == 'thumbnail':
        signals.on_result.emit((None, _state(), 'cannot identify image file'))
    else:
        signals.on_error.emit(OSError('cannot identify image file'))

    index = _index(gallery, image_files[0])
    assert 'cannot identify image file' in index.data(ErrorRole)
    assert index.data(Qt.DecorationRole) is None
    assert not gallery.is_loading
    on_message.assert_called_once()


def test_load_thumbnail_meta__error(tmp_path, qapp):
    path = tmp_path / 'broken.jpg'
    path.write_bytes(b'not an image')
    image, state, error = load_thumbnail_meta(path)
    assert image is None
    assert error
    assert isinstance(state, MetadataState)


def test_label__word_wrap(gallery, mock_app, tmp_path):
    path = tmp_path / 'long_file-name.jpg'
    path.write_bytes(b'\xff\xd8\xff\xe0')
    _load(gallery, mock_app, [path])
    assert _index(gallery, path).data(Qt.DisplayRole) == 'long_\u200bfile-\u200bname.jpg'


def test_remove_image(gallery, mock_app, image_files):
    _load_all(gallery, mock_app, image_files)
    gallery.remove_image(image_files[1])
    assert gallery.paths == [image_files[0], image_files[2]]
    assert gallery.get_metadata(image_files[1]) is None


def test_clear(gallery, mock_app, image_files):
    _load_all(gallery, mock_app, image_files)
    gallery.clear()
    assert gallery.paths == []
    assert gallery.view.help.isVisible()
    mock_app.threadpool.cancel.assert_called_with(gallery.group)


def test_select_image(gallery, mock_app, image_files):
    _load_all(gallery, mock_app, image_files)
    with patch.object(gallery.image_window, 'display_image_fullscreen') as mock_display:
        gallery.select_image(image_files[1])
    mock_display.assert_called_once_with(image_files[1], image_files)


def test_image_window_remove(gallery, mock_app, image_files):
    _load_all(gallery, mock_app, image_files)
    gallery.image_window.on_remove.emit(image_files[0])
    assert gallery.paths == image_files[1:]


# --- Drag and drop ---


def _url_mime_data(paths: list[Path]) -> QMimeData:
    mime_data = QMimeData()
    mime_data.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    return mime_data


def _text_mime_data(paths: list[Path]) -> QMimeData:
    mime_data = QMimeData()
    mime_data.setText('\n'.join(str(p) for p in paths))
    return mime_data


@pytest.mark.parametrize('handler', ['dragEnterEvent', 'dragMoveEvent'])
@pytest.mark.parametrize(
    'make_mime_data, expected_accepted',
    [(_url_mime_data, True), (_text_mime_data, False)],
    ids=['urls', 'text_only'],
)
def test_drag_event(gallery, image_files, handler, make_mime_data, expected_accepted):
    event = MagicMock()
    event.mimeData.return_value = make_mime_data(image_files)
    getattr(gallery, handler)(event)
    assert event.acceptProposedAction.called is expected_accepted
    assert event.ignore.called is not expected_accepted


def test_drop_event(gallery, image_files):
    event = MagicMock()
    event.mimeData.return_value = _url_mime_data(image_files)
    with patch.object(gallery, 'load_images') as mock_load:
        gallery.dropEvent(event)
    event.acceptProposedAction.assert_called_once()
    mock_load.assert_called_once_with(image_files)


def test_drop_event__text_only(gallery, image_files):
    event = MagicMock()
    event.mimeData.return_value = _text_mime_data(image_files)
    with patch.object(gallery, 'load_images') as mock_load:
        gallery.dropEvent(event)
    event.ignore.assert_called_once()
    mock_load.assert_not_called()


def test_view_does_not_accept_drops(gallery):
    """Drops go to the gallery widget, rather than the view"""
    assert not gallery.view.viewport().acceptDrops()
    assert gallery.acceptDrops()


# --- Pending state and metadata operations ---


def _begin(gallery, path: Path, kind: str = 'tag'):
    return gallery.begin_operation(path, kind)


def test_pending__all_rows(gallery, mock_app, image_files):
    _load_all(gallery, mock_app, image_files[:2])
    gallery.model.set_pending(frozenset({'taxon', 'tags'}))

    assert _pending(gallery, image_files[0]) == {'taxon', 'tags'}
    assert _pending(gallery, image_files[1]) == {'taxon', 'tags'}

    # New rows are also pending
    _load(gallery, mock_app, image_files[2:])
    assert _pending(gallery, image_files[2]) == {'taxon', 'tags'}

    gallery.model.set_pending(frozenset())
    assert _pending(gallery, image_files[0]) == frozenset()


def test_pending__tag_clears_only_that_row(gallery, mock_app, image_files):
    """A successful tag clears pending indicators for its own row. Selecting a source again (even
    with identical keys) makes the row pending again.
    """
    _load_all(gallery, mock_app, image_files[:2])
    gallery.model.set_pending(frozenset({'taxon'}))
    operation = _begin(gallery, image_files[0])
    state = _state(summary='Tagged')

    gallery.update_metadata(operation, state)

    assert _pending(gallery, image_files[0]) == frozenset()
    assert _pending(gallery, image_files[1]) == {'taxon'}
    assert gallery.get_metadata(image_files[0]) is state.metadata
    assert _index(gallery, image_files[0]).data(PulseRole) is not None

    gallery.model.set_pending(frozenset({'taxon'}))
    assert _pending(gallery, image_files[0]) == {'taxon'}


def test_pending__tag_finishes_after_new_selection(gallery, mock_app, image_files):
    """If tag A finishes after selecting source B, A's metadata is shown, and B stays pending"""
    _load_all(gallery, mock_app, image_files[:1])
    gallery.model.set_pending(frozenset({'taxon'}))
    operation_a = _begin(gallery, image_files[0])
    gallery.model.set_pending(frozenset({'observation'}))
    state_a = _state(summary='A')

    gallery.update_metadata(operation_a, state_a)

    assert gallery.get_metadata(image_files[0]) is state_a.metadata
    assert _pending(gallery, image_files[0]) == {'observation'}


@pytest.mark.parametrize(
    'kind, result', [('refresh', _state()), ('tag', None)], ids=['refresh', 'failed']
)
def test_pending__refresh_or_failure_keeps_pending(gallery, mock_app, image_files, kind, result):
    _load_all(gallery, mock_app, image_files[:1])
    gallery.model.set_pending(frozenset({'taxon'}))
    gallery.update_metadata(_begin(gallery, image_files[0], kind), result)
    assert _pending(gallery, image_files[0]) == {'taxon'}


def test_update_metadata__empty_result_keeps_metadata(gallery, mock_app, image_files):
    (signals,) = _load(gallery, mock_app, image_files[:1])
    loaded = _state(summary='Loaded')
    _finish_load(signals, state=loaded)

    gallery.update_metadata(_begin(gallery, image_files[0], 'refresh'), None)

    assert gallery.get_metadata(image_files[0]) is loaded.metadata
    assert _index(gallery, image_files[0]).data(PulseRole) is None


def test_pulse__ended_after_animation(qtbot, gallery, mock_app, image_files):
    """Reading a row's pulse doesn't change it; pulses are ended when the animation finishes"""
    _load_all(gallery, mock_app, image_files[:2])
    gallery.model.pulse(image_files[0])
    index = _index(gallery, image_files[0])
    assert index.data(PulseRole) is not None
    assert gallery.model.pulsing_rows() == [0]

    qtbot.waitUntil(lambda: gallery.model.pulsing_rows() == [], timeout=3000)
    assert index.data(PulseRole) is None


def test_pulses_expire_independently(
    qtbot: QtBot, gallery: ImageGallery, image_files: list[Path]
) -> None:
    first, second, third = image_files
    gallery.model.add_paths(image_files)
    with patch('naturtag.controllers.image_gallery.monotonic', return_value=1.0) as now:
        gallery.model.pulse(first)
        now.return_value += PULSE_DURATION_MS / 1000 + 0.1
        gallery.model.pulse(second)
        qtbot.waitUntil(lambda: gallery.model.pulsing_rows() == [1])
        assert _index(gallery, first).data(PulseRole) is None
        assert _index(gallery, second).data(PulseRole) is not None

        gallery.remove_image(first)
        assert gallery.model.pulsing_rows() == [0]
        gallery.remove_image(second)
        gallery.model.pulse(third)
        gallery.clear()
        assert gallery.model.pulsing_rows() == []


def test_pulse_repaints_only_visible_rows(gallery: ImageGallery) -> None:
    paths = [Path(f'image-{i}.jpg') for i in range(30)]
    gallery.model.add_paths(paths)
    view = gallery.view
    view.doItemsLayout()
    viewport = view.viewport()
    first = view.visualRect(gallery.model.index(0))
    last = view.visualRect(gallery.model.index(len(paths) - 1))
    assert viewport.rect().intersects(first)
    assert not viewport.rect().intersects(last)
    gallery.model.pulse(paths[0])
    gallery.model.pulse(paths[-1])
    with patch.object(viewport, 'update') as update:
        view._repaint_pulsing()
    update.assert_called_once_with(first)


def test_update_metadata__latest_operation_wins(gallery, mock_app, image_files):
    """An older write that finishes after a newer one doesn't replace its metadata"""
    _load_all(gallery, mock_app, image_files[:1])
    first, second = _begin(gallery, image_files[0]), _begin(gallery, image_files[0])
    second_state = _state(summary='Second')

    gallery.update_metadata(second, second_state)
    gallery.update_metadata(first, _state(summary='First'))

    assert gallery.get_metadata(image_files[0]) is second_state.metadata


def test_late_initial_load_after_tagging(gallery, mock_app, image_files):
    """An initial load that finishes after a write supplies the thumbnail, but keeps the newer
    metadata
    """
    (signals,) = _load(gallery, mock_app, image_files[:1])
    tagged = _state(summary='Tagged')
    gallery.update_metadata(_begin(gallery, image_files[0]), tagged)

    _finish_load(signals, state=_state(summary='Stale'))

    index = _index(gallery, image_files[0])
    assert gallery.get_metadata(image_files[0]) is tagged.metadata
    assert index.data(Qt.ToolTipRole) == 'Tagged'
    assert not index.data(Qt.DecorationRole).isNull()


@pytest.mark.parametrize('remove', ['remove', 'clear'])
def test_stale_callbacks_after_readding(gallery, mock_app, image_files, remove):
    """Results for an image that was removed and added again don't affect the new row"""
    path = image_files[0]
    (old_load,) = _load(gallery, mock_app, [path])
    old_write = _begin(gallery, path)
    if remove == 'remove':
        gallery.remove_image(path)
    else:
        gallery.clear()
    _load(gallery, mock_app, [path])

    _finish_load(old_load, state=_state(summary='Old load'))
    gallery.update_metadata(old_write, _state(summary='Old write'))

    index = _index(gallery, path)
    assert gallery.get_metadata(path) is None
    assert index.data(Qt.DecorationRole) is None
    assert gallery.is_loading


@pytest.mark.parametrize('failure', ['thumbnail', 'worker'])
def test_stale_load_error_after_clear(
    gallery: ImageGallery, mock_app: MagicMock, image_files: list[Path], failure: str
) -> None:
    """An old error shouldn't replace the status message after clearing the gallery."""
    (load,) = _load(gallery, mock_app, image_files[:1])
    gallery.clear()
    on_message = MagicMock()
    gallery.on_message.connect(on_message)

    if failure == 'thumbnail':
        load.on_result.emit((None, _state(), 'bad thumbnail'))
    else:
        load.on_error.emit(OSError('unreadable'))

    on_message.assert_not_called()


# --- Model consistency ---


def test_model__pending_operations_follow_shifted_rows(image_files: list[Path]) -> None:
    """Removing an earlier row doesn't redirect pending loads or writes to another image."""
    model = ImageGalleryModel()
    first, second, third = image_files
    loads = model.add_paths(image_files)
    write = model.begin_operation(third, 'tag')
    assert write is not None

    model.remove(first)
    assert not model.contains(first)
    model.add_paths([first])
    assert [model.row_of(path) for path in image_files] == [2, 0, 1]

    assert model.apply_load(loads[second], None, _state('Loaded'), None)
    assert model.update_metadata(write, _state('Tagged'))
    assert not model.apply_load(loads[first], None, _state('Stale'), None)
    assert model.index(0).data(Qt.ToolTipRole) == 'Loaded'
    assert model.index(1).data(Qt.ToolTipRole) == 'Tagged'
    assert model.index(2).data(Qt.ToolTipRole) is None


def test_model__consistency(qtmodeltester, qtbot, mock_app, image_files):
    model = ImageGalleryModel()
    qtmodeltester.check(model)
    model.add_paths(image_files)
    model.remove(image_files[1])
    model.set_pending(frozenset({'taxon'}))
    model.clear()
    model.add_paths(image_files[:1])
    qtmodeltester.check(model)


# --- Context menu ---


@pytest.mark.parametrize(
    'metadata_kwargs, expected_enabled',
    [
        ({'taxon_id': 42, 'observation_id': 99}, [True, True, True, True, True, True, True]),
        ({'taxon_id': 42, 'observation_id': None}, [True, True, False, False, True, True, True]),
        (
            {'taxon_id': None, 'observation_id': None},
            [False, False, False, False, False, True, True],
        ),
        (None, [False, False, False, False, False, True, True]),
    ],
    ids=['taxon_and_observation', 'taxon_only', 'no_ids', 'no_metadata'],
)
def test_context_menu__actions_enabled(gallery, metadata_kwargs, expected_enabled):
    metadata = _metadata(**metadata_kwargs) if metadata_kwargs is not None else None
    menu = gallery.view.context_menu
    menu.refresh_actions(Path('/tmp/image.jpg'), metadata)
    assert [a.isEnabled() for a in menu.actions()] == expected_enabled


def _menu_action(gallery, path: Path, text: str):
    menu = gallery.view.context_menu
    menu.refresh_actions(path, gallery.get_metadata(path))
    return next(a for a in menu.actions() if a.text() == text)


@pytest.mark.parametrize(
    'text, signal_name, expected_id',
    [('View Taxon', 'on_view_taxon_id', 42), ('View Observation', 'on_view_observation_id', 99)],
)
def test_context_menu__view_in_app(gallery, mock_app, image_files, text, signal_name, expected_id):
    _load_all(gallery, mock_app, image_files[:1])
    handler = MagicMock()
    getattr(gallery, signal_name).connect(handler)
    _menu_action(gallery, image_files[0], text).trigger()
    handler.assert_called_once_with(expected_id)


@pytest.mark.parametrize(
    'text, expected_url',
    [
        ('View Taxon on iNat', 'https://www.inaturalist.org/taxa/42'),
        ('View Observation on iNat', 'https://www.inaturalist.org/observations/99'),
    ],
)
def test_context_menu__view_in_browser(gallery, mock_app, image_files, text, expected_url):
    _load_all(gallery, mock_app, image_files[:1])
    with patch('naturtag.controllers.image_gallery.webbrowser.open') as mock_open:
        _menu_action(gallery, image_files[0], text).trigger()
    mock_open.assert_called_once_with(expected_url)


def test_context_menu__copy_flickr_tags(gallery, mock_app, image_files):
    _load_all(gallery, mock_app, image_files[:1])
    on_message = MagicMock()
    gallery.on_message.connect(on_message)

    _menu_action(gallery, image_files[0], 'Copy Flickr tags').trigger()

    assert QApplication.clipboard().text() == 'tag1 tag2'
    on_message.assert_called_once_with('Tags for observation 99 copied to clipboard')
    assert _index(gallery, image_files[0]).data(PulseRole) is not None


def test_context_menu__open_folder(gallery, mock_app, image_files):
    _load_all(gallery, mock_app, image_files[:1])
    with patch('naturtag.controllers.image_gallery.QDesktopServices.openUrl') as mock_open:
        _menu_action(gallery, image_files[0], 'Open containing folder').trigger()
    assert mock_open.call_args.args[0] == QUrl.fromLocalFile(str(image_files[0].parent))


def test_context_menu__remove_error_row(gallery, mock_app, image_files):
    (signals,) = _load(gallery, mock_app, image_files[:1])
    signals.on_error.emit(OSError('broken'))
    _menu_action(gallery, image_files[0], 'Remove image').trigger()
    assert gallery.paths == []


# --- Mouse and keyboard ---


def _click(qtbot, gallery, path: Path, button):
    qtbot.wait(10)  # Let the view lay out items
    rect = gallery.view.visualRect(_index(gallery, path))
    qtbot.mouseClick(gallery.view.viewport(), button, pos=rect.center())


def test_mouse__left_click_opens_fullscreen(qtbot, gallery, mock_app, image_files):
    _load_all(gallery, mock_app, image_files)
    with patch.object(gallery.image_window, 'display_image_fullscreen') as mock_display:
        _click(qtbot, gallery, image_files[1], Qt.LeftButton)
    mock_display.assert_called_once_with(image_files[1], image_files)


def test_mouse__middle_click_removes(qtbot, gallery, mock_app, image_files):
    _load_all(gallery, mock_app, image_files)
    _click(qtbot, gallery, image_files[1], Qt.MiddleButton)
    assert gallery.paths == [image_files[0], image_files[2]]


def test_mouse__error_row_not_opened(qtbot, gallery, mock_app, image_files):
    (signals,) = _load(gallery, mock_app, image_files[:1])
    signals.on_error.emit(OSError('broken'))
    with patch.object(gallery.image_window, 'display_image_fullscreen') as mock_display:
        _click(qtbot, gallery, image_files[0], Qt.LeftButton)
    mock_display.assert_not_called()


@pytest.mark.parametrize('key', [Qt.Key_Return, Qt.Key_Enter])
def test_keyboard__enter_opens_fullscreen(qtbot, gallery, mock_app, image_files, key):
    _load_all(gallery, mock_app, image_files)
    gallery.view.setCurrentIndex(_index(gallery, image_files[2]))
    with patch.object(gallery.image_window, 'display_image_fullscreen') as mock_display:
        qtbot.keyClick(gallery.view, key)
    mock_display.assert_called_once_with(image_files[2], image_files)


def test_keyboard__delete_removes(qtbot, gallery, mock_app, image_files):
    _load_all(gallery, mock_app, image_files)
    gallery.view.setCurrentIndex(_index(gallery, image_files[0]))
    qtbot.keyClick(gallery.view, Qt.Key_Delete)
    assert gallery.paths == image_files[1:]


# --- Painting and tooltips ---


def _tooltip(gallery, index, pos: QPoint) -> str | None:
    view = gallery.view
    option = MagicMock()
    option.rect = view.visualRect(index)
    event = QHelpEvent(QEvent.ToolTip, pos, view.viewport().mapToGlobal(pos))
    with patch('naturtag.controllers.image_gallery.QToolTip.showText') as mock_show:
        view.delegate.helpEvent(event, view, option, index)
    return mock_show.call_args.args[1] if mock_show.called else None


def test_paint_and_tooltips__no_file_io(qtbot, gallery, mock_app, image_files):
    """Painting and tooltips use cached values, without any filesystem checks"""
    futures = _load(gallery, mock_app, image_files)
    _finish_load(futures[0], state=_state(summary='Summary'))
    futures[1].on_result.emit((None, _state(), 'broken image'))
    gallery.model.set_pending(frozenset({'taxon'}))
    gallery.model.pulse(image_files[0])
    qtbot.wait(10)
    delegate = gallery.view.delegate
    index_0, index_1 = _index(gallery, image_files[0]), _index(gallery, image_files[1])
    rect_0, rect_1 = gallery.view.visualRect(index_0), gallery.view.visualRect(index_1)

    with (
        patch.object(Path, 'is_file', side_effect=AssertionError('is_file')),
        patch.object(Path, 'exists', side_effect=AssertionError('exists')),
        patch.object(Path, 'stat', side_effect=AssertionError('stat')),
    ):
        for _ in range(3):
            assert not gallery.view.grab().isNull()
        summary_tooltip = _tooltip(gallery, index_0, rect_0.topLeft() + QPoint(20, 20))
        pending_tooltip = _tooltip(gallery, index_0, delegate.pending_icon_rect(rect_0).center())
        error_tooltip = _tooltip(gallery, index_1, delegate.error_icon_rect(rect_1).center())

    assert summary_tooltip == 'Summary'
    assert pending_tooltip == PENDING_TOOLTIP
    assert error_tooltip == 'Error loading image: broken image'


# --- RAW+JPG pairs ---


@pytest.fixture
def raw_pair(tmp_path) -> tuple[Path, Path]:
    """A JPG and RAW file sharing a basename"""
    jpg, raw = tmp_path / 'pair.jpg', tmp_path / 'pair.ORF'
    jpg.write_bytes(b'\xff\xd8\xff\xe0')
    raw.write_bytes(b'raw')
    return jpg, raw


def test_raw_pair__shown_as_one_row(gallery, mock_app, raw_pair, image_files):
    """A RAW+JPG pair is loaded as a single row for the JPG, which is also found by its RAW path"""
    jpg, raw = raw_pair
    futures = _load(gallery, mock_app, [raw, jpg, image_files[0]])

    assert len(futures) == 2
    assert gallery.paths == [jpg, image_files[0]]
    assert gallery.get_raw_path(jpg) == raw
    assert gallery.get_raw_path(image_files[0]) is None
    assert gallery.model.row_of(raw) == gallery.model.row_of(jpg)
    assert _index(gallery, jpg).data(RawPathRole) == raw


@pytest.mark.parametrize('first_loaded', ['jpg', 'raw'])
def test_raw_pair__paired_with_earlier_image(gallery, mock_app, raw_pair, first_loaded):
    """Loading the other half of a pair later pairs it with the image that's already loaded. If the
    JPG was loaded first, its row is kept as-is, without reloading it.
    """
    jpg, raw = raw_pair
    first, second = (jpg, raw) if first_loaded == 'jpg' else (raw, jpg)
    _load_all(gallery, mock_app, [first])
    first_key = gallery.model.item(first).key

    futures = _load(gallery, mock_app, [second])

    assert gallery.paths == [jpg]
    assert gallery.get_raw_path(jpg) == raw
    if first_loaded == 'jpg':
        assert futures == []
        assert gallery.model.item(jpg).key == first_key
        assert gallery.get_metadata(jpg) is not None
    else:
        assert len(futures) == 1
        assert futures[0].kwargs['path'] == jpg


def test_raw_pair__already_loaded(gallery, mock_app, raw_pair):
    jpg, raw = raw_pair
    _load_all(gallery, mock_app, [jpg, raw])
    assert _load(gallery, mock_app, [raw]) == []
    assert _load(gallery, mock_app, [jpg, raw]) == []
    assert gallery.paths == [jpg]


@pytest.mark.parametrize('remove_raw', [False, True], ids=['by_jpg', 'by_raw'])
def test_raw_pair__remove(gallery, mock_app, raw_pair, remove_raw):
    """Removing a paired row by either path removes both files"""
    jpg, raw = raw_pair
    _load_all(gallery, mock_app, [jpg, raw])

    gallery.remove_image(raw if remove_raw else jpg)

    assert gallery.paths == []
    assert not gallery.model.contains(jpg)
    assert not gallery.model.contains(raw)


def test_raw_pair__sorted(gallery, mock_app, tmp_path):
    """Pairs and standalone images are shown in path order"""
    paths = [tmp_path / name for name in ['b.jpg', 'a.ORF', 'c.ORF', 'a.jpg']]
    for path in paths:
        path.write_bytes(b'\xff\xd8\xff\xe0')
    _load_all(gallery, mock_app, paths)
    assert gallery.paths == [tmp_path / 'a.jpg', tmp_path / 'b.jpg', tmp_path / 'c.ORF']


def test_raw_pair__not_paired_by_unrelated_image(gallery, mock_app, tmp_path, image_files):
    """Loaded images that weren't paired stay unpaired when an image with another basename is
    loaded
    """
    jpg, png, raw = (tmp_path / name for name in ['a.jpg', 'a.png', 'a.ORF'])
    for path in (jpg, png, raw):
        path.write_bytes(b'\xff\xd8\xff\xe0')
    _load_all(gallery, mock_app, [jpg, png, raw])  # Ambiguous, so none are paired
    gallery.remove_image(png)

    _load_all(gallery, mock_app, [image_files[0]])

    assert set(gallery.paths) == {jpg, raw, image_files[0]}
    assert gallery.get_raw_path(jpg) is None


def test_raw_pair__attached_raw_is_pending(gallery, mock_app, raw_pair):
    """Pairing a RAW file with an image that was already tagged shows the row as pending again"""
    jpg, raw = raw_pair
    _load_all(gallery, mock_app, [jpg])
    gallery.model.set_pending(frozenset({'taxon'}))
    gallery.update_metadata(_begin(gallery, jpg), _state(summary='Tagged'))
    assert _pending(gallery, jpg) == frozenset()

    _load_all(gallery, mock_app, [raw])

    assert gallery.get_raw_path(jpg) == raw
    assert _pending(gallery, jpg) == {'taxon'}


def test_model__add_pairs_replaces_standalone_raw(raw_pair, image_files):
    model = ImageGalleryModel()
    jpg, raw = raw_pair
    model.add_paths([image_files[0], raw])

    operations = model.add_pairs([ImagePair(jpg, raw)])

    assert model.paths == [image_files[0], jpg]
    assert list(operations) == [jpg]
    assert model.row_of(raw) == 1


@pytest.mark.parametrize('paired', [False, True])
def test_context_menu__remove_tooltip(gallery, paired):
    menu = gallery.view.context_menu
    raw = Path('/tmp/image.ORF') if paired else None
    menu.refresh_actions(Path('/tmp/image.jpg'), _metadata(), raw)
    action = next(a for a in menu.actions() if a.text() == 'Remove image')
    expected = (
        'Remove this image and paired RAW file (image.ORF) from the selection'
        if paired
        else 'Remove this image from the selection'
    )
    assert action.statusTip() == expected


@pytest.mark.parametrize(
    'name, expected',
    [
        ('pair.jpg', 'Paired with pair.ORF'),
        ('single.ORF', 'RAW image'),
        ('photo1.jpg', 'summary'),
    ],
    ids=['paired', 'standalone_raw', 'not_raw'],
)
def test_raw_icon__tooltip(
    qtbot, gallery, mock_app, tmp_path, raw_pair, image_files, name, expected
):
    """The RAW icon describes a row's paired or standalone RAW file; other rows show the metadata
    summary instead
    """
    standalone_raw = tmp_path / 'single.ORF'
    standalone_raw.write_bytes(b'raw')
    _load_all(gallery, mock_app, [*raw_pair, standalone_raw, image_files[0]])
    index = _index(gallery, tmp_path / name)
    icon_pos = gallery.view.delegate.raw_icon_rect(gallery.view.visualRect(index)).center()

    assert not gallery.view.grab().isNull()
    assert _tooltip(gallery, index, icon_pos) == expected


# --- Write errors ---


@pytest.mark.parametrize(
    'kind, retry_hint',
    [
        ('tag', 'Click Run (Ctrl+R) to retry'),
        ('refresh', 'Click Refresh tags (Ctrl+Shift+R) to retry'),
    ],
)
def test_write_error__shown_until_next_success(gallery, mock_app, raw_pair, kind, retry_hint):
    """A write that couldn't write every file shows an error on the row, keeps the row pending,
    and doesn't show the 'updated' highlight. A later write with no failures clears the error.
    """
    jpg, raw = raw_pair
    _load_all(gallery, mock_app, [jpg, raw])
    gallery.model.set_pending(frozenset({'taxon'}))
    partial_state = _state(summary='Partly written')

    gallery.update_metadata(_begin(gallery, jpg, kind), partial_state, {raw: 'Permission denied'})

    index = _index(gallery, jpg)
    assert index.data(WriteErrorRole) == (
        f"Couldn't write pair.ORF: Permission denied\n{retry_hint}"
    )
    assert gallery.get_metadata(jpg) is partial_state.metadata
    assert _pending(gallery, jpg) == {'taxon'}
    assert index.data(PulseRole) is None

    gallery.update_metadata(_begin(gallery, jpg), _state(summary='Tagged'))

    assert index.data(WriteErrorRole) is None
    assert _pending(gallery, jpg) == frozenset()


def test_write_error__image_not_written(gallery, mock_app, image_files):
    """If a row's own image couldn't be written, the error is shown and its metadata is kept"""
    path = image_files[0]
    _load_all(gallery, mock_app, [path])
    loaded = gallery.get_metadata(path)

    gallery.update_metadata(_begin(gallery, path), None, {path: 'Permission denied'})

    assert gallery.get_metadata(path) is loaded
    assert (
        _index(gallery, path)
        .data(WriteErrorRole)
        .startswith("Couldn't write photo1.jpg: Permission denied")
    )


def test_write_error__tooltip(qtbot, gallery, mock_app, image_files):
    """The write error icon replaces the pending icon, and its tooltip shows the error"""
    path = image_files[0]
    _load_all(gallery, mock_app, [path])
    gallery.model.set_pending(frozenset({'taxon'}))
    gallery.update_metadata(_begin(gallery, path), None, {path: 'Permission denied'})
    index = _index(gallery, path)
    icon_pos = gallery.view.delegate.pending_icon_rect(gallery.view.visualRect(index)).center()

    assert not gallery.view.grab().isNull()
    assert _tooltip(gallery, index, icon_pos) == index.data(WriteErrorRole)

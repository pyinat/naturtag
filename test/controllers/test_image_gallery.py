"""Tests for ImageGallery, ThumbnailCard, ThumbnailContextMenu, and ThumbnailMetaIcons."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import QMimeData, QObject, Qt, QUrl, Signal

from naturtag.controllers.image_gallery import (
    ImageGallery,
    MetaThumbnail,
    ThumbnailCard,
)


@pytest.fixture
def gallery(qtbot, mock_app):
    gallery = ImageGallery()
    qtbot.addWidget(gallery)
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


@pytest.fixture
def thumbnail_card(qtbot):
    card = ThumbnailCard(Path('/tmp/test_image.jpg'))
    qtbot.addWidget(card)
    return card


@pytest.fixture
def mock_metadata():
    meta = MagicMock()
    meta.has_taxon = True
    meta.has_observation = True
    meta.has_coordinates = True
    meta.has_any_tags = True
    meta.has_sidecar = False
    meta.taxon_id = 42
    meta.observation_id = 99
    meta.taxon_url = 'https://inaturalist.org/taxa/42'
    meta.observation_url = 'https://inaturalist.org/observations/99'
    meta.summary = 'Test summary'
    meta.keyword_meta.flickr_tags = 'tag1 tag2'
    return meta


# --- ImageGallery ---


def test_init(gallery):
    assert gallery.images == {}


def test_clear(gallery, image_files):
    """clear() removes all images and clears the flow layout."""
    with patch.object(ThumbnailCard, 'load_image_async'):
        gallery.load_images(image_files)
    assert len(gallery.images) > 0

    gallery.clear()

    assert gallery.images == {}
    assert gallery.flow_layout.count() == 0


def test_load_images(gallery, image_files):
    """load_images() creates thumbnail cards and emits on_load_images."""
    on_load = MagicMock()
    gallery.on_load_images.connect(on_load)

    with patch.object(ThumbnailCard, 'load_image_async'):
        gallery.load_images(image_files)

    assert len(gallery.images) == 3
    on_load.assert_called_once()
    assert len(on_load.call_args[0][0]) == 3


def test_load_images__deduplicates(gallery, image_files):
    """Loading the same images twice doesn't create duplicates."""
    with patch.object(ThumbnailCard, 'load_image_async'):
        gallery.load_images(image_files)
        gallery.load_images(image_files)

    assert len(gallery.images) == 3


def test_load_images__empty(gallery):
    """Loading empty list is a no-op."""
    on_load = MagicMock()
    gallery.on_load_images.connect(on_load)
    gallery.load_images([])

    assert len(gallery.images) == 0
    on_load.assert_not_called()


def test_load_image__nonexistent_file(gallery):
    result = gallery.load_image(Path('/nonexistent/image.jpg'))
    assert result is None


def test_load_image__duplicate(gallery, image_files):
    """load_image returns None if the image is already loaded."""
    gallery.load_image(image_files[0], delayed_load=True)
    result = gallery.load_image(image_files[0])
    assert result is None


def test_load_image__creates_card(gallery, image_files):
    result = gallery.load_image(image_files[0], delayed_load=True)

    assert isinstance(result, ThumbnailCard)
    assert image_files[0] in gallery.images


def test_load_image__clears_help_text(gallery, image_files):
    """Loading the first image removes the initial help text."""
    initial_count = gallery.flow_layout.count()
    assert initial_count > 0  # Help text widget is present

    gallery.load_image(image_files[0], delayed_load=True)

    # Help text was cleared, then the new card was added
    assert gallery.flow_layout.count() == 1


def test_remove_image(gallery, image_files):
    with patch.object(ThumbnailCard, 'load_image_async'):
        gallery.load_images(image_files)

    gallery.remove_image(image_files[0])

    assert image_files[0] not in gallery.images
    assert len(gallery.images) == 2


def test_select_image(gallery, image_files):
    """select_image delegates to the fullscreen image viewer."""
    with patch.object(ThumbnailCard, 'load_image_async'):
        gallery.load_images(image_files)

    with patch.object(gallery.image_window, 'display_image_fullscreen') as mock_display:
        gallery.select_image(image_files[0])

    mock_display.assert_called_once_with(image_files[0], list(gallery.images.keys()))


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
    """Drag enter and move events accept only drags containing URLs"""
    event = MagicMock()
    event.mimeData.return_value = make_mime_data(image_files)
    getattr(gallery, handler)(event)
    assert event.acceptProposedAction.called is expected_accepted
    assert event.ignore.called is not expected_accepted


def test_drop_event(gallery, image_files):
    """dropEvent loads local files from dropped URLs, and skips non-local URLs"""
    mime_data = _url_mime_data(image_files)
    mime_data.setUrls(mime_data.urls() + [QUrl('https://example.com/photo4.jpg')])
    event = MagicMock()
    event.mimeData.return_value = mime_data

    with patch.object(ThumbnailCard, 'load_image_async'):
        gallery.dropEvent(event)

    event.acceptProposedAction.assert_called_once()
    assert sorted(gallery.images) == sorted(image_files)


def test_drop_event__text_only(gallery, image_files):
    """dropEvent ignores drags with only plain text paths"""
    event = MagicMock()
    event.mimeData.return_value = _text_mime_data(image_files)

    with patch.object(ThumbnailCard, 'load_image_async'):
        gallery.dropEvent(event)

    event.ignore.assert_called_once()
    assert gallery.images == {}


class _PendingSignalEmitter(QObject):
    """Minimal helper to emit a frozenset signal in tests."""

    signal = Signal(object)


_PENDING_TAXON = frozenset({'taxon', 'tags'})
_PENDING_ALL = frozenset({'taxon', 'observation', 'tags', 'geo', 'sidecar'})
_PENDING_EMPTY: frozenset[str] = frozenset()


@pytest.mark.parametrize(
    'pending, expected_visible',
    [(_PENDING_TAXON, True), (_PENDING_EMPTY, False)],
    ids=['show', 'hide'],
)
def test_image_gallery__connect_pending_signal(gallery, image_files, pending, expected_visible):
    """When the pending signal fires, all loaded cards reflect the new state."""
    with patch.object(ThumbnailCard, 'load_image_async'):
        gallery.load_images(image_files)

    emitter = _PendingSignalEmitter()
    gallery.connect_pending_signal(emitter.signal)

    emitter.signal.emit(pending)

    for card in gallery.images.values():
        assert card.icons.pending_container.isHidden() == (not expected_visible)


def test_image_gallery__new_card_inherits_pending_state(gallery, image_files):
    """A card loaded after connect_pending_signal() inherits the current pending state."""
    emitter = _PendingSignalEmitter()
    gallery.connect_pending_signal(emitter.signal)
    emitter.signal.emit(_PENDING_TAXON)

    card = gallery.load_image(image_files[0], delayed_load=True)

    assert not card.icons.pending_container.isHidden()


def test_image_gallery__pending_icons_propagate(gallery, image_files):
    """Pending signal switches per-icon colors on all loaded cards."""
    with patch.object(ThumbnailCard, 'load_image_async'):
        gallery.load_images(image_files)

    # Capture pre-signal pixmaps for one card
    card = next(iter(gallery.images.values()))
    before = card.icons.taxon_icon.pixmap().toImage()

    emitter = _PendingSignalEmitter()
    gallery.connect_pending_signal(emitter.signal)
    emitter.signal.emit(_PENDING_ALL)

    after = card.icons.taxon_icon.pixmap().toImage()
    assert before != after  # taxon icon swapped to primary color


# --- ThumbnailCard ---


def test_thumbnail_card__init(thumbnail_card):
    assert thumbnail_card.image_path == Path('/tmp/test_image.jpg')
    assert thumbnail_card.metadata is None
    assert 'test' in thumbnail_card.label.text()
    assert 'image' in thumbnail_card.label.text()


def test_thumbnail_card__set_metadata(thumbnail_card, mock_metadata):
    """set_metadata updates metadata, tooltip, and emits on_loaded."""
    on_loaded = MagicMock()
    thumbnail_card.on_loaded.connect(on_loaded)
    thumbnail_card.set_metadata(mock_metadata)
    assert thumbnail_card.metadata is mock_metadata
    assert thumbnail_card.toolTip() == 'Test summary'
    on_loaded.assert_called_once_with(thumbnail_card)


@pytest.mark.parametrize(
    'button, signal_name',
    [(Qt.LeftButton, 'on_select'), (Qt.MiddleButton, 'on_remove')],
    ids=['left_click_selects', 'middle_click_removes'],
)
def test_thumbnail_card__mouse_click(thumbnail_card, qtbot, button, signal_name):
    handler = MagicMock()
    getattr(thumbnail_card, signal_name).connect(handler)
    qtbot.mouseClick(thumbnail_card, button)
    handler.assert_called_once_with(thumbnail_card.image_path)


@pytest.mark.parametrize(
    'method, signal_name',
    [('remove', 'on_remove'), ('select', 'on_select')],
    ids=['remove', 'select'],
)
def test_thumbnail_card__signal(thumbnail_card, method, signal_name):
    handler = MagicMock()
    getattr(thumbnail_card, signal_name).connect(handler)
    getattr(thumbnail_card, method)()
    handler.assert_called_once_with(thumbnail_card.image_path)


@pytest.mark.parametrize(
    'has_observation, expected_prefix',
    [(True, 'observation'), (False, 'taxon')],
    ids=['observation', 'taxon'],
)
def test_thumbnail_card__copy_flickr_tags(
    thumbnail_card, mock_metadata, has_observation, expected_prefix
):
    """copy_flickr_tags copies tags to clipboard and emits message based on metadata."""
    mock_metadata.has_observation = has_observation
    thumbnail_card.metadata = mock_metadata
    on_copy = MagicMock()
    thumbnail_card.on_copy.connect(on_copy)

    with patch('naturtag.controllers.image_gallery.QApplication.clipboard') as mock_clipboard:
        thumbnail_card.copy_flickr_tags()

    mock_clipboard.return_value.setText.assert_called_once_with('tag1 tag2')
    on_copy.assert_called_once()
    message = on_copy.call_args[0][0]
    assert expected_prefix in message
    assert 'copied to clipboard' in message


def test_thumbnail_card__update_metadata(thumbnail_card, mock_metadata):
    """update_metadata sets metadata and triggers the pulse animation."""
    with patch.object(thumbnail_card, 'pulse') as mock_pulse:
        thumbnail_card.update_metadata(mock_metadata)

    assert thumbnail_card.metadata is mock_metadata
    mock_pulse.assert_called_once()


@pytest.mark.parametrize('pending', [True, False], ids=['show', 'hide'])
def test_thumbnail_card__set_pending(thumbnail_card, pending):
    """set_pending() on ThumbnailCard delegates to its icons."""
    thumbnail_card.set_pending(pending)
    assert thumbnail_card.icons.pending_container.isHidden() == (not pending)


# --- ThumbnailContextMenu ---


@pytest.mark.parametrize(
    'has_taxon, has_observation, expected_enabled_count',
    [
        (True, True, 7),
        (False, False, 2),
        (True, False, 5),
        (False, True, 4),
    ],
    ids=['all_metadata', 'no_metadata', 'taxon_only', 'observation_only'],
)
def test_context_menu__actions_enabled(
    thumbnail_card, mock_metadata, has_taxon, has_observation, expected_enabled_count
):
    """Correct number of actions are enabled based on available metadata."""
    mock_metadata.has_taxon = has_taxon
    mock_metadata.has_observation = has_observation
    thumbnail_card.metadata = mock_metadata

    thumbnail_card.context_menu.refresh_actions(thumbnail_card)

    actions = thumbnail_card.context_menu.actions()
    assert len(actions) == 7  # Always 7 actions total
    enabled = [a for a in actions if a.isEnabled()]
    assert len(enabled) == expected_enabled_count


# --- ThumbnailMetaIcons ---


@pytest.mark.parametrize('pending', [True, False], ids=['show', 'hide'])
def test_thumbnail_meta_icons__set_pending(thumbnail_card, pending):
    """set_pending() controls hidden state of the pending container."""
    thumbnail_card.icons.set_pending(pending)
    assert thumbnail_card.icons.pending_container.isHidden() == (not pending)


@pytest.mark.parametrize(
    'pending, pending_icons, non_pending_icons',
    [
        (
            frozenset({'taxon', 'tags'}),
            ['taxon_icon', 'tag_icon'],
            ['observation_icon', 'geo_icon', 'sidecar_icon'],
        ),
        (
            frozenset({'taxon', 'observation', 'geo', 'tags', 'sidecar'}),
            ['taxon_icon', 'observation_icon', 'geo_icon', 'tag_icon', 'sidecar_icon'],
            [],
        ),
    ],
    ids=['taxon_only', 'all'],
)
def test_thumbnail_meta_icons__set_pending_icons(
    thumbnail_card, pending, pending_icons, non_pending_icons
):
    """set_pending_icons() switches only the matching icons to primary color."""
    icons = thumbnail_card.icons
    # Capture secondary pixmaps before any pending state
    before = {
        name: getattr(icons, name).pixmap().toImage() for name in pending_icons + non_pending_icons
    }

    icons.set_pending_icons(pending)

    for name in pending_icons:
        assert getattr(icons, name).pixmap().toImage() != before[name], f'{name} should be primary'
    for name in non_pending_icons:
        assert getattr(icons, name).pixmap().toImage() == before[name], (
            f'{name} should stay secondary'
        )


def test_thumbnail_meta_icons__set_pending_icons__clears_on_empty(thumbnail_card):
    """set_pending_icons(frozenset()) restores icons to their original secondary pixmaps."""
    icons = thumbnail_card.icons
    before = icons.taxon_icon.pixmap().toImage()

    icons.set_pending_icons(frozenset({'taxon', 'tags'}))
    icons.set_pending_icons(frozenset())

    assert icons.taxon_icon.pixmap().toImage() == before


def test_thumbnail_card__update_metadata_resets_pending_icons(thumbnail_card, mock_metadata):
    """update_metadata() resets pending icon highlighting back to secondary color."""
    icons = thumbnail_card.icons
    before = icons.taxon_icon.pixmap().toImage()

    icons.set_pending_icons(frozenset({'taxon', 'tags'}))
    assert icons.taxon_icon.pixmap().toImage() != before  # confirm it changed

    with patch.object(thumbnail_card, 'pulse'):
        thumbnail_card.update_metadata(mock_metadata)

    assert icons.taxon_icon.pixmap().toImage() == before  # reset to secondary


# --- MetaThumbnail ---


def test_meta_thumbnail__get_pixmap_meta__returns_placeholder_on_error(qtbot):
    """get_pixmap_meta returns (None, metadata, error_str) when thumbnail generation fails,
    so the caller can show a placeholder image instead of crashing.
    """
    from PySide6.QtWidgets import QWidget

    parent = QWidget()
    qtbot.addWidget(parent)
    thumbnail = MetaThumbnail(parent)
    qtbot.addWidget(thumbnail)

    with (
        patch(
            'naturtag.controllers.image_gallery.generate_thumbnail',
            side_effect=ValueError('No embedded thumbnail found in RAW file'),
        ),
        patch('naturtag.controllers.image_gallery.DerivedMetadata') as mock_meta_cls,
    ):
        mock_meta_cls.return_value = MagicMock()
        image, metadata, error = thumbnail.get_pixmap_meta(Path('/test/photo.ORF'))

    assert image is None
    assert 'No embedded thumbnail found in RAW file' in error
    assert metadata is mock_meta_cls.return_value


# --- Error handling ---


@pytest.mark.parametrize(
    'error, expected_hidden, expected_tooltip',
    [
        ('Something went wrong', False, 'Something went wrong'),
        (None, True, ''),
    ],
    ids=['error', 'no_error'],
)
def test_thumbnail_meta_icons__set_error(thumbnail_card, error, expected_hidden, expected_tooltip):
    """set_error() controls hidden state and tooltip of the error container."""
    thumbnail_card.icons.set_error(error)
    assert thumbnail_card.icons.error_container.isHidden() == expected_hidden
    assert expected_tooltip in thumbnail_card.icons.error_icon.toolTip()


def test_thumbnail_card__load_image__error(thumbnail_card, mock_metadata):
    """load_image() shows error icon when thumbnail generation raises."""
    with (
        patch(
            'naturtag.controllers.image_gallery.generate_thumbnail',
            side_effect=OSError('bad file'),
        ),
        patch('naturtag.controllers.image_gallery.DerivedMetadata', return_value=mock_metadata),
    ):
        thumbnail_card.load_image()

    assert not thumbnail_card.icons.error_container.isHidden()
    assert 'bad file' in thumbnail_card.icons.error_icon.toolTip()


def test_thumbnail_card__load_image_async__error_signal(thumbnail_card):
    """on_load_error signal from MetaThumbnail triggers the error icon after load_image_async."""
    thumbnail_card.load_image_async(MagicMock())

    # Simulate error signal firing from MetaThumbnail
    thumbnail_card.image.on_load_error.emit('network timeout')

    assert not thumbnail_card.icons.error_container.isHidden()
    assert 'network timeout' in thumbnail_card.icons.error_icon.toolTip()

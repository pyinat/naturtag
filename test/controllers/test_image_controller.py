"""Tests for ImageController."""

from unittest.mock import MagicMock, patch

import pytest

from naturtag.controllers.image_controller import ImageController
from test.conftest import _make_obs, _make_taxon


@pytest.fixture
def controller(qtbot, mock_app):
    with patch('naturtag.controllers.image_controller.get_app', return_value=mock_app):
        ctrl = ImageController()
    qtbot.addWidget(ctrl)
    return ctrl


def test_init(controller):
    assert controller.selected_taxon_id is None
    assert controller.selected_observation_id is None
    assert controller.selected_observation is None


def test_run__no_images(controller):
    on_message = MagicMock()
    controller.on_message.connect(on_message)

    controller.run()

    on_message.assert_any_call('Select images to tag')


def test_run__no_selection(controller):
    """Has images but no taxon/observation selected."""
    controller.gallery.images = {'/tmp/img.jpg': MagicMock()}
    on_message = MagicMock()
    controller.on_message.connect(on_message)

    controller.run()

    on_message.assert_any_call('Select either an observation or an organism to tag images with')


@pytest.mark.parametrize(
    'taxon_id, obs_id',
    [(42, None), (None, 99)],
    ids=['with_taxon', 'with_observation'],
)
def test_run__schedules_tagging(controller, mock_app, taxon_id, obs_id):
    controller.gallery.images = {'/tmp/img.jpg': MagicMock()}
    controller.selected_taxon_id = taxon_id
    controller.selected_observation_id = obs_id
    mock_app._futures.clear()
    mock_app.threadpool.schedule.reset_mock()

    with patch(
        'naturtag.controllers.image_controller.tag_images', return_value=[MagicMock()]
    ) as mock_tag:
        controller.run()
        # Extract and invoke the scheduled per-image callable
        scheduled_fn = mock_app.threadpool.schedule.call_args[0][0]
        scheduled_fn('/tmp/img.jpg')

    mock_app.threadpool.schedule.assert_called_once()
    mock_tag.assert_called_once()


def test_select_taxon(controller):
    controller.select_taxon(_make_taxon(id=42))

    assert controller.selected_taxon_id == 42
    assert controller.selected_observation_id is None
    assert controller.selected_observation is None


@pytest.mark.parametrize('source', ['taxon', 'observation'])
def test_select__source_card_thumbnail(controller, source):
    """The selected taxon or observation card requests its thumbnail asynchronously, once"""
    with patch('naturtag.controllers.image_controller.set_pixmap_async') as mock_set_pixmap:
        if source == 'taxon':
            item = _make_taxon(id=42)
            controller.select_taxon(item)
        else:
            item = _make_obs(id=99)
            controller.select_observation(item)

    mock_set_pixmap.assert_called_once()
    assert mock_set_pixmap.call_args.kwargs['url'] == item.default_photo.thumbnail_url


def test_select_taxon__clears_selected_observation(controller):
    """Selecting a taxon clears a previously stored observation object."""
    controller.selected_observation = _make_obs(id=99)

    controller.select_taxon(_make_taxon(id=42))

    assert controller.selected_observation is None


def test_select_taxon__same_id_skipped(controller):
    """No update when same taxon already selected."""
    controller.selected_taxon_id = 42

    controller.select_taxon(_make_taxon(id=42))

    assert controller.selected_taxon_id == 42


def test_select_observation(controller):
    controller.select_observation(_make_obs(id=99))

    assert controller.selected_observation_id == 99
    assert controller.selected_taxon_id is None


def test_select_observation__same_id_skipped(controller):
    """No update when same observation already selected."""
    controller.selected_observation_id = 99

    controller.select_observation(_make_obs(id=99))

    assert controller.selected_observation_id == 99


@pytest.mark.parametrize(
    'method, id_attr, value',
    [
        ('select_taxon_by_id', 'selected_taxon_id', 42),
        ('select_observation_by_id', 'selected_observation_id', 99),
    ],
    ids=['taxon', 'observation'],
)
def test_select_by_id(controller, mock_app, method, id_attr, value):
    mock_app._futures.clear()
    mock_app.threadpool.schedule.reset_mock()

    with patch('naturtag.controllers.image_controller.get_app', return_value=mock_app):
        getattr(controller, method)(value)

    mock_app.threadpool.schedule.assert_called_once()


@pytest.mark.parametrize(
    'method, id_attr, value',
    [
        ('select_taxon_by_id', 'selected_taxon_id', 42),
        ('select_observation_by_id', 'selected_observation_id', 99),
    ],
    ids=['taxon', 'observation'],
)
def test_select_by_id__same_id_skipped(controller, mock_app, method, id_attr, value):
    setattr(controller, id_attr, value)
    mock_app.threadpool.schedule.reset_mock()

    with patch('naturtag.controllers.image_controller.get_app', return_value=mock_app):
        getattr(controller, method)(value)

    mock_app.threadpool.schedule.assert_not_called()


def test_clear(controller):
    controller.selected_taxon_id = 42
    controller.selected_observation_id = 99
    controller.selected_observation = _make_obs(id=99)

    controller.clear()

    assert controller.selected_taxon_id is None
    assert controller.selected_observation_id is None
    assert controller.selected_observation is None


@pytest.mark.parametrize(
    'url, expected_method',
    [
        ('https://www.inaturalist.org/observations/12345', 'select_observation_by_id'),
        ('https://www.inaturalist.org/taxa/48978', 'select_taxon_by_id'),
    ],
    ids=['observation_url', 'taxon_url'],
)
def test_paste__url(controller, mock_app, url, expected_method):
    mock_app.threadpool.schedule.reset_mock()

    with (
        patch('naturtag.controllers.image_controller.QApplication.clipboard') as mock_clipboard,
        patch('naturtag.controllers.image_controller.get_app', return_value=mock_app),
    ):
        mock_clipboard.return_value.text.return_value = url
        controller.paste()

    mock_app.threadpool.schedule.assert_called_once()


def test_paste__image_paths(controller):
    with patch('naturtag.controllers.image_controller.QApplication.clipboard') as mock_clipboard:
        mock_clipboard.return_value.text.return_value = '/tmp/photo1.jpg\n/tmp/photo2.jpg'
        with patch.object(controller.gallery, 'load_images') as mock_load:
            controller.paste()

    mock_load.assert_called_once_with(['/tmp/photo1.jpg', '/tmp/photo2.jpg'])


def test_refresh__no_images(controller):
    on_message = MagicMock()
    controller.on_message.connect(on_message)

    controller.refresh()

    on_message.assert_any_call('Select images to tag')


@pytest.mark.parametrize(
    'method, arg, expected_pending',
    [
        ('select_taxon', _make_taxon(id=42), frozenset({'taxon', 'tags', 'sidecar'})),
        (
            'select_observation',
            _make_obs(id=99, location=(45.5, -122.6)),
            frozenset({'taxon', 'observation', 'tags', 'geo', 'sidecar'}),
        ),
        (
            'select_observation',
            _make_obs(id=99, location=None),
            frozenset({'taxon', 'observation', 'tags', 'sidecar'}),
        ),
    ],
    ids=['taxon', 'observation_with_geo', 'observation_without_geo'],
)
def test_selection_changed_signal__emits_pending_frozenset(
    controller, method, arg, expected_pending
):
    """select_taxon and select_observation emit the correct frozenset of pending icon keys.

    settings.sidecar defaults to True in tests, so 'sidecar' is always included.
    """
    handler = MagicMock()
    controller.on_selection_changed.connect(handler)

    getattr(controller, method)(arg)

    handler.assert_called_once()
    assert handler.call_args[0][0] == expected_pending


def test_selection_changed_signal__no_sidecar_when_disabled(controller):
    """'sidecar' is excluded from the pending set when settings.sidecar is False."""
    controller.app.settings.sidecar = False
    handler = MagicMock()
    controller.on_selection_changed.connect(handler)

    controller.select_taxon(_make_taxon(id=42))

    emitted = handler.call_args[0][0]
    assert 'sidecar' not in emitted


def test_selection_changed_signal__clear_emits_empty_frozenset(controller):
    """clear() emits on_selection_changed with an empty frozenset."""
    handler = MagicMock()
    controller.on_selection_changed.connect(handler)

    controller.clear()

    handler.assert_called_once()
    assert handler.call_args[0][0] == frozenset()


def test_update_metadata__removed_image(controller):
    """A tagging result for an image that was removed from the gallery is ignored"""
    remaining = MagicMock()
    controller.gallery.images = {'/tmp/remaining.jpg': remaining}
    metadata = MagicMock(image_path='/tmp/removed.jpg')

    controller.update_metadata(metadata)

    remaining.update_metadata.assert_not_called()


# --- Stale metadata source lookups ---


def _lookup(controller, mock_app, source: str, source_id: int):
    """Request a taxon or observation by ID, and return the signals for the scheduled lookup"""
    mock_app._futures.clear()
    with patch('naturtag.controllers.image_controller.get_app', return_value=mock_app):
        getattr(controller, f'select_{source}_by_id')(source_id)
    return mock_app._futures[-1] if mock_app._futures else None


def _make_source(source: str, source_id: int):
    return _make_taxon(id=source_id) if source == 'taxon' else _make_obs(id=source_id)


def _selected(controller) -> tuple[str | None, int | None]:
    if controller.selected_taxon_id:
        return 'taxon', controller.selected_taxon_id
    if controller.selected_observation_id:
        return 'observation', controller.selected_observation_id
    return None, None


@pytest.mark.parametrize(
    'first, second',
    [
        ('taxon', 'taxon'),
        ('observation', 'observation'),
        ('taxon', 'observation'),
        ('observation', 'taxon'),
    ],
)
def test_select_by_id__out_of_order(controller, mock_app, first, second):
    """If two lookups (of the same or different types) finish in reverse order, the second one
    stays selected
    """
    lookup_1 = _lookup(controller, mock_app, first, 1)
    lookup_2 = _lookup(controller, mock_app, second, 2)

    lookup_2.on_result.emit(_make_source(second, 2))
    lookup_1.on_result.emit(_make_source(first, 1))

    assert _selected(controller) == (second, 2)


@pytest.mark.parametrize('source', ['taxon', 'observation'])
def test_select_by_id__direct_selection_while_pending(controller, mock_app, source):
    """A direct selection made while a lookup is pending isn't replaced by the late result"""
    lookup = _lookup(controller, mock_app, source, 1)
    controller.select_taxon(_make_taxon(id=3))

    lookup.on_result.emit(_make_source(source, 1))

    assert _selected(controller) == ('taxon', 3)


@pytest.mark.parametrize('source', ['taxon', 'observation'])
def test_select_by_id__reselect_current(controller, mock_app, source):
    """Showing B, looking up A, then B again: A's late result doesn't replace B"""
    getattr(controller, f'select_{source}')(_make_source(source, 2))
    lookup_a = _lookup(controller, mock_app, source, 1)
    assert _lookup(controller, mock_app, source, 2) is None  # Already selected; no lookup

    lookup_a.on_result.emit(_make_source(source, 1))

    assert _selected(controller) == (source, 2)


@pytest.mark.parametrize('source', ['taxon', 'observation'])
def test_select_by_id__clear_then_late_result(controller, mock_app, source):
    """A lookup that finishes after Clear doesn't restore a metadata source"""
    lookup = _lookup(controller, mock_app, source, 1)
    controller.clear()

    lookup.on_result.emit(_make_source(source, 1))

    assert _selected(controller) == (None, None)

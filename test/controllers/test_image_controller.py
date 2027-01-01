"""Tests for ImageController."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image
from pyinaturalist import Observation
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from naturtag.controllers.image_controller import ImageController, WriteResult, refresh_metadata
from naturtag.controllers.image_gallery import MetadataState, PendingRole, WriteErrorRole
from naturtag.metadata import DerivedMetadata
from naturtag.widgets import ObservationList, TaxonList
from test.conftest import SAMPLE_DATA_DIR, _make_obs, _make_taxon


@pytest.fixture
def controller(qtbot, mock_app):
    with patch('naturtag.controllers.image_controller.get_app', return_value=mock_app):
        ctrl = ImageController()
    qtbot.addWidget(ctrl)
    return ctrl


@pytest.fixture
def image_path(tmp_path) -> Path:
    path = tmp_path / 'img.jpg'
    path.write_bytes(b'\xff\xd8\xff\xe0')
    return path


def _state(summary: str = 'summary') -> MetadataState:
    return MetadataState(metadata=MagicMock(), flags=frozenset({'taxon'}), summary=summary)


def _add_image(controller, mock_app, path: Path, loaded: bool = True):
    """Add an image to the gallery, and optionally finish loading it"""
    mock_app._futures.clear()
    controller.gallery.load_images([path])
    (scan,) = mock_app._futures
    mock_app._futures.clear()
    scan.on_result.emit(scan.run())
    (signals,) = mock_app._futures
    if loaded:
        signals.on_result.emit((QImage(10, 10, QImage.Format_RGB32), _state('Loaded'), None))
    mock_app._futures.clear()
    mock_app.threadpool.schedule.reset_mock()
    return signals


def test_init(controller):
    assert controller.selected_taxon_id is None
    assert controller.selected_observation_id is None
    assert controller.selected_observation is None


def test_run__no_images(controller):
    on_message = MagicMock()
    controller.on_message.connect(on_message)

    controller.run()

    on_message.assert_any_call('Select images to tag')


def test_run__no_selection(controller, mock_app, image_path):
    """Has images but no taxon/observation selected."""
    _add_image(controller, mock_app, image_path)
    on_message = MagicMock()
    controller.on_message.connect(on_message)

    controller.run()

    on_message.assert_any_call('Select either an observation or an organism to tag images with')


@pytest.mark.parametrize(
    'taxon_id, obs_id',
    [(42, None), (None, 99)],
    ids=['with_taxon', 'with_observation'],
)
def test_run__schedules_tagging(controller, mock_app, image_path, taxon_id, obs_id):
    """Tagging runs in the thread pool, and its result updates the gallery"""
    _add_image(controller, mock_app, image_path)
    controller.selected_taxon_id = taxon_id
    controller.selected_observation_id = obs_id
    tagged = MagicMock(image_path=image_path, has_taxon=True, has_observation=bool(obs_id))

    with (
        patch(
            'naturtag.controllers.image_controller.tag_images', return_value=[tagged]
        ) as mock_tag,
        patch.object(MetadataState, 'from_metadata', return_value=_state('Tagged')),
    ):
        controller.run()
        (task,) = mock_app._futures
        result = task.run()
    task.on_result.emit(result)

    assert mock_tag.call_args.args[:3] == ([image_path], obs_id, taxon_id)
    assert controller.gallery.get_metadata(image_path) is result.state.metadata


def test_overlapping_runs_write_in_order(
    controller: ImageController, mock_app: QApplication, image_path: Path
) -> None:
    """Delay the first write until both runs have been requested, then check the saved JPEG."""
    Image.new('RGB', (64, 64)).save(image_path)
    _add_image(controller, mock_app, image_path)
    first, second = _make_taxon(id=101), _make_taxon(id=202)
    mock_app.client.from_id.side_effect = lambda _, taxon_id: Observation(
        taxon=_make_taxon(id=taxon_id)
    )

    controller.select_taxon(first)
    controller.run()
    controller.select_taxon(second)
    controller.run()

    (task,) = mock_app._futures
    task.on_result.emit(task.run())
    task.on_finished.emit()
    assert DerivedMetadata(image_path).taxon_id == first.id
    assert controller.gallery.model.index(0).data(PendingRole)

    _, task = mock_app._futures
    task.on_result.emit(task.run())
    task.on_finished.emit()
    assert DerivedMetadata(image_path).taxon_id == second.id
    assert controller.gallery.get_metadata(image_path).taxon_id == second.id
    assert not controller.gallery.model.index(0).data(PendingRole)


def test_writes_only_queue_for_shared_files(
    controller: ImageController, mock_app: QApplication, tmp_path: Path
) -> None:
    """An unrelated file can proceed while a RAW and JPEG sharing an XMP file take turns."""
    jpg, raw, other = (tmp_path / name for name in ('a.jpg', 'a.orf', 'b.jpg'))
    model = controller.gallery.model
    for operation in model.add_paths([jpg, raw, other]).values():
        model.apply_load(operation, None, _state(), None)
    controller.select_taxon(_make_taxon())
    controller.run()

    assert [job.kwargs['image_path'] for job in mock_app._futures] == [jpg, other]
    mock_app._futures[0].on_finished.emit()
    assert mock_app._futures[-1].kwargs['image_path'] == raw


def _run_tasks(mock_app: QApplication) -> int:
    """Run all scheduled tasks in order, including any started when an earlier one finishes"""
    count = 0
    while mock_app._futures:
        task = mock_app._futures.pop(0)
        task.on_result.emit(task.run())
        task.on_finished.emit()
        count += 1
    return count


def test_source_looked_up_once_per_batch(
    controller: ImageController, mock_app: QApplication, tmp_path: Path
) -> None:
    """Images tagged or refreshed in one batch share a single observation/taxon lookup"""
    taxon = _make_taxon(id=101)
    mock_app.client.from_id.return_value = Observation(taxon=taxon)
    for name in ('a.jpg', 'b.jpg'):
        path = tmp_path / name
        Image.new('RGB', (64, 64)).save(path)
        _add_image(controller, mock_app, path)
    controller.select_taxon(taxon)

    controller.run()
    assert _run_tasks(mock_app) == 2
    mock_app.client.from_id.assert_called_once_with(None, taxon.id)
    assert all(m.taxon_id == taxon.id for m in map(DerivedMetadata, tmp_path.glob('*.jpg')))

    mock_app.client.from_id.reset_mock()
    controller.refresh()
    assert _run_tasks(mock_app) == 2
    mock_app.client.from_id.assert_called_once_with(None, taxon.id)


def test_stop_writes(controller: ImageController, mock_app: QApplication, image_path: Path) -> None:
    """After writes are stopped, a finishing write doesn't start the next one, and no new writes
    are queued
    """
    _add_image(controller, mock_app, image_path)
    controller.select_taxon(_make_taxon())
    controller.run()
    controller.run()
    assert controller.pending_writes == 2

    controller.stop_writes()
    assert controller.pending_writes == 1
    controller.run()
    (task,) = mock_app._futures
    task.on_finished.emit()

    assert len(mock_app._futures) == 1
    assert controller.pending_writes == 0


@pytest.mark.parametrize('success', [True, False])
def test_refresh_waits_for_tag(
    controller: ImageController, mock_app: QApplication, image_path: Path, success: bool
) -> None:
    _add_image(controller, mock_app, image_path)
    original = controller.gallery.get_metadata(image_path)
    controller.select_taxon(_make_taxon())
    controller.run()
    controller.refresh()

    (tag,) = mock_app._futures
    tagged = _state('Tagged')
    if success:
        tag.on_result.emit(WriteResult(tagged))
    else:
        tag.on_error.emit(OSError('write failed'))
    tag.on_finished.emit()
    _, refresh = mock_app._futures
    assert refresh.kwargs['metadata'] is (tagged.metadata if success else original)


def test_select_taxon(controller):
    controller.select_taxon(_make_taxon(id=42))

    assert controller.selected_taxon_id == 42
    assert controller.selected_observation_id is None
    assert controller.selected_observation is None


@pytest.mark.parametrize(
    'source, list_type, signal_name',
    [
        ('taxon', TaxonList, 'on_view_taxon_id'),
        ('observation', ObservationList, 'on_view_observation_id'),
    ],
)
def test_select__source_card(controller, source, list_type, signal_name):
    """The selected taxon or observation is shown as a card, and selecting it requests to view
    it in its own tab
    """
    item = _make_taxon(id=42) if source == 'taxon' else _make_obs(id=99)
    getattr(controller, f'select_{source}')(item)
    on_view = MagicMock()
    getattr(controller, signal_name).connect(on_view)

    cards = controller.findChildren(list_type)
    assert len(cards) == 1
    assert cards[0].model().items == [item]
    cards[0].on_select.emit(item.id)
    on_view.assert_called_once_with(item.id)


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


def test_observation_card_width_follows_counts(controller: ImageController) -> None:
    """Make room for extra icons without expanding the card for long location names."""
    controller.select_observation(_make_obs(id=1, place_guess='Long location ' * 50))
    first = controller.data_source_card.itemAt(0).widget()
    controller.select_observation(_make_obs(id=2, sounds=[{'id': 1}], identifications_count=1000))
    second = controller.data_source_card.itemAt(0).widget()
    assert second.minimumWidth() > first.minimumWidth()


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


def test_tag_result__removed_image(controller, mock_app, image_path):
    """A tagging result for an image that was removed from the gallery is ignored"""
    _add_image(controller, mock_app, image_path)
    controller.selected_taxon_id = 42
    with patch('naturtag.controllers.image_controller.tag_images'):
        controller.run()
    controller.gallery.remove_image(image_path)

    mock_app._futures[-1].on_result.emit(WriteResult(_state('Tagged')))

    assert controller.gallery.paths == []


# --- Refresh ---


@pytest.mark.parametrize('method', ['run', 'refresh'])
def test_still_loading(controller, mock_app, image_path, method):
    """Tags aren't written until images have finished loading"""
    _add_image(controller, mock_app, image_path, loaded=False)
    on_message = MagicMock()
    controller.on_message.connect(on_message)

    controller.selected_taxon_id = 42
    getattr(controller, method)()

    on_message.assert_any_call(f'Images are still loading; {method} again after they finish')
    mock_app.threadpool.schedule.assert_not_called()


def test_refresh__updates_gallery(controller, mock_app, image_path):
    _add_image(controller, mock_app, image_path)
    loaded = controller.gallery.get_metadata(image_path)

    controller.refresh()

    (task,) = mock_app._futures
    assert task.callback is refresh_metadata
    assert task.kwargs['metadata'] is loaded
    refreshed = _state('Refreshed')
    task.on_result.emit(WriteResult(refreshed))
    assert controller.gallery.get_metadata(image_path) is refreshed.metadata


def test_refresh_metadata__copies_metadata():
    """Refreshing doesn't modify the displayed metadata object"""
    metadata = MagicMock()
    copied = MagicMock()
    with (
        patch('naturtag.controllers.image_controller.copy.deepcopy', return_value=copied),
        patch(
            'naturtag.controllers.image_controller.refresh_metadata_tags', return_value=copied
        ) as mock_refresh,
        patch.object(MetadataState, 'from_metadata', side_effect=lambda m: _state()) as mock_state,
    ):
        refresh_metadata(metadata, client=MagicMock(), settings=MagicMock())

    assert mock_refresh.call_args.args[0] is copied
    mock_state.assert_called_once_with(copied)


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


@pytest.mark.parametrize('superseded', [False, True])
@pytest.mark.parametrize(
    'signal, value, message',
    [
        ('on_result', None, '{} 1 not found'),
        ('on_error', OSError('offline'), 'Failed to load {} 1'),
    ],
    ids=['not_found', 'error'],
)
@pytest.mark.parametrize(
    'method, name',
    [('select_taxon_by_id', 'Taxon'), ('select_observation_by_id', 'Observation')],
    ids=['taxon', 'observation'],
)
def test_select_by_id__failed(
    controller, mock_app, method, name, signal, value, message, superseded
):
    """Show a message if a record doesn't exist or can't be loaded, unless the lookup was superseded"""
    mock_app._futures.clear()
    getattr(controller, method)(1)
    lookup = mock_app._futures[-1]
    if superseded:
        getattr(controller, method)(2)
    on_message = MagicMock()
    controller.on_message.connect(on_message)

    getattr(lookup, signal).emit(value)

    if superseded:
        on_message.assert_not_called()
    else:
        on_message.assert_called_once_with(message.format(name))
    assert not controller.has_selection


@pytest.fixture
def raw_pair(tmp_path) -> tuple[Path, Path]:
    """A JPG and RAW file sharing a basename"""
    jpg, raw = tmp_path / 'pair.jpg', tmp_path / 'pair.ORF'
    Image.new('RGB', (64, 64)).save(jpg)
    raw.write_bytes((SAMPLE_DATA_DIR / 'raw_without_sidecar.ORF').read_bytes())
    return jpg, raw


def test_run__raw_pair(controller: ImageController, mock_app: QApplication, raw_pair) -> None:
    """Both files in a RAW+JPG pair are tagged in one task, and the JPG's row is updated"""
    jpg, raw = raw_pair
    taxon = _make_taxon(id=101)
    mock_app.client.from_id.return_value = Observation(taxon=taxon)
    _add_image(controller, mock_app, raw)
    _add_image(controller, mock_app, jpg)
    controller.select_taxon(taxon)

    controller.run()
    (task,) = mock_app._futures
    assert task.kwargs == {'image_path': jpg, 'raw_path': raw}
    assert _run_tasks(mock_app) == 1

    assert DerivedMetadata(jpg).taxon_id == taxon.id
    assert DerivedMetadata(raw).taxon_id == taxon.id
    assert controller.gallery.get_metadata(jpg).taxon_id == taxon.id


def test_run__raw_pair_failure(controller: ImageController, mock_app: QApplication, raw_pair):
    """If one file in a pair fails to write, the other is still updated, and the row shows the
    error and stays pending so it can be retried
    """
    jpg, raw = raw_pair
    _add_image(controller, mock_app, raw)
    _add_image(controller, mock_app, jpg)
    controller.select_taxon(_make_taxon())

    def tag_images(paths, *args, failures, **kwargs):
        failures[raw] = 'Permission denied'
        return [MagicMock(image_path=jpg)]

    with (
        patch('naturtag.controllers.image_controller.tag_images', side_effect=tag_images),
        patch.object(MetadataState, 'from_metadata', return_value=_state('Tagged')),
    ):
        controller.run()
        _run_tasks(mock_app)

    index = controller.gallery.model.index(0)
    assert controller.gallery.model.item(jpg).state.summary == 'Tagged'
    assert "Couldn't write pair.ORF: Permission denied" in index.data(WriteErrorRole)
    assert index.data(PendingRole)


@pytest.mark.parametrize(
    'n_failed, expected_names',
    [
        (0, None),
        (2, 'f0.jpg, f1.jpg'),
        (5, 'f0.jpg, f1.jpg, f2.jpg, and 2 more'),
    ],
    ids=['no_failures', 'some_failures', 'many_failures'],
)
def test_write_failures__one_summary_per_batch(
    controller: ImageController, mock_app: QApplication, tmp_path: Path, n_failed, expected_names
):
    """After all queued writes finish, one message lists the files that couldn't be written"""
    images = [tmp_path / f'f{i}.jpg' for i in range(5)]
    for path in images:
        path.write_bytes(b'\xff\xd8\xff\xe0')
        _add_image(controller, mock_app, path)
    failed = set(images[:n_failed])
    controller.select_taxon(_make_taxon())
    on_message = MagicMock()
    controller.on_message.connect(on_message)

    def tag_images(paths, *args, failures, **kwargs):
        if paths[0] in failed:
            failures[paths[0]] = 'Permission denied'
            return []
        return [MagicMock(image_path=paths[0])]

    with (
        patch('naturtag.controllers.image_controller.tag_images', side_effect=tag_images),
        patch.object(MetadataState, 'from_metadata', return_value=_state('Tagged')),
    ):
        controller.run()
        on_message.reset_mock()
        _run_tasks(mock_app)

    if expected_names:
        on_message.assert_called_once_with(
            f"Couldn't write {n_failed} file(s): {expected_names}. "
            'Hover over the warning icons for details.'
        )
    else:
        on_message.assert_not_called()


def test_refresh__raw_pair(controller: ImageController, mock_app: QApplication, raw_pair):
    jpg, raw = raw_pair
    _add_image(controller, mock_app, raw)
    _add_image(controller, mock_app, jpg)

    controller.refresh()

    (task,) = mock_app._futures
    assert task.kwargs['metadata'] is controller.gallery.get_metadata(jpg)
    assert task.kwargs['raw_path'] == raw

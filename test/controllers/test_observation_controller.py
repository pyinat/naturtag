"""Tests for ObservationController."""

from unittest.mock import MagicMock, patch

import pytest
from pyinaturalist import Photo

from naturtag.constants import Priority
from naturtag.controllers.observation_controller import (
    PRECACHE_GROUP,
    DbPageResult,
    ObservationController,
    SyncPage,
)
from test.conftest import THUMB_URL, ScheduledTask, _make_obs, _make_taxon


@pytest.fixture
def controller(qtbot, mock_app):
    """A controller without the delayed startup load and sync. Otherwise, startup may or may not
    run before the test, depending on whether its timer fires while pytest-qt processes events
    after setup.
    """
    with patch('naturtag.controllers.observation_controller.QTimer'):
        ctrl = ObservationController()
    qtbot.addWidget(ctrl)
    return ctrl


@pytest.mark.parametrize('username', ['testuser', None])
def test_startup(qtbot, mock_app, username):
    """On startup, cached observations are loaded from the DB, and then a sync is started"""
    mock_app.settings.username = username
    ctrl = ObservationController()
    qtbot.addWidget(ctrl)
    qtbot.wait(10)

    assert mock_app.threadpool.schedule.called is bool(username)
    assert mock_app.threadpool.schedule_paginator.called is bool(username)
    assert ctrl._sync_in_progress is bool(username)


def test_init(controller):
    assert controller.page == 1
    assert controller.total_pages == 0
    assert controller.total_results == 0
    assert controller.displayed_observation is None


def test_display_observation_by_id(controller, mock_app):
    mock_app._futures.clear()
    controller.display_observation_by_id(42)

    mock_app.threadpool.schedule.assert_called()
    assert len(mock_app._futures) >= 1


def test_display_observation_by_id__same_id(controller, mock_app):
    """No work scheduled when the same observation is already displayed."""
    controller.displayed_observation = _make_obs(id=42)
    mock_app._futures.clear()
    mock_app.threadpool.schedule.reset_mock()

    controller.display_observation_by_id(42)
    mock_app.threadpool.schedule.assert_not_called()


def test_display_observation(controller):
    obs = _make_obs(id=99)
    with patch.object(controller.obs_info, 'load') as mock_load:
        controller.display_observation(obs)

    assert controller.displayed_observation is obs
    mock_load.assert_called_once_with(obs)


def test_display_user_observations(controller):
    observations = [_make_obs(id=i) for i in range(3)]
    controller.total_results = 15

    controller.display_user_observations(observations)

    assert controller.user_observations.model().ids == [0, 1, 2]
    assert 'My Observations (15)' in controller.user_obs_group_box.box.title()


@pytest.mark.parametrize(
    'page, total_pages, loaded_pages, action, expected_page',
    [
        (2, 5, 5, 'next', 3),
        (3, 3, 3, 'next', 3),  # at limit
        (2, 10, 2, 'next', 2),  # limited by loaded_pages
        (3, 5, 5, 'prev', 2),
        (1, 5, 5, 'prev', 1),  # at start
    ],
    ids=['next', 'next__at_limit', 'next__limited_by_loaded_pages', 'prev', 'prev__at_start'],
)
def test_pagination(controller, mock_app, page, total_pages, loaded_pages, action, expected_page):
    controller.page = page
    controller.total_pages = total_pages
    controller.loaded_pages = loaded_pages
    mock_app._futures.clear()

    getattr(controller, f'{action}_page')()

    assert controller.page == expected_page


@pytest.mark.parametrize(
    'page, total_pages, loaded_pages, prev_enabled, next_enabled, label',
    [
        (2, 5, 5, True, True, 'Page 2 / 5'),
        (1, 3, 3, False, True, 'Page 1 / 3'),
        (3, 3, 3, True, False, 'Page 3 / 3'),
    ],
    ids=['middle', 'first', 'last'],
)
def test_update_pagination_buttons(
    controller, page, total_pages, loaded_pages, prev_enabled, next_enabled, label
):
    controller.page = page
    controller.total_pages = total_pages
    controller.loaded_pages = loaded_pages

    controller.update_pagination_buttons()

    assert controller.prev_button.isEnabled() == prev_enabled
    assert controller.next_button.isEnabled() == next_enabled
    assert controller.page_label.text() == label


def test_cold_start(controller, mock_app):
    """When DB count is 0: _is_cold_start=True, returns empty list, title shows 'loading...'."""
    mock_app.client.observations.count_db.return_value = 0
    controller.start_background_sync()

    result = controller._get_db_page(page=1, generation=controller._cache_generation)

    assert result.is_empty is True
    assert result.observations == []
    assert result.total_results == 0

    # State mutation happens in on_db_page_loaded (main thread)
    controller.on_db_page_loaded(result)
    assert controller._is_cold_start is True
    assert 'loading...' in controller.user_obs_group_box.box.title()


def test_warm_start(controller, mock_app):
    """When DB has data: _is_cold_start=False, loaded_pages=total_pages."""
    mock_app.client.observations.count_db.return_value = 75
    mock_app.client.observations.search_user_db.return_value = [_make_obs(id=i) for i in range(50)]

    result = controller._get_db_page(page=1, generation=controller._cache_generation)

    assert result.is_empty is False
    assert result.total_results == 75
    assert len(result.observations) == 50

    # State mutation happens in on_db_page_loaded (main thread)
    controller.on_db_page_loaded(result)
    assert controller._is_cold_start is False
    assert controller.total_results == 75
    assert controller.total_pages == 2  # ceil(75/50)
    assert controller.loaded_pages == controller.total_pages


def test_on_sync_page_received(controller, mock_app):
    controller.loaded_pages = 0

    controller.on_sync_page_received(SyncPage([_make_obs(id=i) for i in range(10)], 10))

    assert controller.loaded_pages == 1


def test_on_sync_page_received__persists_resume_id(controller, mock_app):
    """After receiving a sync page, sync_resume_id is set to the max observation ID."""
    controller.loaded_pages = 0
    observations = [_make_obs(id=5), _make_obs(id=20), _make_obs(id=12)]

    controller.on_sync_page_received(SyncPage(observations, len(observations)))

    assert mock_app.state.sync_resume_id == 20
    mock_app.state_saver.save.assert_called()


def test_on_sync_page_received__cold_start_trigger(controller, mock_app):
    """When _is_cold_start and loaded_pages==1, triggers load_observations_from_db."""
    controller._is_cold_start = True
    controller.loaded_pages = 0
    mock_app._futures.clear()

    controller.on_sync_page_received(SyncPage([_make_obs(id=i) for i in range(10)], 10))

    assert controller.loaded_pages == 1
    assert len(mock_app._futures) >= 1


def test_on_sync_error_received(controller, mock_app):
    """on_sync_error_received shows the error in the status bar. The sync is still in progress until
    its final signal, so another one can't be started before then.
    """
    controller._sync_in_progress = True

    with patch.object(controller, 'info') as mock_info:
        controller.on_sync_error_received(RuntimeError('connection refused'))

    assert controller._sync_in_progress is True
    mock_info.assert_called_once()
    assert 'connection refused' in mock_info.call_args[0][0]


@pytest.mark.parametrize('error', [True, False], ids=['error', 'cancelled'])
def test_sync__error_or_cancelled__cold_start_clears_title(controller, mock_app, error):
    """An unsuccessful sync resets the title when no observations were loaded yet."""
    controller._is_cold_start = True
    controller.user_obs_group_box.set_title('My Observations (loading...)')

    if error:
        controller.on_sync_error_received(RuntimeError('timeout'))
    controller.on_sync_complete_common()

    assert 'loading...' not in controller.user_obs_group_box.box.title()
    assert 'My Observations' in controller.user_obs_group_box.box.title()


def test_on_sync_error_received__warm_start_keeps_title(controller, mock_app):
    """A failed sync does not overwrite title when observations were already loaded."""
    controller._is_cold_start = False
    controller.user_obs_group_box.set_title('My Observations (42)')

    controller.on_sync_error_received(RuntimeError('timeout'))
    controller.on_sync_complete_common()

    assert '42' in controller.user_obs_group_box.box.title()


def test_on_sync_complete(controller, mock_app):
    """After a successful sync (on_complete followed by on_finished), the checkpoint is updated
    and the current page is reloaded
    """
    mock_app._futures.clear()
    controller._sync_in_progress = True
    controller.on_sync_complete_success()
    controller.on_sync_complete_common()

    assert controller._sync_in_progress is False
    assert mock_app.state.sync_resume_id is None
    mock_app.state.set_obs_checkpoint.assert_called_once()
    mock_app.state_saver.save.assert_called_once()
    assert len(_db_reads(controller, mock_app)) == 1


def test_on_sync_complete__error_path_runs_common_finalization_only(controller, mock_app):
    """on_sync_complete_common handles shared finalization without success-only side effects."""
    controller._sync_in_progress = True
    controller._sync_succeeded = False
    controller._page_cache[1] = [_make_obs(id=1)]
    mock_app.state.sync_resume_id = 99
    mock_app._futures.clear()

    controller.on_sync_complete_common()

    assert controller._sync_in_progress is False
    assert mock_app.state.sync_resume_id == 99
    assert len(controller._page_cache) == 0
    mock_app.state.set_obs_checkpoint.assert_not_called()
    assert len(mock_app._futures) == 0


def test_sync_error_then_finished__does_not_finalize_success_state(controller, mock_app):
    """Error path should run common finalization only; success finalization must not run."""
    mock_app._futures.clear()
    finished = MagicMock()
    controller.on_sync_finished.connect(finished)
    controller.start_background_sync()
    signals = mock_app._futures[-1]
    mock_app.state.sync_resume_id = 42

    signals.on_error.emit(RuntimeError('timeout'))
    signals.on_finished.emit()

    assert mock_app.state.sync_resume_id == 42
    mock_app.state.set_obs_checkpoint.assert_not_called()
    finished.assert_called_once_with(False)


def test_refresh(controller, mock_app):
    controller._page_cache[1] = [_make_obs(id=1)]
    controller._page_cache[2] = [_make_obs(id=2)]
    controller.page = 3
    mock_app._futures.clear()

    controller.refresh()

    assert controller.page == 1
    assert controller.loaded_pages == 0
    assert len(controller._page_cache) == 0
    assert mock_app.state.sync_resume_id is None
    assert controller._sync_in_progress is True
    assert mock_app.threadpool.schedule.called
    assert mock_app.threadpool.schedule_paginator.called


@pytest.mark.parametrize('previous_user, expected_total', [('testuser', 500), ('other', None)])
def test_refresh__username_changed(controller, mock_app, previous_user, expected_total):
    """The previous user's observation count isn't used after changing the username"""
    mock_app.state.sync_username = previous_user
    controller.total_results = 500

    controller.refresh()

    sync_call = mock_app.threadpool.schedule_paginator.call_args
    assert sync_call.kwargs['total_results'] == expected_total
    assert sync_call.kwargs['username'] == 'testuser'


def test_refresh__no_username(controller, mock_app):
    """Without a username, nothing is synced (which would include observations from all users)"""
    mock_app.settings.username = ''
    mock_app.threadpool.schedule.reset_mock()
    mock_app.threadpool.schedule_paginator.reset_mock()
    on_message = MagicMock()
    controller.on_message.connect(on_message)

    controller.refresh()
    controller.start_background_sync()

    mock_app.threadpool.schedule.assert_not_called()
    mock_app.threadpool.schedule_paginator.assert_not_called()
    mock_app.state.begin_obs_sync.assert_not_called()
    assert controller.sync_in_progress is False
    on_message.assert_called_once()
    assert 'username' in on_message.call_args.args[0]


def test_refresh__blocked_while_sync_in_progress(controller, mock_app):
    """Refresh is a no-op (with status message) when a sync is already running."""
    controller._sync_in_progress = True
    controller.page = 3
    mock_app._futures.clear()
    mock_app.threadpool.schedule_paginator.reset_mock()

    with patch.object(controller, 'info') as mock_info:
        controller.refresh()

    mock_info.assert_called_once_with('Refresh already in progress')
    assert controller.page == 3  # unchanged
    mock_app.threadpool.schedule_paginator.assert_not_called()


def test_load_observations__cache_hit(controller, mock_app):
    observations = [_make_obs(id=i) for i in range(3)]
    controller._page_cache[1] = observations
    controller.total_results = 10
    mock_app._futures.clear()
    mock_app.threadpool.schedule.reset_mock()

    controller.load_observations_from_db()

    mock_app.threadpool.schedule.assert_not_called()
    assert controller.user_observations.model().ids == [0, 1, 2]


def test_page_cache__lru_eviction(controller, mock_app):
    """Page cache evicts least-recently-used pages when exceeding max size."""
    for p in range(1, 21):
        controller.page = p
        result = DbPageResult([_make_obs(id=p)], total_results=100, is_empty=False, page=p)
        controller.on_db_page_loaded(result)

    # Access page 1 to make it recently used
    controller.page = 1
    controller.load_observations_from_db()

    # Add page 21 — should evict page 2
    controller.page = 21
    result = DbPageResult([_make_obs(id=21)], total_results=100, is_empty=False, page=21)
    controller.on_db_page_loaded(result)

    assert 2 not in controller._page_cache
    assert set(controller._page_cache.keys()) == set(range(1, 22)) - {2}


def test_on_sync_complete__clears_cache(controller, mock_app):
    controller._page_cache[1] = [_make_obs(id=1)]
    controller.on_sync_complete_success()
    controller.on_sync_complete_common()
    assert len(controller._page_cache) == 0


def test_list_selection(controller, mock_app):
    """Selecting an observation card displays that observation"""
    mock_app.threadpool.schedule.reset_mock()
    controller.user_observations.on_select.emit(7)
    mock_app.threadpool.schedule.assert_called_once()


def test_start_background_sync__records_start_time(controller, mock_app):
    """The start time is recorded before any observations are requested"""
    mock_app.threadpool.schedule_paginator.side_effect = lambda *args, **kwargs: (
        mock_app.state.begin_obs_sync.assert_called_once_with('testuser')
    )
    controller.start_background_sync()
    mock_app.threadpool.schedule_paginator.assert_called_once()


def test_sync_observations__passes_resume_id(controller, mock_app):
    """_sync_observations passes sync_resume_id as id_above to the client."""
    mock_app.state.last_obs_check = None
    mock_app.state.sync_resume_id = 42
    mock_app.client.observations.search_user_paginated.return_value = iter([])

    list(controller._sync_observations('testuser'))

    mock_app.client.observations.search_user_paginated.assert_called_once_with(
        username='testuser',
        updated_since=None,
        id_above=42,
    )


# Tests for thumbnail precacheing feature
# ----------------------------------------


def test_get_obs_image_urls__obs_photos(controller):
    """Returns medium URL for default photo and square URLs for all obs photos."""
    photo1 = Photo(id=10, url=THUMB_URL)
    photo2 = Photo(id=20, url='https://static.inaturalist.org/photos/20/square.jpg')
    obs = _make_obs(photos=[photo1, photo2])

    urls = controller._get_obs_image_urls(obs)

    assert photo1.url_size('medium') in urls
    assert photo1.url_size('square') in urls
    assert photo2.url_size('square') in urls


def test_get_obs_image_urls__taxon_photos(controller):
    """Returns medium URL for taxon default photo and square URLs for taxon grid photos."""
    taxon_photo1 = Photo(id=101, url='https://static.inaturalist.org/photos/101/square.jpg')
    taxon_photo2 = Photo(id=102, url='https://static.inaturalist.org/photos/102/square.jpg')
    taxon = _make_taxon(taxon_photos=[taxon_photo1, taxon_photo2])
    obs = _make_obs(taxon=taxon)

    urls = controller._get_obs_image_urls(obs)

    assert obs.taxon.default_photo.url_size('medium') in urls
    assert taxon_photo1.url_size('square') in urls
    assert taxon_photo2.url_size('square') in urls


def test_get_obs_image_urls__no_photos(controller):
    """Returns empty list when observation has no photos."""
    obs = _make_obs(photos=[])

    assert controller._get_obs_image_urls(obs) == []


def test_precache_thumbnails__calls_precache_with_urls(controller, mock_app):
    """_precache_thumbnails (DB path) collects URLs and calls precache_image once per URL."""
    obs = _make_obs(id=1)
    mock_app.client.observations.search_user_db_paginated.return_value = [[obs]]

    list(controller._precache_thumbnails())

    expected = [[url] for url in controller._get_obs_image_urls(obs)]
    assert [c.args[0] for c in mock_app.img_fetcher.precache_image.call_args_list] == expected


def test_precache_thumbnails__pagination(controller, mock_app):
    """_precache_thumbnails (DB path) yields one URL at a time across all DB pages, so
    cancellation can be checked between images
    """
    obs_page1 = [_make_obs(id=i) for i in range(1, 4)]
    obs_page2 = [_make_obs(id=i) for i in range(4, 7)]
    mock_app.client.observations.search_user_db_paginated.return_value = [obs_page1, obs_page2]

    pages = list(controller._precache_thumbnails())

    expected = [
        [url] for obs in obs_page1 + obs_page2 for url in controller._get_obs_image_urls(obs)
    ]
    assert pages == expected
    assert [c.args[0] for c in mock_app.img_fetcher.precache_image.call_args_list] == expected


def test_start_precache_thumbnails__schedules_worker(controller, mock_app):
    """_start_precache_thumbnails schedules low-priority work on the background pool, one
    image at a time
    """
    observations = [_make_obs(id=i) for i in range(3)]
    mock_app.threadpool.schedule_paginator.reset_mock()

    controller._start_precache_thumbnails(observations)

    url_lists = [controller._get_obs_image_urls(obs) for obs in observations]
    mock_app.threadpool.schedule_paginator.assert_called_once_with(
        controller._precache_urls,
        priority=Priority.LOW,
        group=PRECACHE_GROUP,
        pool='background',
        url_lists=url_lists,
    )
    pages = list(controller._precache_urls(url_lists))
    assert pages == [[url] for urls in url_lists for url in urls]


def test_cancel_precache(controller, mock_app):
    controller.cancel_precache()
    mock_app.threadpool.cancel.assert_called_once_with(PRECACHE_GROUP)


def test_start_precache_thumbnails__skips_when_no_urls(controller, mock_app):
    """_start_precache_thumbnails skips scheduling when observations have no photos."""
    mock_app.threadpool.schedule_paginator.reset_mock()

    controller._start_precache_thumbnails([_make_obs(photos=[], id=1)])

    mock_app.threadpool.schedule_paginator.assert_not_called()


@pytest.mark.parametrize('enabled, should_schedule', [(True, True), (False, False)])
def test_on_sync_page_received__precache_setting(controller, mock_app, enabled, should_schedule):
    """on_sync_page_received schedules per-page precache only when setting is enabled."""
    mock_app.settings.precache_thumbnails = enabled
    mock_app.threadpool.schedule_paginator.reset_mock()
    observations = [_make_obs(id=i) for i in range(3)]

    controller.on_sync_page_received(SyncPage(observations, len(observations)))

    precache_calls = [
        c
        for c in mock_app.threadpool.schedule_paginator.call_args_list
        if c.args[0] == controller._precache_urls
    ]
    assert len(precache_calls) == (1 if should_schedule else 0)


def test_precache_thumbnails__in_progress(controller, mock_app):
    """_start_precache_thumbnails skips if precache is already in progress."""
    controller._precache_in_progress = True
    mock_app.threadpool.schedule_paginator.reset_mock()

    controller._start_precache_all_thumbnails()
    mock_app.threadpool.schedule_paginator.assert_not_called()

    controller._on_precache_finished()
    assert controller._precache_in_progress is False


def test_scheduling__precache_in_background_and_sync_in_foreground(controller, mock_app):
    """Thumbnail pre-caching runs on the background pool. Sync stays on the interactive pool, but
    fetches each page in a separate task so it doesn't hold up other interactive work.
    """
    mock_app.threadpool.schedule_paginator.reset_mock()
    controller._sync_in_progress = False

    controller._start_precache_all_thumbnails()
    controller.start_background_sync()

    precache_call, sync_call = mock_app.threadpool.schedule_paginator.call_args_list
    assert precache_call.args[0] == controller._precache_thumbnails
    assert precache_call.kwargs['pool'] == 'background'
    assert precache_call.kwargs['group'] == PRECACHE_GROUP
    assert sync_call.args[0] == controller._sync_observations
    assert 'pool' not in sync_call.kwargs
    assert sync_call.kwargs['yield_between_pages'] is True
    assert sync_call.kwargs['priority'] == Priority.NORMAL


def test_start_precache_when_ready__no_sync(controller, mock_app):
    """When no sync is in progress, calls _start_precache_all_thumbnails immediately."""
    controller._sync_in_progress = False
    mock_app.threadpool.schedule_paginator.reset_mock()

    controller.start_precache_when_ready()

    mock_app.threadpool.schedule_paginator.assert_called_once()


def test_start_precache_when_ready__during_sync(controller, mock_app):
    """When sync is in progress, defers precache until a sync succeeds."""
    controller._sync_in_progress = True
    mock_app.threadpool.schedule_paginator.reset_mock()

    controller.start_precache_when_ready()
    controller.start_precache_when_ready()

    # Not called yet — sync still in progress
    mock_app.threadpool.schedule_paginator.assert_not_called()

    # Still deferred after a sync that failed or was cancelled
    controller.on_sync_complete_common()
    mock_app.threadpool.schedule_paginator.assert_not_called()

    # Started once after a successful sync, but not after later ones
    for _ in range(2):
        controller.on_sync_complete_success()
        controller.on_sync_complete_common()
    mock_app.threadpool.schedule_paginator.assert_called_once()


# --- Stale DB reads and sync completion ---


def _db_reads(controller, mock_app) -> list[dict]:
    """Get kwargs for each scheduled DB page read"""
    return [
        c.kwargs
        for c in mock_app.threadpool.schedule.call_args_list
        if c.args and c.args[0] == controller._get_db_page
    ]


def _page_result(page: int, generation: int, n_obs: int = 3, total: int = 150) -> DbPageResult:
    observations = [_make_obs(id=page * 100 + i) for i in range(n_obs)]
    return DbPageResult(
        observations,
        total_results=total if n_obs else 0,
        is_empty=not n_obs,
        page=page,
        generation=generation,
    )


def _displayed_ids(controller) -> list[int]:
    """Get IDs of displayed observation cards"""
    return controller.user_observations.model().ids


@pytest.fixture
def warm_controller(controller, mock_app):
    """Controller with page 1 loaded from the DB, and 3 pages available"""
    controller.on_db_page_loaded(_page_result(1, controller._cache_generation))
    mock_app.threadpool.schedule.reset_mock()
    return controller


def test_db_pages__out_of_order(warm_controller, mock_app):
    """If reads for pages 2 and 3 finish in reverse order, page 3 stays displayed, and both
    pages are cached
    """
    controller = warm_controller
    controller.next_page()
    controller.next_page()
    reads = _db_reads(controller, mock_app)
    assert [r['page'] for r in reads] == [2, 3]

    controller.on_db_page_loaded(_page_result(3, reads[1]['generation']))
    controller.on_db_page_loaded(_page_result(2, reads[0]['generation']))

    assert controller.page == 3
    assert _displayed_ids(controller) == [300, 301, 302]
    assert controller._page_cache[2][0].id == 200
    assert controller._page_cache[3][0].id == 300
    assert controller.page_label.text() == 'Page 3 / 3'


def test_db_pages__stale_generation_after_refresh(warm_controller, mock_app):
    """An empty read from before a refresh, delivered last, doesn't change any state"""
    controller = warm_controller
    controller._sync_in_progress = False
    stale_generation = controller._cache_generation
    controller.refresh()
    fresh_read = _db_reads(controller, mock_app)[-1]
    assert fresh_read['generation'] != stale_generation
    controller.on_db_page_loaded(_page_result(1, fresh_read['generation']))
    title = controller.user_obs_group_box.box.title()
    cache = dict(controller._page_cache)

    controller.on_db_page_loaded(_page_result(1, stale_generation, n_obs=0))

    assert _displayed_ids(controller) == [100, 101, 102]
    assert controller._page_cache == cache
    assert controller.user_obs_group_box.box.title() == title
    assert controller.total_results == 150
    assert controller._is_cold_start is False
    assert controller.loaded_pages == 3
    assert controller.next_button.isEnabled()


@pytest.mark.parametrize('pre_sync_read_done', [True, False], ids=['cached_empty', 'pending'])
def test_cold_start__first_sync_page_bypasses_empty_read(controller, mock_app, pre_sync_read_done):
    """On cold start, the first sync page triggers a fresh read, bypassing a cached empty page or
    an empty read that's still in progress
    """
    controller.load_observations_from_db()
    pre_sync_read = _db_reads(controller, mock_app)[-1]
    if pre_sync_read_done:
        controller.on_db_page_loaded(_page_result(1, pre_sync_read['generation'], n_obs=0))
        assert controller._is_cold_start is True

    controller.on_sync_page_received(SyncPage([_make_obs(id=i) for i in range(3)], 3))
    reads = _db_reads(controller, mock_app)
    assert len(reads) == 2
    fresh_read = reads[-1]
    assert fresh_read['generation'] != pre_sync_read['generation']

    # A late pre-sync read is ignored, and the fresh read is displayed
    if not pre_sync_read_done:
        controller.on_db_page_loaded(_page_result(1, pre_sync_read['generation'], n_obs=0))
    controller.on_db_page_loaded(_page_result(1, fresh_read['generation']))
    assert _displayed_ids(controller) == [100, 101, 102]
    assert controller._is_cold_start is False


def test_sync_navigation_uses_saved_count(
    controller: ObservationController, mock_app: MagicMock
) -> None:
    """The welcome dialog knows the API total before most observations are available."""
    controller.total_results = 1200
    controller.start_background_sync()
    client = mock_app.client.observations
    client.search_user_paginated.return_value = [[_make_obs(id=i)] for i in (1, 2, 3)]
    client.count_db.side_effect = [200, 200, 400]
    pages = controller._sync_observations('testuser')
    controller.on_sync_page_received(next(pages))
    controller.on_db_page_loaded(_page_result(1, controller._cache_generation, 50, 200))
    assert controller.total_pages == 24
    for page in range(2, 5):
        controller.next_page()
        controller.on_db_page_loaded(_page_result(page, controller._cache_generation, 50, 200))

    # Updating existing observations doesn't unlock another display page.
    controller.on_sync_page_received(next(pages))
    assert not controller.next_button.isEnabled()
    controller.next_page()
    assert controller.page == 4
    controller.on_sync_page_received(next(pages))
    assert controller.next_button.isEnabled()
    controller.next_page()
    assert controller.page == 5
    assert controller.loaded_pages == 8


@pytest.mark.parametrize('read_finished', [True, False])
def test_sync_refills_partial_page(
    controller: ObservationController, mock_app: MagicMock, read_finished: bool
) -> None:
    """A partial last page is replaced even if its old DB read completes late."""
    controller.start_background_sync()
    controller.on_db_page_loaded(_page_result(1, controller._cache_generation, 50, 51))
    controller.next_page()
    old = _page_result(2, controller._cache_generation, 1, 51)
    if read_finished:
        controller.on_db_page_loaded(old)
    mock_app.threadpool.schedule.reset_mock()
    controller.on_sync_page_received(SyncPage([_make_obs(id=999)], 52))
    (read,) = _db_reads(controller, mock_app)
    assert read['page'] == 2
    controller.on_db_page_loaded(_page_result(2, read['generation'], 2, 52))
    if not read_finished:
        controller.on_db_page_loaded(old)
    assert _displayed_ids(controller) == [200, 201]


def _start_sync(controller, mock_app):
    """Start a sync and return its signals, which are emitted in worker order by the test"""
    mock_app._futures.clear()
    controller.start_background_sync()
    return mock_app._futures[-1]


@pytest.mark.parametrize('n_obs', [0, 3], ids=['empty_db', 'cached_observations'])
def test_sync__failure_before_db_read(
    controller: ObservationController, mock_app: MagicMock, n_obs: int
) -> None:
    """An offline startup still displays cached observations and keeps the sync error."""
    on_message = MagicMock()
    controller.on_message.connect(on_message)
    controller.load_observations_from_db()
    read = mock_app._futures[-1]
    sync = _start_sync(controller, mock_app)
    sync.on_error.emit(RuntimeError('offline'))
    sync.on_finished.emit()

    read.on_result.emit(_page_result(1, read.kwargs['generation'], n_obs=n_obs))

    assert _displayed_ids(controller) == [100 + i for i in range(n_obs)]
    assert 'loading...' not in controller.user_obs_group_box.box.title()
    on_message.assert_called_with('Observation sync failed: offline')
    mock_app.state.set_obs_checkpoint.assert_not_called()


@pytest.mark.parametrize('warm_cache', [True, False], ids=['warm_cache', 'cache_miss'])
def test_sync__success_signal_sequence(controller, mock_app, warm_cache):
    """With the actual worker signal order (on_complete, then on_finished), a successful sync
    does exactly one fresh read afterward, and its result is accepted
    """
    if warm_cache:
        controller.on_db_page_loaded(_page_result(1, controller._cache_generation))
    mock_app.state.sync_resume_id = None
    signals = _start_sync(controller, mock_app)
    signals.on_result.emit(SyncPage([_make_obs(id=999)], 151))
    assert mock_app.state.sync_resume_id == 999
    mock_app.threadpool.schedule.reset_mock()
    on_sync_finished = MagicMock()
    controller.on_sync_finished.connect(on_sync_finished)

    signals.on_complete.emit()
    signals.on_finished.emit()

    reads = _db_reads(controller, mock_app)
    assert len(reads) == 1
    assert reads[0]['generation'] == controller._cache_generation
    controller.on_db_page_loaded(_page_result(1, reads[0]['generation']))
    assert _displayed_ids(controller) == [100, 101, 102]
    assert controller._page_cache[1][0].id == 100
    assert mock_app.state.sync_resume_id is None
    mock_app.state.set_obs_checkpoint.assert_called_once()
    on_sync_finished.assert_called_once_with(True)
    assert controller._sync_in_progress is False


@pytest.mark.parametrize('error', [True, False], ids=['error', 'cancelled'])
def test_sync__error_or_cancelled(controller, mock_app, error):
    """A failed or cancelled sync keeps the resume ID and checkpoint, and doesn't reload"""
    signals = _start_sync(controller, mock_app)
    signals.on_result.emit(SyncPage([_make_obs(id=999)], 151))
    mock_app.threadpool.schedule.reset_mock()
    on_sync_finished = MagicMock()
    controller.on_sync_finished.connect(on_sync_finished)
    on_message = MagicMock()
    controller.on_message.connect(on_message)

    if error:
        signals.on_error.emit(RuntimeError('network down'))
    signals.on_finished.emit()

    assert mock_app.state.sync_resume_id == 999
    mock_app.state.set_obs_checkpoint.assert_not_called()
    assert _db_reads(controller, mock_app) == []
    on_sync_finished.assert_called_once_with(False)
    assert controller._sync_in_progress is False
    if error:
        on_message.assert_any_call('Observation sync failed: network down')


@pytest.mark.parametrize('error', [True, False], ids=['error', 'cancelled'])
def test_sync__error_or_cancelled__keeps_pending_read(warm_controller, mock_app, error):
    """A DB read that's still in progress when a sync fails or is cancelled is still displayed,
    since nothing else will reload the page
    """
    controller = warm_controller
    signals = _start_sync(controller, mock_app)
    signals.on_result.emit(SyncPage([_make_obs(id=999)], 151))
    mock_app.threadpool.schedule.reset_mock()
    controller.next_page()
    pending_read = _db_reads(controller, mock_app)[-1]

    if error:
        signals.on_error.emit(RuntimeError('network down'))
    signals.on_finished.emit()
    controller.on_db_page_loaded(_page_result(2, pending_read['generation']))

    assert _displayed_ids(controller) == [200, 201, 202]
    assert controller.page_label.text() == 'Page 2 / 3'


# --- Stale observation lookups ---


def _lookup_signals(mock_app: MagicMock) -> list[ScheduledTask]:
    return [task for task in mock_app._futures if task.priority == Priority.HIGH]


def test_display_observation_by_id__out_of_order(controller, mock_app):
    """If lookups for A and B finish in reverse order, B stays displayed"""
    mock_app._futures.clear()
    mock_app.threadpool.schedule.reset_mock()
    controller.display_observation_by_id(1)
    controller.display_observation_by_id(2)
    lookup_a, lookup_b = _lookup_signals(mock_app)

    lookup_b.on_result.emit(_make_obs(id=2))
    lookup_a.on_result.emit(_make_obs(id=1))

    assert controller.displayed_observation.id == 2


def test_display_observation_by_id__reselect_displayed(controller, mock_app):
    """Showing B, selecting A, then B again: A's late result doesn't replace B"""
    controller.display_observation(_make_obs(id=2))
    mock_app._futures.clear()
    mock_app.threadpool.schedule.reset_mock()
    controller.display_observation_by_id(1)
    controller.display_observation_by_id(2)
    (lookup_a,) = _lookup_signals(mock_app)

    lookup_a.on_result.emit(_make_obs(id=1))

    assert controller.displayed_observation.id == 2


def test_display_observation__supersedes_lookup(controller, mock_app):
    """A direct display (e.g. from another tab) supersedes a pending lookup"""
    mock_app._futures.clear()
    mock_app.threadpool.schedule.reset_mock()
    controller.display_observation_by_id(1)
    (lookup_a,) = _lookup_signals(mock_app)
    controller.display_observation(_make_obs(id=3))

    lookup_a.on_result.emit(_make_obs(id=1))

    assert controller.displayed_observation.id == 3


@pytest.mark.parametrize('superseded', [False, True])
@pytest.mark.parametrize(
    'signal, value, message',
    [
        ('on_result', None, 'Observation 1 not found'),
        ('on_error', OSError('offline'), 'Failed to load Observation 1'),
    ],
    ids=['not_found', 'error'],
)
def test_display_observation_by_id__failed(
    controller, mock_app, signal, value, message, superseded
):
    """Show a message if a record doesn't exist or can't be loaded, unless the lookup was superseded"""
    mock_app._futures.clear()
    controller.display_observation_by_id(1)
    lookup = mock_app._futures[-1]
    if superseded:
        controller.display_observation_by_id(2)
    on_message = MagicMock()
    controller.on_message.connect(on_message)

    getattr(lookup, signal).emit(value)

    if superseded:
        on_message.assert_not_called()
    else:
        on_message.assert_called_once_with(message)
    assert controller.displayed_observation is None

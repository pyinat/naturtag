import math
from collections import OrderedDict
from itertools import chain
from logging import getLogger
from typing import Iterable, Iterator

from attr import define
from pyinaturalist import Observation, Taxon
from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import QLabel, QPushButton

from naturtag.constants import (
    DEFAULT_DISPLAY_PAGE_SIZE,
    N_DISPLAY_TAXON_THUMBNAILS,
    PAGE_CACHE_MAX,
    Priority,
)
from naturtag.controllers import BaseController, ObservationInfoSection
from naturtag.utils.tasks import RequestTracker
from naturtag.widgets import HorizontalLayout, ObservationList
from naturtag.widgets.style import fa_icon

logger = getLogger(__name__)

PRECACHE_GROUP = 'precache'  #: Thread pool group for thumbnail pre-caching


@define
class SyncPage:
    """An API page and the local observation count after saving it."""

    observations: list[Observation]
    local_count: int

    def __len__(self) -> int:
        return len(self.observations)


@define
class DbPageResult:
    """Container to pass results from a worker thread to UI thread"""

    observations: list[Observation]
    total_results: int
    is_empty: bool
    page: int = 1
    generation: int = 0  #: Page cache generation when the read was requested


class ObservationController(BaseController):
    on_view_taxon = Signal(Taxon)  #: Request to switch to taxon tab
    on_sync_progress = Signal(int, int)  #: (loaded_count, total_count) as pages arrive
    on_sync_finished = Signal(bool)  #: The background sync has stopped; True if it succeeded

    def __init__(self):
        super().__init__()
        self.root = HorizontalLayout(self)
        self.displayed_observation: Observation = None

        # Search inputs
        # self.search = ObservationSearch(self.app.settings)
        # self.search.autocomplete.on_select.connect(self.select_taxon)
        # self.search.on_results.connect(self.set_search_results)
        # self.on_select.connect(self.search.set_taxon)
        # self.root.addLayout(self.search)

        # Pagination
        self.page = 1
        self._displayed_page: int | None = None
        self.total_pages = 0
        self.total_results = 0
        self.loaded_pages = 0
        self.loaded_obs = 0  # running count of observations received from API during sync
        self._page_cache: OrderedDict[int, list[Observation]] = OrderedDict()
        # Incremented whenever the page cache is invalidated, to reject DB reads requested earlier
        self._cache_generation = 0
        self._sync_in_progress: bool = False
        self._sync_succeeded: bool = False
        # A new request is started for each observation display request, to reject superseded
        # lookups
        self._observation_requests = RequestTracker(self)
        self._precache_in_progress: bool = False
        self._precache_pending: bool = False  #: Start pre-caching after the next successful sync

        # User observations
        self.user_observations = ObservationList()
        self.user_obs_group_box = self.add_group(
            'My Observations',
            self.root,
            min_width=500,
            max_width=800,
            policy_min_height=False,
        )
        self.user_obs_group_box.addWidget(self.user_observations)
        self.user_observations.on_select.connect(self.display_observation_by_id)

        # Pagination buttons + label
        button_layout = HorizontalLayout()
        self.user_obs_group_box.addLayout(button_layout)
        self.prev_button = QPushButton('Prev')
        self.prev_button.setIcon(fa_icon('ei.chevron-left'))
        self.prev_button.clicked.connect(self.prev_page)
        self.prev_button.setEnabled(False)
        button_layout.addWidget(self.prev_button)

        self.page_label = QLabel('Page 1  / ?')
        self.page_label.setAlignment(Qt.AlignCenter)
        button_layout.addWidget(self.page_label)

        self.next_button = QPushButton('Next')
        self.next_button.setIcon(fa_icon('ei.chevron-right'))
        self.next_button.clicked.connect(self.next_page)
        self.next_button.setEnabled(False)
        button_layout.addWidget(self.next_button)

        # Full observation info viewer
        self.obs_info = ObservationInfoSection()
        self.root.addWidget(self.obs_info)

        # Navigation keyboard shortcuts
        self.add_shortcut('Ctrl+Left', self.prev_page)
        self.add_shortcut('Ctrl+Right', self.next_page)

        # On startup: display from DB first, then sync in background
        self._is_cold_start = False
        QTimer.singleShot(1, self._startup)

    def _startup(self):
        """Two-phase startup: display cached DB data, then sync from API"""
        if not self.app.settings.username:
            logger.info('Unknown user; skipping observation load')
            return
        self.load_observations_from_db()
        self.start_background_sync()

    # Actions triggered directly by UI
    # ----------------------------------------

    def display_observation_by_id(self, observation_id: int):
        """Display full observation details"""
        # Supersede any pending lookups, even if this observation is already displayed
        self._observation_requests.new()
        if self.displayed_observation and self.displayed_observation.id == observation_id:
            return

        logger.info(f'Loading observation {observation_id}')
        self.lookup(
            lambda: self.app.client.observations(observation_id, taxonomy=True, ident_taxa=True),
            requests=self._observation_requests,
            on_result=self._apply_observation,
            description=f'Observation {observation_id}',
        )

    def load_observations_from_db(self):
        """Read the current page of observations from the local DB and display them"""
        cached = self._page_cache.get(self.page)
        if cached is not None:
            self._page_cache.move_to_end(self.page)
            self.display_user_observations(cached)
            return
        logger.debug(f'Loading observations from DB (page {self.page})')
        self.app.threadpool.schedule(
            self._get_db_page,
            priority=Priority.NORMAL,
            page=self.page,
            generation=self._cache_generation,
            on_result=self.on_db_page_loaded,
        )

    def _invalidate_page_cache(self):
        """Clear cached pages, and ignore any DB reads that are still in progress"""
        self._page_cache.clear()
        self._cache_generation += 1

    def start_background_sync(self):
        """Kick off a background worker to fetch all new/updated observations from the API.
        This requires a username; otherwise the API would return observations from all users.
        """
        username = self.app.settings.username
        if not username:
            logger.info('Unknown user; skipping observation sync')
            return
        self._sync_in_progress = True
        self._sync_succeeded = False
        self.app.state.begin_obs_sync(username)
        logger.info('Starting background observation sync')
        # Only one page is queued at a time, so this doesn't hold up other work
        self.app.threadpool.schedule_paginator(
            self._sync_observations,
            priority=Priority.NORMAL,
            total_results=self.total_results or None,
            yield_between_pages=True,
            username=username,
            on_result=self.on_sync_page_received,
            on_finished=self.on_sync_complete_common,
            on_complete=self.on_sync_complete_success,
            on_error=self.on_sync_error_received,
        )

    @property
    def sync_in_progress(self) -> bool:
        """Whether a background observation sync is running"""
        return self._sync_in_progress

    def next_page(self):
        if self.page < min(self.total_pages, self.loaded_pages):
            self.page += 1
            self.load_observations_from_db()

    def prev_page(self):
        if self.page > 1:
            self.page -= 1
            self.load_observations_from_db()

    def refresh(self):
        if self._sync_in_progress:
            self.info('Refresh already in progress')
            return
        if not self.app.settings.username:
            self.info('Set your iNaturalist username in Settings to load observations')
            return
        self.page = 1
        self._displayed_page = None
        self.loaded_pages = 0
        self.loaded_obs = 0
        if self.app.state.sync_username != self.app.settings.username:
            self.total_results = 0
        self._invalidate_page_cache()
        self.app.state.sync_resume_id = None
        self.load_observations_from_db()
        self.start_background_sync()

    def _start_precache_thumbnails(self, observations: list[Observation]):
        """Schedule thumbnail pre-caching for a single sync page on the background pool"""
        url_lists = [urls for obs in observations if (urls := self._get_obs_image_urls(obs))]
        if not url_lists:
            return
        self.app.threadpool.schedule_paginator(
            self._precache_urls,
            priority=Priority.LOW,
            group=PRECACHE_GROUP,
            pool='background',
            url_lists=url_lists,
        )

    def _start_precache_all_thumbnails(self):
        """Start background pre-caching of all observation thumbnails.
        Used to backfill previously downloaded observations, after selecting the option for the
        first time.
        """
        if self._precache_in_progress:
            logger.debug('Thumbnail pre-cache already in progress; skipping')
            return
        self._precache_in_progress = True
        logger.info('Starting thumbnail pre-cache for all observations')
        self.app.threadpool.schedule_paginator(
            self._precache_thumbnails,
            priority=Priority.LOW,
            group=PRECACHE_GROUP,
            pool='background',
            on_finished=self._on_precache_finished,
        )

    def cancel_precache(self):
        """Stop thumbnail pre-caching. Queued pages are dropped, and running ones stop after the
        current image.
        """
        self.app.threadpool.cancel(PRECACHE_GROUP)

    def start_precache_when_ready(self):
        """Start thumbnail pre-caching, or defer until a sync succeeds if one is in progress."""
        if self._sync_in_progress:
            logger.debug('Sync in progress; deferring thumbnail pre-cache until sync completes')
            self._precache_pending = True
        else:
            self._start_precache_all_thumbnails()

    # UI helper functions (slots triggered in main thread after workers complete)
    # ----------------------------------------

    @Slot(Observation)
    def display_observation(self, observation: Observation):
        """Display full details for a single observation, superseding any pending lookups"""
        self._observation_requests.new()
        self._apply_observation(observation)

    def _apply_observation(self, observation: Observation):
        self.displayed_observation = observation
        self.obs_info.load(observation)
        logger.debug(f'Loaded observation {observation.id}')

    @Slot(list)
    def display_user_observations(self, observations: list[Observation]):
        """Display a page of observations"""
        self._displayed_page = self.page
        self.user_observations.set_items(observations)
        self.update_pagination_buttons()
        if self.total_results:
            self.user_obs_group_box.set_title(f'My Observations ({self.total_results})')

    @Slot(object)
    def on_db_page_loaded(self, result: DbPageResult):
        """Handle DB page result on the main thread"""
        # Ignore reads requested before the cache was invalidated
        if result.generation != self._cache_generation:
            logger.debug(f'Ignoring stale DB read for page {result.page}')
            return

        self._page_cache[result.page] = result.observations
        self._page_cache.move_to_end(result.page)
        if len(self._page_cache) > PAGE_CACHE_MAX:
            self._page_cache.popitem(last=False)
        self._update_page_counts(result.total_results)

        if result.is_empty:
            self._is_cold_start = True
            title = 'My Observations (loading...)' if self._sync_in_progress else 'My Observations'
            self.user_obs_group_box.set_title(title)
        else:
            self._is_cold_start = False

        # The user may have navigated to a different page in the meantime
        if result.page == self.page:
            self.display_user_observations(result.observations)
        else:
            self.update_pagination_buttons()

    @Slot(object)
    def on_sync_page_received(self, result: SyncPage) -> None:
        """Called each time the background sync saves a page to the DB"""
        observations = result.observations
        logger.debug(f'Sync page received ({len(observations)} observations)')
        self._update_page_counts(result.local_count)
        if observations:
            max_id = max(obs.id for obs in observations)
            self.app.state.sync_resume_id = max_id
            self.app.state_saver.save()
        self.loaded_obs += len(observations)
        self.update_pagination_buttons()
        self.on_sync_progress.emit(min(self.loaded_obs, self.total_results), self.total_results)
        if observations and self.app.settings.precache_thumbnails:
            self._start_precache_thumbnails(observations)

        # New observations can shift page boundaries. Discard cached and in-flight reads,
        # but keep a full page on screen until navigation or the end of the sync.
        if observations:
            self._invalidate_page_cache()
            if (
                self._displayed_page != self.page
                or self.user_observations.model().rowCount() < DEFAULT_DISPLAY_PAGE_SIZE
            ):
                self.load_observations_from_db()

    def _update_page_counts(self, local_count: int) -> None:
        """Keep the API total during download and gate navigation on locally available pages."""
        self.total_results = (
            max(self.total_results, local_count) if self._sync_in_progress else local_count
        )
        self.total_pages = math.ceil(self.total_results / DEFAULT_DISPLAY_PAGE_SIZE)
        self.loaded_pages = math.ceil(local_count / DEFAULT_DISPLAY_PAGE_SIZE)

    @Slot(Exception)
    def on_sync_error_received(self, exc: Exception):
        """Called when the background sync fails. This is emitted before
        :py:meth:`on_sync_complete_common`, which does the remaining work.
        """
        logger.warning('Background observation sync failed:', exc_info=exc)
        self.info(f'Observation sync failed: {exc}')

    @Slot()
    def on_sync_complete_success(self):
        """Called when all sync pages were received successfully. This is emitted before
        :py:meth:`on_sync_complete_common`, which does the remaining work.
        """
        self._sync_succeeded = True

    @Slot()
    def on_sync_complete_common(self):
        """Called when the background sync finishes, whether or not it succeeded or was
        cancelled. On success, also update the sync checkpoint and reload the current page.
        Otherwise, keep the resume ID and checkpoint so the next sync can resume.
        """
        self._sync_in_progress = False
        if not self._sync_succeeded:
            # A partial sync can change cached pages, but pending reads have no replacement.
            self._page_cache.clear()
            if self._is_cold_start:
                self.user_obs_group_box.set_title('My Observations')
            logger.info('Background observation sync stopped before completion')
            self.on_sync_finished.emit(False)
            return

        logger.info('Background observation sync complete')
        self._invalidate_page_cache()
        self.app.state.sync_resume_id = None
        self.app.state.set_obs_checkpoint()
        self.app.state_saver.save()
        self.load_observations_from_db()
        self.on_sync_finished.emit(True)
        if self._precache_pending:
            self._precache_pending = False
            self._start_precache_all_thumbnails()

    @Slot()
    def _on_precache_finished(self):
        """Handle completion of thumbnail pre-caching"""
        self._precache_in_progress = False
        logger.info('Thumbnail pre-cache complete')

    def update_pagination_buttons(self):
        """Update pagination buttons, gating 'next' on pages that have been loaded"""
        self.prev_button.setEnabled(self.page > 1)
        self.next_button.setEnabled(self.page < min(self.total_pages, self.loaded_pages))
        self.page_label.setText(f'Page {self.page} / {self.total_pages}')

    # I/O bound functions run from worker threads
    # ----------------------------------------

    # TODO: Handle casual_observations setting?
    def _get_db_page(self, page: int, generation: int) -> DbPageResult:
        """Read a single page of observations from the local DB"""
        username = self.app.settings.username
        total_results = self.app.client.observations.count_db(username)
        if total_results == 0:
            return DbPageResult(
                [], total_results=0, is_empty=True, page=page, generation=generation
            )
        obs = self.app.client.observations.search_user_db(
            username=username,
            page=page,
        )
        return DbPageResult(
            obs, total_results=total_results, is_empty=False, page=page, generation=generation
        )

    def _sync_observations(self, username: str) -> Iterator[SyncPage]:
        """Fetch all new/updated observations from the API, yielding one page at a time"""
        observations = self.app.client.observations
        for page in observations.search_user_paginated(
            username=username,
            updated_since=self.app.state.last_obs_check,
            id_above=self.app.state.sync_resume_id,
        ):
            yield SyncPage(page, observations.count_db(username))

    def _get_obs_image_urls(self, obs: Observation) -> list[str]:
        """Return all thumbnail URLs to precache for a single observation.

        Includes the observation default photo at medium size, all observation photos at square
        size, the taxon default photo at medium size, and taxon grid photos at square size.
        """
        urls = []
        if obs.photos:
            urls.append(obs.default_photo.url_size('medium'))
            for photo in obs.photos:
                urls.append(photo.url_size('square'))
        if obs.taxon and obs.taxon.taxon_photos:
            urls.append(obs.taxon.default_photo.url_size('medium'))
            for photo in obs.taxon.taxon_photos[: N_DISPLAY_TAXON_THUMBNAILS + 1]:
                urls.append(photo.url_size('square'))
        return urls

    def _precache_thumbnails(self):
        """Fetch and cache thumbnails for all observations in the DB"""
        username = self.app.settings.username
        for obs_page in self.app.client.observations.search_user_db_paginated(username=username):
            yield from self._precache_urls(self._get_obs_image_urls(obs) for obs in obs_page)

    def _precache_urls(self, url_lists: Iterable[list[str]]) -> Iterator[list[str]]:
        """Fetch and cache thumbnails for each observation's image URLs.

        Yields each URL after it's cached, as a single-item page. This allows the PaginatedWorker
        to check for cancellation between (rate-limited) images, for a quick shutdown.
        """
        for url in chain.from_iterable(url_lists):
            self.app.img_fetcher.precache_image([url])
            yield [url]

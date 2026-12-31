import copy
from collections import deque
from functools import partial
from logging import getLogger
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional

from attr import field, frozen
from pyinaturalist import Observation, Taxon
from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import QApplication, QGroupBox, QLabel, QSizePolicy

from naturtag.controllers import BaseController, ImageGallery, get_app
from naturtag.controllers.image_gallery import MetadataOperation, MetadataState
from naturtag.metadata import (
    DerivedMetadata,
    ObservationSource,
    SourceLookup,
    refresh_metadata_tags,
    tag_images,
)
from naturtag.utils import get_ids_from_url
from naturtag.utils.tasks import RequestTracker
from naturtag.widgets import (
    HorizontalLayout,
    IdInput,
    InfoCardList,
    ObservationList,
    TaxonList,
    VerticalLayout,
)
from naturtag.widgets.images import FAIcon

if TYPE_CHECKING:
    from naturtag.storage import Settings

logger = getLogger(__name__)

MAX_FAILED_NAMES = 3  #: Number of failed file names to list in a write failure message


class ImageController(BaseController):
    """Controller for selecting and tagging local image files"""

    on_selection_changed = Signal(
        object
    )  #: frozenset of pending icon keys when selected, or empty frozenset when cleared
    on_view_taxon_id = Signal(int)  #: Request to switch to taxon tab
    on_view_observation_id = Signal(int)  #: Request to switch to observation tab

    def __init__(self):
        super().__init__()
        photo_layout = VerticalLayout(self)
        top_section_layout = HorizontalLayout()
        top_section_layout.setAlignment(Qt.AlignLeft)
        photo_layout.addLayout(top_section_layout)
        self.selected_taxon_id: Optional[int] = None
        self.selected_observation_id: Optional[int] = None
        self.selected_observation: Optional[Observation] = None
        # A new request is started for each metadata source request (taxon or observation, lookup
        # or direct selection) and when clearing, so a late lookup can't replace a newer selection
        self._selection_requests = RequestTracker(self)

        # Selected taxon/observation info
        group_box = QGroupBox('Metadata source')
        group_box.setFixedHeight(150)
        group_box.setMinimumWidth(400)
        group_box.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Minimum)
        top_section_layout.addWidget(group_box)
        self.data_source_card = HorizontalLayout(group_box)
        self.data_source_card.setAlignment(Qt.AlignLeft)

        # Help text
        help_msg = QLabel(
            'Select a source of metadata to tag photos with.\n'
            'Browse the Species or Observations tabs,\n'
            'paste an iNaturalist URL, or enter an ID to the right.'
        )
        self.data_source_card.addWidget(FAIcon('ei.info-circle'))
        self.data_source_card.addWidget(help_msg)

        # Input group
        group_box = QGroupBox('Quick entry')
        group_box.setFixedHeight(150)
        group_box.setFixedWidth(200)
        top_section_layout.addWidget(group_box)

        # Input fields
        inputs_layout = VerticalLayout(group_box)
        self.input_taxon_id = IdInput()
        self.input_taxon_id.on_select.connect(self.select_taxon_by_id)
        inputs_layout.addWidget(QLabel('Taxon ID:'))
        inputs_layout.addWidget(self.input_taxon_id)
        self.input_obs_id = IdInput()
        self.input_obs_id.on_select.connect(self.select_observation_by_id)
        inputs_layout.addWidget(QLabel('Observation ID:'))
        inputs_layout.addWidget(self.input_obs_id)

        # Image gallery
        self.gallery = ImageGallery()
        self.on_selection_changed.connect(self.gallery.model.set_pending)
        photo_layout.addWidget(self.gallery)
        # Keep writes ordered even if an image is removed and added again during a write.
        self._writes = MetadataWriteQueue(
            on_result=self._on_write_result, on_idle=self._on_writes_idle
        )
        #: Files that couldn't be written since the write queue was last idle
        self._write_failures: dict[Path, str] = {}

    def run(self):
        """Run image tagging for selected images and input"""
        image_paths = self.gallery.paths
        if not image_paths:
            self.info('Select images to tag')
            return

        obs_id, taxon_id = self.selected_observation_id, self.selected_taxon_id
        if not (obs_id or taxon_id):
            self.info('Select either an observation or an organism to tag images with')
            return
        # Images are rewritten in place, so tagging one while it's loading could break its thumbnail
        if self.gallery.is_loading:
            self.info('Images are still loading; run again after they finish')
            return

        selected_id = f'Observation ID: {obs_id}' if obs_id else f'Taxon ID: {taxon_id}'
        logger.info(f'Tagging {len(image_paths)} images with metadata for {selected_id}')

        # Images are tagged in separate tasks, but the observation and taxon are only looked up once
        lookup = SourceLookup(self.app.client)

        def tag_image(image_path: Path, raw_path: Optional[Path]) -> WriteResult:
            # Tag a paired RAW file in the same task, since it shares a sidecar with the image
            paths = [p for p in (image_path, raw_path) if p is not None]
            failures: dict[Path, str] = {}
            results = tag_images(
                paths,
                obs_id,
                taxon_id,
                client=lookup,
                settings=self.app.settings,
                failures=failures,
            )
            result = next((m for m in results if m.image_path == image_path), None)
            return WriteResult(MetadataState.from_metadata(result) if result else None, failures)

        def tag_kwargs(operation: MetadataOperation) -> dict[str, Any]:
            # Get the paired RAW file when the write starts, in case it was paired while queued
            return {
                'image_path': operation.path,
                'raw_path': self.gallery.get_raw_path(operation.path),
            }

        for image_path in image_paths:
            if operation := self.gallery.begin_operation(image_path, 'tag'):
                self._writes.add(operation, tag_image, tag_kwargs)
        self.info(f'Tagging {len(image_paths)} images with metadata for {selected_id}')

    def refresh(self):
        """Refresh metadata for any previously tagged images"""
        image_paths = self.gallery.paths
        if not image_paths:
            self.info('Select images to tag')
            return
        if self.gallery.is_loading:
            self.info('Images are still loading; refresh again after they finish')
            return

        self.info(f'Refreshing tags for {len(image_paths)} images')
        # Images with the same IDs share one lookup
        get_kwargs = partial(self._refresh_kwargs, SourceLookup(self.app.client))
        for image_path in image_paths:
            if self.gallery.get_metadata(image_path) is None:
                continue
            if operation := self.gallery.begin_operation(image_path, 'refresh'):
                self._writes.add(operation, refresh_metadata, get_kwargs)

    def _refresh_kwargs(
        self, lookup: SourceLookup, operation: MetadataOperation
    ) -> Optional[dict[str, Any]]:
        """Get arguments for a refresh when it starts, since a preceding tag may have changed the
        IDs to refresh while it waited. The refresh is skipped if the image has no metadata.
        """
        if (metadata := self.gallery.get_metadata(operation.path)) is None:
            return None
        return {
            'metadata': metadata,
            'client': lookup,
            'settings': self.app.settings,
            'raw_path': self.gallery.get_raw_path(operation.path),
        }

    @property
    def pending_writes(self) -> int:
        """Number of metadata writes (tag or refresh) that are queued or running"""
        return self._writes.pending_count

    def _on_write_result(self, operation: MetadataOperation, result: WriteResult):
        self._write_failures.update(result.failures)
        self.gallery.update_metadata(operation, result.state, result.failures)

    def _on_writes_idle(self):
        """After a batch of writes, show one message for any files that couldn't be written"""
        if not self._write_failures:
            return
        names = [path.name for path in self._write_failures]
        shown = ', '.join(names[:MAX_FAILED_NAMES])
        if len(names) > MAX_FAILED_NAMES:
            shown += f', and {len(names) - MAX_FAILED_NAMES} more'
        self.info(
            f"Couldn't write {len(names)} file(s): {shown}. "
            'Hover over the warning icons for details.'
        )
        self._write_failures.clear()

    def stop_writes(self):
        """Drop queued metadata writes and don't start any more (for example, before quitting)"""
        if dropped := self._writes.pending_count:
            logger.warning(f'Stopping {dropped} pending metadata writes')
        self._writes.stop()

    def clear(self):
        """Clear all images and input"""
        self._selection_requests.new()
        self.selected_taxon_id = None
        self.selected_observation_id = None
        self.selected_observation = None
        self.on_selection_changed.emit(frozenset())
        self.gallery.clear()
        self.input_obs_id.clear()
        self.input_taxon_id.clear()
        self.data_source_card.clear()
        self.info('Images cleared')

    def paste(self):
        """Paste either image paths or taxon/observation URLs"""
        text = QApplication.clipboard().text()
        logger.debug(f'Pasted: {text}')

        # Check for IDs if an iNat URL was pasted
        observation_id, taxon_id = get_ids_from_url(text)
        if observation_id:
            self.select_observation_by_id(observation_id)
        elif taxon_id:
            self.select_taxon_by_id(taxon_id)
        # If not an iNat URL, check for valid image paths
        else:
            self.gallery.load_images(text.splitlines())

    # Note: These methods duplicate "display_x_by_id" controller methods, but attempts at code reuse
    #   added too much spaghetti
    def select_taxon_by_id(self, taxon_id: int):
        """Load a taxon by ID (pasted or directly entered)"""
        self._selection_requests.new()
        if self.selected_taxon_id == taxon_id:
            return

        app = get_app()
        logger.info(f'Loading taxon {taxon_id}')
        self.lookup(
            lambda: app.client.taxa(taxon_id, locale=app.settings.locale),
            requests=self._selection_requests,
            on_result=self._apply_taxon,
            description=f'Taxon {taxon_id}',
        )

    def select_observation_by_id(self, observation_id: int):
        """Load an observation by ID (pasted or directly entered)"""
        self._selection_requests.new()
        if self.selected_observation_id == observation_id:
            return

        app = get_app()
        logger.info(f'Loading observation {observation_id}')
        self.lookup(
            lambda: app.client.observations(observation_id, taxonomy=True),
            requests=self._selection_requests,
            on_result=self._apply_observation,
            description=f'Observation {observation_id}',
        )

    def _add_source_card(self, card: InfoCardList, item: Taxon | Observation) -> InfoCardList:
        """Show the selected metadata source as a single, non-scrolling card"""
        card.set_items([item])
        card.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        card.setFixedHeight(card.model().card_height)
        card.setMinimumWidth(max(380, card.card_width(0)))
        self.data_source_card.addWidget(card)
        return card

    @property
    def has_selection(self) -> bool:
        return bool(self.selected_taxon_id or self.selected_observation_id)

    @Slot(Taxon)
    def select_taxon(self, taxon: Taxon):
        """Update metadata info from a taxon object, superseding any pending lookups"""
        self._selection_requests.new()
        self._apply_taxon(taxon)

    def _apply_taxon(self, taxon: Taxon):
        if self.selected_taxon_id == taxon.id:
            return

        self.selected_taxon_id = taxon.id
        self.selected_observation_id = None
        self.selected_observation = None
        self.input_obs_id.clear()
        self.input_taxon_id.clear()
        self.data_source_card.clear()

        card = self._add_source_card(TaxonList(self.app.state), taxon)
        card.on_select.connect(self.on_view_taxon_id)
        pending = {'taxon', 'tags'}
        if self.app.settings.sidecar:
            pending.add('sidecar')
        self.on_selection_changed.emit(frozenset(pending))

    @Slot(Observation)
    def select_observation(self, observation: Observation):
        """Update input info from an observation object, superseding any pending lookups"""
        self._selection_requests.new()
        self._apply_observation(observation)

    def _apply_observation(self, observation: Observation):
        if self.selected_observation_id == observation.id:
            return

        self.selected_taxon_id = None
        self.selected_observation_id = observation.id
        self.selected_observation = observation
        self.input_obs_id.clear()
        self.input_taxon_id.clear()
        self.data_source_card.clear()

        card = self._add_source_card(ObservationList(), observation)
        card.on_select.connect(self.on_view_observation_id)
        pending = {'taxon', 'observation', 'tags'}
        if observation.location:
            pending.add('geo')
        if self.app.settings.sidecar:
            pending.add('sidecar')
        self.on_selection_changed.emit(frozenset(pending))


def refresh_metadata(
    metadata: DerivedMetadata,
    client: ObservationSource,
    settings: 'Settings',
    raw_path: Optional[Path] = None,
) -> WriteResult:
    """Refresh tags for an image and its paired RAW file, if any (thread-safe). The displayed
    metadata isn't modified; a private copy is refreshed and returned.
    """
    failures: dict[Path, str] = {}
    refreshed = refresh_metadata_tags(
        copy.deepcopy(metadata), client, settings, raw_path=raw_path, failures=failures
    )
    return WriteResult(MetadataState.from_metadata(refreshed) if refreshed else None, failures)


@frozen
class WriteResult:
    """Result of a metadata write (tag or refresh) for a gallery row"""

    #: Updated metadata for the row's image, if it was written
    state: Optional[MetadataState] = None
    #: Files that couldn't be read or written, with an error message for each
    failures: dict[Path, str] = field(factory=dict)


@frozen
class QueuedWrite:
    """A metadata write waiting for its turn in a :py:class:`MetadataWriteQueue`"""

    operation: MetadataOperation
    callback: Callable[..., WriteResult]
    get_kwargs: Callable[[MetadataOperation], Optional[dict[str, Any]]]


class MetadataWriteQueue:
    """Runs metadata writes in a worker thread, in the order they were queued. Writes to a photo
    and any other files sharing its default XMP sidecar (like a RAW and JPEG pair) run one at a
    time; writes to unrelated files can run at the same time.

    Args:
        on_result: Called with each write's operation and its result
        on_idle: Called when the last queued write finishes, and no more are waiting
    """

    def __init__(
        self,
        on_result: Callable[[MetadataOperation, WriteResult], Any],
        on_idle: Optional[Callable[[], Any]] = None,
    ):
        self.on_result = on_result
        self.on_idle = on_idle
        self._queues: dict[Path, deque[QueuedWrite]] = {}
        self._stopped = False

    @property
    def pending_count(self) -> int:
        """Number of writes that are queued or running"""
        return sum(len(queue) for queue in self._queues.values())

    def stop(self) -> None:
        """Drop writes that are waiting for their turn, and don't start any more. Writes that were
        already scheduled are left to the thread pool, to finish or be cancelled.
        """
        self._stopped = True
        for queue in self._queues.values():
            while len(queue) > 1:
                queue.pop()

    def add(
        self,
        operation: MetadataOperation,
        callback: Callable[..., WriteResult],
        get_kwargs: Callable[[MetadataOperation], Optional[dict[str, Any]]],
    ) -> None:
        """Queue a metadata write

        Args:
            operation: Context for the write, from :py:meth:`.ImageGallery.begin_operation`
            callback: Function that writes metadata and returns the updated state
            get_kwargs: Called with the operation when the write starts, to get arguments for
                ``callback``. If it returns ``None``, the write is skipped.
        """
        if self._stopped:
            return
        key = operation.path.with_suffix('')
        queue = self._queues.setdefault(key, deque())
        queue.append(QueuedWrite(operation, callback, get_kwargs))
        if len(queue) == 1:
            self._start(key)

    def _start(self, key: Path) -> None:
        write = self._queues[key][0]
        if (kwargs := write.get_kwargs(write.operation)) is None:
            self._finish(key)
            return
        get_app().threadpool.schedule(
            write.callback,
            on_result=partial(self.on_result, write.operation),
            on_finished=partial(self._finish, key),
            **kwargs,
        )

    def _finish(self, key: Path) -> None:
        queue = self._queues[key]
        queue.popleft()
        if not queue:
            del self._queues[key]
        elif not self._stopped:
            self._start(key)
        if not self._queues and not self._stopped and self.on_idle:
            self.on_idle()

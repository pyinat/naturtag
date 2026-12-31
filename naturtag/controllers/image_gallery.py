# TODO: Placeholder "spinner" for loading images
import copy
import itertools
import re
import webbrowser
from dataclasses import dataclass, field
from functools import partial
from logging import getLogger
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Any, Callable, Iterable, Literal, Optional

from PySide6.QtCore import (
    QAbstractListModel,
    QEasingCurve,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    QUrl,
    QVariantAnimation,
    Signal,
    Slot,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QDesktopServices,
    QDropEvent,
    QFont,
    QHelpEvent,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QLabel,
    QListView,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolTip,
    QWidget,
)
from shiboken6 import isValid

from naturtag.constants import IMAGE_FILETYPES, RAW_FILETYPES, SIZE_DEFAULT, Dimensions, PathOrStr
from naturtag.controllers import BaseController
from naturtag.metadata import DerivedMetadata, refresh_metadata_tags
from naturtag.utils import generate_thumbnail, get_valid_image_paths
from naturtag.utils.tasks import task_group
from naturtag.widgets import ImageWindow, VerticalLayout
from naturtag.widgets.images import rounded_pixmap
from naturtag.widgets.item_views import ROOT_INDEX
from naturtag.widgets.style import RED, fa_icon, fa_pixmap

if TYPE_CHECKING:
    from naturtag.storage import Settings, iNatDbClient

logger = getLogger(__name__)

#: Metadata types shown as icons on each thumbnail, in display order, with their icons
METADATA_ICONS = {
    'taxon': 'mdi.bird',
    'observation': 'fa6s.binoculars',
    'geo': 'mdi.map-marker',
    'tags': 'fa6s.tags',
    'sidecar': 'mdi.xml',
}
PENDING_TOOLTIP = 'Pending tags: click Run (Ctrl+R) to apply'
PULSE_DURATION_MS = 1000

# Custom item data roles
PathRole = Qt.UserRole + 1  #: Image path
MetadataRole = Qt.UserRole + 2  #: DerivedMetadata, if loaded
FlagsRole = Qt.UserRole + 3  #: Available metadata types (frozenset of METADATA_ICONS keys)
ErrorRole = Qt.UserRole + 4  #: Error message, if the image couldn't be loaded
PendingRole = Qt.UserRole + 5  #: Pending metadata types not yet written to this image
PulseRole = Qt.UserRole + 6  #: Progress (0-1) of the 'updated' highlight, if active

# Thumbnail card layout
CELL_MARGIN = 6
LABEL_HEIGHT = 44
CARD_RADIUS = 6
META_ICON_SIZE = 20  #: Size of each metadata icon
META_ICON_SPACING = 6  #: Space between metadata icons
META_ICON_PADDING = 3  #: Padding around metadata icons, within their background

#: Type of metadata read or write for a gallery row
OperationKind = Literal['load', 'tag', 'refresh']


@dataclass(frozen=True)
class MetadataState:
    """Metadata for an image, plus values derived from it for display. These are computed in a
    worker thread, so painting and tooltips don't need to do any file I/O.
    """

    metadata: DerivedMetadata
    flags: frozenset[str]
    summary: str

    @classmethod
    def from_metadata(cls, metadata: DerivedMetadata) -> 'MetadataState':
        available = {
            'taxon': metadata.has_taxon,
            'observation': metadata.has_observation,
            'geo': metadata.has_coordinates,
            'tags': metadata.has_any_tags,
            'sidecar': metadata.has_sidecar,
        }
        return cls(
            metadata=metadata,
            flags=frozenset(k for k, v in available.items() if v),
            summary=metadata.summary,
        )


def load_thumbnail_meta(
    path: Path, size: Dimensions = SIZE_DEFAULT
) -> tuple[Optional[QImage], MetadataState, Optional[str]]:
    """Generate a thumbnail and read metadata for an image (thread-safe)

    Returns:
        Thumbnail (or ``None`` on error), metadata, and error message (if any)
    """
    error = None
    try:
        image: Optional[QImage] = generate_thumbnail(path, size)
    except Exception as e:
        logger.warning(f'Error generating thumbnail for {path}:', exc_info=True)
        image = None
        error = str(e)
    return image, MetadataState.from_metadata(DerivedMetadata(path)), error


def refresh_metadata(
    metadata: DerivedMetadata, client: 'iNatDbClient', settings: 'Settings'
) -> Optional[MetadataState]:
    """Refresh tags for an image (thread-safe). The displayed metadata isn't modified; a private
    copy is refreshed and returned.
    """
    refreshed = refresh_metadata_tags(copy.deepcopy(metadata), client, settings)
    return MetadataState.from_metadata(refreshed) if refreshed else None


@dataclass(frozen=True)
class MetadataOperation:
    """Context for a scheduled metadata read or write for a single gallery row

    Args:
        key: Identity of the row (which changes if an image is removed and added again)
        number: Operation number for the row, so older results can be ignored
        kind: Operation type: ``'load'``, ``'tag'``, or ``'refresh'``
        revision: The pending selection revision when the operation was scheduled
    """

    key: int
    number: int
    kind: OperationKind
    revision: int


@dataclass(eq=False)
class GalleryItem:
    """State for a single gallery row"""

    path: Path
    key: int
    thumbnail: Optional[QPixmap] = None
    state: Optional[MetadataState] = None
    error: Optional[str] = None
    loaded: bool = False
    pulse_start: Optional[float] = None
    #: Number of the latest operation scheduled for this row
    operation: int = 0
    #: Number of the operation that produced the current metadata (-1 if none)
    metadata_operation: int = -1
    #: Pending selection revision that was last successfully written to this image
    tagged_revision: int = -1
    label: str = field(init=False)

    def __post_init__(self):
        # Allow word wrapping after separators
        self.label = re.sub('([_-])', '\\1\u200b', self.path.name)


class ImageGalleryModel(QAbstractListModel):
    """List model for local images, with thumbnails and metadata"""

    on_pulse = Signal()  #: A row's 'updated' highlight was started

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._items: list[GalleryItem] = []
        self._keys = itertools.count(1)
        self._pending: frozenset[str] = frozenset()
        # Incremented each time a metadata source is selected (or cleared)
        self._revision = 0

    # Read access
    # ----------------------------------------

    @property
    def paths(self) -> list[Path]:
        return [item.path for item in self._items]

    @property
    def is_loading(self) -> bool:
        """Whether any images are still loading"""
        return any(not item.loaded for item in self._items)

    def contains(self, path: Path) -> bool:
        return self.row_of(path) is not None

    def metadata(self, path: Path) -> Optional[DerivedMetadata]:
        item = self.item(path)
        return item.state.metadata if item and item.state else None

    def item(self, path: Path) -> Optional[GalleryItem]:
        row = self.row_of(path)
        return self._items[row] if row is not None else None

    def row_of(self, path: Path) -> Optional[int]:
        for row, item in enumerate(self._items):
            if item.path == path:
                return row
        return None

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = ROOT_INDEX) -> int:
        return 0 if parent.isValid() else len(self._items)

    def data(self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.DisplayRole) -> Any:
        if not index.isValid() or not 0 <= index.row() < len(self._items):
            return None
        item = self._items[index.row()]

        if role in (Qt.ToolTipRole, MetadataRole, FlagsRole):
            return self._state_data(item.state, role)
        elif role == Qt.DisplayRole:
            return item.label
        elif role == Qt.DecorationRole:
            return item.thumbnail
        elif role == PathRole:
            return item.path
        elif role == ErrorRole:
            return item.error
        elif role == PendingRole:
            return self._pending_keys(item)
        elif role == PulseRole:
            return self._pulse_progress(item)
        return None

    @staticmethod
    def _state_data(state: Optional[MetadataState], role: int) -> Any:
        """Get data for roles that come from an image's metadata, if it's been loaded"""
        if state is None:
            return None
        elif role == Qt.ToolTipRole:
            return state.summary
        elif role == MetadataRole:
            return state.metadata
        return state.flags

    def _pending_keys(self, item: GalleryItem) -> frozenset[str]:
        if self._pending and item.tagged_revision != self._revision:
            return self._pending
        return frozenset()

    @staticmethod
    def _pulse_progress(item: GalleryItem) -> Optional[float]:
        if item.pulse_start is None:
            return None
        progress = (monotonic() - item.pulse_start) * 1000 / PULSE_DURATION_MS
        return progress if progress < 1 else None

    # Changes
    # ----------------------------------------

    def add_paths(self, paths: Iterable[Path]) -> list[MetadataOperation]:
        """Add rows for new images, and get the operation context for loading each one"""
        new_paths = [path for path in paths if not self.contains(path)]
        if not new_paths:
            return []
        first = len(self._items)
        self.beginInsertRows(QModelIndex(), first, first + len(new_paths) - 1)
        new_items = [GalleryItem(path=path, key=next(self._keys)) for path in new_paths]
        self._items.extend(new_items)
        self.endInsertRows()
        return [self._new_operation(item, 'load') for item in new_items]

    def remove(self, path: Path) -> bool:
        if (row := self.row_of(path)) is None:
            return False
        self.beginRemoveRows(QModelIndex(), row, row)
        del self._items[row]
        self.endRemoveRows()
        return True

    def clear(self):
        self.beginResetModel()
        self._items = []
        self.endResetModel()

    def begin_operation(self, path: Path, kind: OperationKind) -> Optional[MetadataOperation]:
        """Get context for a new metadata write for an image, superseding earlier ones"""
        if (item := self.item(path)) is None:
            return None
        return self._new_operation(item, kind)

    def _new_operation(self, item: GalleryItem, kind: OperationKind) -> MetadataOperation:
        if kind != 'load':
            item.operation += 1
        return MetadataOperation(item.key, item.operation, kind, self._revision)

    def apply_load(
        self,
        operation: MetadataOperation,
        image: Optional[QImage],
        state: Optional[MetadataState],
        error: Optional[str],
    ):
        """Apply the results of an initial image load. If metadata was written to the image since
        the load was started, the newer metadata is kept.
        """
        if (row := self._row_of_key(operation.key)) is None:
            return
        item = self._items[row]
        item.loaded = True
        item.error = error
        if image is not None and not image.isNull():
            item.thumbnail = rounded_pixmap(QPixmap.fromImage(image), CARD_RADIUS)
        if state is not None and item.metadata_operation < operation.number:
            item.state = state
            item.metadata_operation = operation.number
        self._emit_changed(row)

    def update_metadata(self, operation: MetadataOperation, state: Optional[MetadataState]) -> bool:
        """Apply the result of a metadata write, if it's for a current row and newer than the
        displayed metadata. A successful tag operation for the current selection also clears the
        row's pending indicators.

        Returns:
            ``True`` if the result was applied
        """
        if state is None or (row := self._row_of_key(operation.key)) is None:
            return False
        item = self._items[row]
        if operation.number <= item.metadata_operation:
            return False

        item.state = state
        item.metadata_operation = operation.number
        if operation.kind == 'tag' and operation.revision == self._revision:
            item.tagged_revision = operation.revision
        self._start_pulse(item)
        self._emit_changed(row)
        return True

    def set_pending(self, pending: frozenset[str]):
        """Set the metadata types that will be written by the next tag operation. Each call starts
        a new selection revision, so all rows become pending again (even with the same types).
        """
        self._revision += 1
        self._pending = frozenset(pending)
        if self._items:
            self.dataChanged.emit(self.index(0), self.index(len(self._items) - 1), [PendingRole])

    def pulse(self, path: Path):
        """Show the 'updated' highlight for an image"""
        if (row := self.row_of(path)) is not None:
            self._start_pulse(self._items[row])
            self._emit_changed(row)

    def _start_pulse(self, item: GalleryItem):
        item.pulse_start = monotonic()
        self.on_pulse.emit()

    def pulsing_rows(self) -> list[int]:
        """Rows that have started the 'updated' highlight, and haven't been ended with
        :py:meth:`end_pulses`
        """
        return [row for row, item in enumerate(self._items) if item.pulse_start is not None]

    def end_pulses(self) -> list[int]:
        """End the 'updated' highlight for all rows

        Returns:
            Rows that were pulsing
        """
        rows = self.pulsing_rows()
        for row in rows:
            self._items[row].pulse_start = None
        return rows

    def _row_of_key(self, key: int) -> Optional[int]:
        for row, item in enumerate(self._items):
            if item.key == key:
                return row
        return None

    def _emit_changed(self, row: int):
        index = self.index(row)
        self.dataChanged.emit(index, index)


class ThumbnailDelegate(QStyledItemDelegate):
    """Paints a gallery thumbnail card: the thumbnail, metadata icons, pending and error icons,
    filename, and 'updated' highlight
    """

    def __init__(self, parent: Optional[QObject] = None, thumbnail_size: Dimensions = SIZE_DEFAULT):
        super().__init__(parent)
        self.thumbnail_size = thumbnail_size
        self._placeholder: Optional[QPixmap] = None
        self._label_font: Optional[QFont] = None

    @property
    def cell_size(self) -> QSize:
        width, height = self.thumbnail_size
        return QSize(width + 2 * CELL_MARGIN, height + LABEL_HEIGHT + 3 * CELL_MARGIN)

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        return self.cell_size

    # Layout
    # ----------------------------------------

    def thumbnail_rect(self, cell: QRect) -> QRect:
        return QRect(cell.left() + CELL_MARGIN, cell.top() + CELL_MARGIN, *self.thumbnail_size)

    def pending_icon_rect(self, cell: QRect) -> QRect:
        thumb = self.thumbnail_rect(cell)
        return QRect(thumb.right() - 40, thumb.bottom() - 40, 40, 40)

    def error_icon_rect(self, cell: QRect) -> QRect:
        thumb = self.thumbnail_rect(cell)
        return QRect(thumb.center().x() - 64, thumb.center().y() - 64, 128, 128)

    def icons_rect(self, cell: QRect) -> QRect:
        thumb = self.thumbnail_rect(cell)
        n_icons = len(METADATA_ICONS)
        width = n_icons * META_ICON_SIZE + (n_icons - 1) * META_ICON_SPACING + 2 * META_ICON_PADDING
        height = META_ICON_SIZE + 2
        return QRect(thumb.left() + 3, thumb.bottom() - height - 2, width, height)

    def label_rect(self, cell: QRect) -> QRect:
        thumb = self.thumbnail_rect(cell)
        return QRect(thumb.left(), thumb.bottom() + CELL_MARGIN, thumb.width(), LABEL_HEIGHT)

    # Painting
    # ----------------------------------------

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        dpr = painter.device().devicePixelRatioF()
        cell = option.rect
        thumb = self.thumbnail_rect(cell)
        error = index.data(ErrorRole)
        pulse = index.data(PulseRole)

        # Thumbnail (or placeholder), with hover overlay
        thumbnail = index.data(Qt.DecorationRole)
        painter.drawPixmap(thumb.topLeft(), thumbnail if thumbnail else self._get_placeholder())
        if option.state & QStyle.State_MouseOver:
            self._fill_rounded(painter, QRectF(thumb), QColor(0, 0, 0, 77), CARD_RADIUS)
        if option.state & QStyle.State_HasFocus:
            painter.setPen(option.palette.highlight().color())
            painter.drawRoundedRect(
                QRectF(thumb).adjusted(0.5, 0.5, -0.5, -0.5), CARD_RADIUS, CARD_RADIUS
            )

        # Metadata icons
        icons_rect = self.icons_rect(cell)
        self._fill_rounded(painter, QRectF(icons_rect), QColor(0, 0, 0, 128), 4)
        flags = index.data(FlagsRole) or frozenset()
        pending = index.data(PendingRole) or frozenset()
        x = icons_rect.left() + META_ICON_PADDING
        for key, icon_name in METADATA_ICONS.items():
            if key in pending:
                pixmap = fa_pixmap(icon_name, META_ICON_SIZE, dpr=dpr)
            else:
                mode = QIcon.Mode.Normal if key in flags else QIcon.Mode.Disabled
                pixmap = fa_pixmap(icon_name, META_ICON_SIZE, secondary=True, mode=mode, dpr=dpr)
            painter.drawPixmap(QPoint(x, icons_rect.top() + 1), pixmap)
            x += META_ICON_SIZE + META_ICON_SPACING

        # Pending and error icons
        if pending:
            rect = self.pending_icon_rect(cell)
            self._fill_rounded(painter, QRectF(rect), QColor(0, 0, 0, 128), 4)
            painter.drawPixmap(rect.topLeft(), fa_pixmap('fa6s.floppy-disk', 40, dpr=dpr))
        if error:
            rect = self.error_icon_rect(cell)
            painter.drawPixmap(
                rect.topLeft(), fa_pixmap('fa6s.triangle-exclamation', 128, color=RED, dpr=dpr)
            )

        # 'Updated' check mark
        if pulse is not None:
            painter.setOpacity(1 - pulse**2)
            check = fa_pixmap('fa5s.check', self.thumbnail_size, secondary=True, dpr=dpr)
            painter.drawPixmap(thumb.topLeft(), check)
            painter.setOpacity(1)

        # Filename, with highlight tint while pulsing
        label_rect = self.label_rect(cell)
        self._fill_rounded(painter, QRectF(label_rect), QColor(0, 0, 0, 77), 4)
        if pulse is not None:
            tint = option.palette.highlight().color()
            tint.setAlphaF((1 - pulse) ** 2)
            self._fill_rounded(painter, QRectF(label_rect), tint, 4)
        painter.setFont(self.label_font(option.font))
        painter.setPen(option.palette.text().color())
        painter.drawText(
            label_rect.adjusted(4, 2, -4, -2),
            Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
            index.data(Qt.DisplayRole),
        )
        painter.restore()

    def helpEvent(self, event: QHelpEvent, view: QAbstractItemView, option, index) -> bool:
        """Show tooltips for the pending and error icons; otherwise, show the metadata summary"""
        if event.type() != QHelpEvent.Type.ToolTip or not index.isValid():
            return super().helpEvent(event, view, option, index)
        cell = option.rect
        if (error := index.data(ErrorRole)) and self.error_icon_rect(cell).contains(event.pos()):
            text = f'Error loading image: {error}'
        elif index.data(PendingRole) and self.pending_icon_rect(cell).contains(event.pos()):
            text = PENDING_TOOLTIP
        else:
            text = index.data(Qt.ToolTipRole)
        if text:
            QToolTip.showText(event.globalPos(), text, view)
        else:
            QToolTip.hideText()
        return True

    def label_font(self, base_font: QFont) -> QFont:
        if self._label_font is None:
            self._label_font = QFont(base_font)
            self._label_font.setPointSize(11)
        return self._label_font

    def _get_placeholder(self) -> QPixmap:
        """Placeholder for images that are loading or can't generate a thumbnail"""
        if self._placeholder is None:
            width, height = self.thumbnail_size
            pixmap = QPixmap(width, height)
            pixmap.fill(QColor(60, 60, 60))
            painter = QPainter(pixmap)
            painter.drawPixmap(
                (width - 64) // 2, (height - 64) // 2, fa_pixmap('ph.camera-slash', 64)
            )
            painter.end()
            self._placeholder = rounded_pixmap(pixmap, CARD_RADIUS)
        return self._placeholder

    @staticmethod
    def _fill_rounded(painter: QPainter, rect: QRectF, color: QColor, radius: float):
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        painter.fillPath(path, color)


class ImageGalleryView(QListView):
    """Grid of local image thumbnails. Mouse and keyboard actions:

    * Left click or Enter: Show full image
    * Middle click or Delete: Remove image
    * Right click: Show context menu
    """

    on_select = Signal(Path)  #: An image was selected to view fullscreen
    on_remove = Signal(Path)  #: Request for an image to be removed

    def __init__(self, model: ImageGalleryModel, parent: Optional[QWidget] = None):
        super().__init__(parent)
        model.setParent(self)
        self.setModel(model)
        self.delegate = ThumbnailDelegate(self)
        self.setItemDelegate(self.delegate)
        self.setViewMode(QListView.IconMode)
        self.setMovement(QListView.Static)
        self.setResizeMode(QListView.Adjust)
        self.setLayoutMode(QListView.Batched)
        self.setUniformItemSizes(True)
        self.setGridSize(self.delegate.cell_size)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setDragDropMode(QAbstractItemView.NoDragDrop)
        self.setAcceptDrops(False)
        self.viewport().setAcceptDrops(False)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.viewport().setAttribute(Qt.WA_Hover, True)
        self.context_menu = ThumbnailContextMenu(self)

        # Help text, shown while there are no images
        self.help = QLabel(
            'Select local photos to tag.\n'
            'Drag and drop files onto the window,\n'
            'or use the file browser (Ctrl+O).',
            self.viewport(),
        )
        self.help.setContentsMargins(10, 10, 10, 10)
        self.help.adjustSize()
        model.rowsInserted.connect(self._update_help)
        model.rowsRemoved.connect(self._update_help)
        model.modelReset.connect(self._update_help)

        # Repaint rows that are showing the 'updated' highlight
        self.pulse_anim = QVariantAnimation(self)
        self.pulse_anim.setStartValue(0.0)
        self.pulse_anim.setEndValue(1.0)
        self.pulse_anim.setDuration(PULSE_DURATION_MS)
        self.pulse_anim.setEasingCurve(QEasingCurve.Linear)
        self.pulse_anim.valueChanged.connect(self._repaint_pulsing)
        self.pulse_anim.finished.connect(self._end_pulses)
        model.on_pulse.connect(self._start_pulse_animation)

    def model(self) -> ImageGalleryModel:
        return super().model()  # type: ignore[return-value]

    def _update_help(self):
        self.help.setVisible(self.model().rowCount() == 0)

    def _start_pulse_animation(self):
        self.pulse_anim.stop()
        self.pulse_anim.start()

    def _repaint_pulsing(self):
        self._repaint_rows(self.model().pulsing_rows())

    def _end_pulses(self):
        """Once the animation has finished, no pulse has been started for at least its duration, so
        all of them have finished
        """
        self._repaint_rows(self.model().end_pulses())

    def _repaint_rows(self, rows: list[int]):
        model = self.model()
        for row in rows:
            self.viewport().update(self.visualRect(model.index(row)))

    def path_at(self, index: QModelIndex) -> Optional[Path]:
        return index.data(PathRole) if index.isValid() else None

    def select(self, index: QModelIndex):
        """View an image fullscreen, unless it couldn't be loaded"""
        if (path := self.path_at(index)) and not index.data(ErrorRole):
            self.on_select.emit(path)

    def mouseReleaseEvent(self, event):
        index = self.indexAt(event.position().toPoint())
        if event.button() == Qt.LeftButton:
            self.select(index)
        elif event.button() == Qt.MiddleButton and (path := self.path_at(index)):
            self.on_remove.emit(path)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        index = self.currentIndex()
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and index.isValid():
            self.select(index)
        elif event.key() == Qt.Key_Delete and (path := self.path_at(index)):
            self.on_remove.emit(path)
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        if not (path := self.path_at(self.indexAt(event.pos()))):
            return
        self.context_menu.refresh_actions(path, self.model().metadata(path))
        self.context_menu.exec(event.globalPos())


class ThumbnailContextMenu(QMenu):
    """Context menu for local image thumbnails"""

    on_view_taxon_id = Signal(int)  #: A taxon was selected from context menu
    on_view_observation_id = Signal(int)  #: An observation was selected from context menu
    on_copy = Signal(Path, str)  #: Tags were copied to the clipboard, with a status message
    on_remove = Signal(Path)  #: Request for the image to be removed from the gallery

    def refresh_actions(self, path: Path, metadata: Optional[DerivedMetadata]):
        """Update menu actions for an image. Actions that need metadata are disabled if it's not
        available.
        """
        self.clear()
        has_taxon = bool(metadata and metadata.has_taxon)
        has_observation = bool(metadata and metadata.has_observation)
        taxon_id = metadata.taxon_id if metadata else None
        observation_id = metadata.observation_id if metadata else None

        self._add_action(
            icon='fa5s.spider',
            text='View Taxon',
            tooltip=f'View taxon {taxon_id} in naturtag',
            enabled=has_taxon,
            callback=lambda: self.on_view_taxon_id.emit(taxon_id),
        )
        self._add_action(
            icon='fa5s.spider',
            text='View Taxon on iNat',
            tooltip=f'View taxon {taxon_id} on inaturalist.org',
            enabled=has_taxon,
            callback=lambda: webbrowser.open(metadata.taxon_url),  # type: ignore[union-attr]
        )
        self._add_action(
            icon='fa6s.binoculars',
            text='View Observation',
            tooltip=f'View observation {observation_id} in naturtag',
            enabled=has_observation,
            callback=lambda: self.on_view_observation_id.emit(observation_id),
        )
        self._add_action(
            icon='fa6s.binoculars',
            text='View Observation on iNat',
            tooltip=f'View observation {observation_id} on inaturalist.org',
            enabled=has_observation,
            callback=lambda: webbrowser.open(metadata.observation_url),  # type: ignore[union-attr]
        )
        self._add_action(
            icon='fa5.copy',
            text='Copy Flickr tags',
            tooltip='Copy Flickr-compatible taxon tags to clipboard',
            enabled=has_taxon,
            callback=lambda: self.copy_flickr_tags(path, metadata),  # type: ignore[arg-type]
        )
        self._add_action(
            icon='fa5s.folder-open',
            text='Open containing folder',
            tooltip=f'Open containing folder: {path.parent}',
            callback=lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent))),
        )
        self._add_action(
            icon='ei.remove',
            text='Remove image',
            tooltip='Remove this image from the selection',
            callback=lambda: self.on_remove.emit(path),
        )

    def copy_flickr_tags(self, path: Path, metadata: DerivedMetadata):
        QApplication.clipboard().setText(metadata.keyword_meta.flickr_tags)
        id_str = (
            f'observation {metadata.observation_id}'
            if metadata.has_observation
            else f'taxon {metadata.taxon_id}'
        )
        self.on_copy.emit(path, f'Tags for {id_str} copied to clipboard')

    def _add_action(
        self,
        icon: str,
        text: str,
        tooltip: str,
        enabled: bool = True,
        callback: Optional[Callable] = None,
    ):
        action = QAction(fa_icon(icon), text, self)
        action.setStatusTip(tooltip)
        action.setEnabled(enabled)
        if callback:
            action.triggered.connect(callback)
        self.addAction(action)


class ImageGallery(BaseController):
    """Container for displaying local image thumbnails & info"""

    on_load_images = Signal(list)  #: New images have been loaded
    on_view_taxon_id = Signal(int)  #: A taxon was selected from context menu
    on_view_observation_id = Signal(int)  #: An observation was selected from context menu

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.image_window = ImageWindow()
        self.image_window.on_remove.connect(self.remove_image)
        root = VerticalLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        self.model = ImageGalleryModel()
        self.view = ImageGalleryView(self.model)
        self.view.on_select.connect(self.select_image)
        self.view.on_remove.connect(self.remove_image)
        menu = self.view.context_menu
        menu.on_view_taxon_id.connect(self.on_view_taxon_id)
        menu.on_view_observation_id.connect(self.on_view_observation_id)
        menu.on_remove.connect(self.remove_image)
        menu.on_copy.connect(self._on_copy)
        root.addWidget(self.view)

    @property
    def group(self) -> str:
        """Thread pool group for loading images"""
        return task_group(self, 'gallery')

    @property
    def paths(self) -> list[Path]:
        return self.model.paths

    @property
    def is_loading(self) -> bool:
        return self.model.is_loading

    def get_metadata(self, path: Path) -> Optional[DerivedMetadata]:
        return self.model.metadata(path)

    def begin_operation(self, path: Path, kind: OperationKind) -> Optional[MetadataOperation]:
        """Get context for a new metadata write, to pass to :py:meth:`update_metadata`"""
        return self.model.begin_operation(path, kind)

    def update_metadata(self, operation: MetadataOperation, state: Optional[MetadataState]):
        self.model.update_metadata(operation, state)

    def clear(self):
        """Clear all images from the viewer"""
        self.app.threadpool.cancel(self.group)
        self.model.clear()

    def load_file_dialog(self, start_dir: Optional[PathOrStr] = None):
        """Show a file chooser dialog"""
        image_paths, _ = QFileDialog.getOpenFileNames(
            self,
            caption='Open image files:',
            dir=str(start_dir or self.app.settings.start_image_dir),
            filter=f'Image files ({" ".join(IMAGE_FILETYPES)});;RAW files ({" ".join(RAW_FILETYPES)});;All files (*)',
        )
        self.load_images(image_paths)

    def load_images(self, image_paths: Iterable[PathOrStr]):
        """Load multiple images, and ignore any duplicates"""
        images = get_valid_image_paths(image_paths, recursive=True, include_raw=True)
        new_images = sorted(p for p in images if p.is_file() and not self.model.contains(p))
        if not new_images:
            return

        logger.info(f'Loading {len(new_images)} ({len(images) - len(new_images)} already loaded)')
        for operation, path in zip(self.model.add_paths(new_images), new_images, strict=False):
            self.app.threadpool.schedule(
                load_thumbnail_meta,
                path=path,
                group=self.group,
                on_result=partial(self._on_image_loaded, operation),
                on_error=partial(self._on_image_load_error, operation),
            )
        self.on_load_images.emit(new_images)

    def _on_image_loaded(
        self,
        operation: MetadataOperation,
        result: tuple[Optional[QImage], MetadataState, Optional[str]],
    ):
        if not isValid(self):
            return
        image, state, error = result
        self.model.apply_load(operation, image, state, error)
        if error:
            self.on_message.emit(error)

    def _on_image_load_error(self, operation: MetadataOperation, exc: Exception):
        if isValid(self):
            self.model.apply_load(operation, None, None, str(exc))
            self.on_message.emit(f'Failed to load image: {exc}')

    def connect_pending_signal(self, signal: Signal):
        """Connect a signal for pending tag state updates to all current and future thumbnails."""
        signal.connect(self.model.set_pending)

    def _on_copy(self, path: Path, message: str):
        self.model.pulse(path)
        self.on_message.emit(message)

    def dragEnterEvent(self, event):
        """Accept only drags that contain URLs (files or directories)"""
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent):
        urls = event.mimeData().urls()
        if not urls:
            event.ignore()
            return
        event.acceptProposedAction()
        self.load_images([Path(url.toLocalFile()) for url in urls if url.isLocalFile()])

    @Slot(Path)
    def remove_image(self, image_path: Path):
        logger.debug(f'Removing image {image_path}')
        self.model.remove(image_path)

    @Slot(Path)
    def select_image(self, image_path: Path):
        self.image_window.display_image_fullscreen(image_path, self.model.paths)

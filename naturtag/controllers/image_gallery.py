# TODO: Placeholder "spinner" for loading images
import itertools
import re
import webbrowser
from functools import partial
from logging import getLogger
from pathlib import Path
from time import monotonic
from typing import Any, Callable, Iterable, Literal, Mapping, Optional

from attr import define, field, frozen
from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtGui import (
    QAction,
    QDesktopServices,
    QDropEvent,
    QFont,
    QHelpEvent,
    QIcon,
    QImage,
    QPainter,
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

from naturtag.constants import (
    IMAGE_FILETYPES,
    RAW_FILETYPES,
    SIZE_DEFAULT,
    Dimensions,
    PathOrStr,
    Priority,
)
from naturtag.controllers import BaseController
from naturtag.metadata import DerivedMetadata
from naturtag.utils import (
    ImagePair,
    generate_thumbnail,
    get_image_pairs,
    get_valid_image_paths,
    is_raw_path,
)
from naturtag.utils.tasks import RequestTracker, task_group
from naturtag.utils.thumbnails import read_stable
from naturtag.widgets import ImageWindow, VerticalLayout
from naturtag.widgets.images import fill_rounded, rounded_pixmap
from naturtag.widgets.item_views import ROOT_INDEX
from naturtag.widgets.style import (
    CARD_RADIUS,
    DARK_SHADE_COLOR,
    PLACEHOLDER_COLOR,
    RED,
    SHADE_COLOR,
    fa_icon,
    fa_pixmap,
)

logger = getLogger(__name__)

#: Metadata types shown as icons on each thumbnail, in display order, with their icons
METADATA_ICONS = {
    'taxon': 'mdi.bird',
    'observation': 'fa6s.binoculars',
    'geo': 'mdi.map-marker',
    'tags': 'fa6s.tags',
    'sidecar': 'mdi.xml',
}
RAW_ICON = 'mdi6.raw'  #: Shown after the metadata icons; enabled if the row includes a RAW file
PENDING_TOOLTIP = 'Pending tags: click Run (Ctrl+R) to apply'
#: How to retry each kind of write, for a write error's tooltip
RETRY_HINTS = {
    'tag': 'Click Run (Ctrl+R) to retry',
    'refresh': 'Click Refresh tags (Ctrl+Shift+R) to retry',
}
PULSE_DURATION_MS = 1000

# Custom item data roles
PathRole = Qt.UserRole + 1  #: Image path
MetadataRole = Qt.UserRole + 2  #: DerivedMetadata, if loaded
FlagsRole = Qt.UserRole + 3  #: Available metadata types (frozenset of METADATA_ICONS keys)
ErrorRole = Qt.UserRole + 4  #: Error message, if the image couldn't be loaded
PendingRole = Qt.UserRole + 5  #: Pending metadata types not yet written to this image
PulseRole = Qt.UserRole + 6  #: Progress (0-1) of the 'updated' highlight, if active
RawPathRole = Qt.UserRole + 7  #: Path of a paired RAW file sharing the image's basename, if any
WriteErrorRole = Qt.UserRole + 8  #: Error message, if the last metadata write had any failures

# Thumbnail card layout
CELL_MARGIN = 6
LABEL_HEIGHT = 44
META_ICON_SIZE = 20  #: Size of each metadata icon
META_ICON_SPACING = 6  #: Space between metadata icons
META_ICON_PADDING = 3  #: Padding around metadata icons, within their background

#: Type of metadata read or write for a gallery row
OperationKind = Literal['load', 'tag', 'refresh']


@frozen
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


def resolve_image_paths(paths: list[PathOrStr]) -> list[Path]:
    """Find supported image files in the given files, folders (including subfolders), and URIs
    (thread-safe)

    Returns:
        Sorted image file paths
    """
    images = get_valid_image_paths(paths, recursive=True, include_raw=True)
    return sorted(p for p in images if p.is_file())


def load_thumbnail_meta(
    path: Path, size: Dimensions = SIZE_DEFAULT
) -> tuple[Optional[QImage], MetadataState, Optional[str]]:
    """Generate a thumbnail and read metadata for an image (thread-safe)

    Returns:
        Thumbnail (or ``None`` on error), metadata, and error message (if any)
    """
    error = None
    try:
        image: Optional[QImage] = read_stable(path, lambda: generate_thumbnail(path, size))[1]
    except Exception as e:
        logger.warning(f'Error generating thumbnail for {path}:', exc_info=True)
        image = None
        error = str(e)
    return image, MetadataState.from_metadata(DerivedMetadata(path)), error


@frozen
class MetadataOperation:
    """Context for a scheduled metadata read or write for a single gallery row

    Args:
        path: Image path used to look up the current row
        key: Identity of the row (which changes if an image is removed and added again)
        number: Operation number for the row, so older results can be ignored
        kind: Operation type: ``'load'``, ``'tag'``, or ``'refresh'``
        revision: The pending selection revision when the operation was scheduled
    """

    path: Path
    key: int
    number: int
    kind: OperationKind
    revision: int


def _write_error_message(failures: Mapping[Path, str], kind: OperationKind) -> str:
    """Describe the files a metadata write couldn't write, and how to retry"""
    lines = [f"Couldn't write {path.name}: {error}" for path, error in failures.items()]
    return '\n'.join([*lines, RETRY_HINTS[kind]])


@define(eq=False)
class GalleryItem:
    """State for a single gallery row. A RAW+JPG/PNG pair is shown as one row for the JPG/PNG
    (companion) image, with ``raw_path`` set.
    """

    path: Path
    key: int
    raw_path: Optional[Path] = None
    thumbnail: Optional[QPixmap] = None
    state: Optional[MetadataState] = None
    error: Optional[str] = None
    #: Error message, if any files couldn't be written by the last tag or refresh
    write_error: Optional[str] = None
    loaded: bool = False
    #: Number of the latest operation scheduled for this row
    operation: int = 0
    #: Number of the operation that produced the current metadata (-1 if none)
    metadata_operation: int = -1
    #: Pending selection revision that was last successfully written to this image
    tagged_revision: int = -1
    label: str = field(init=False)

    def __attrs_post_init__(self) -> None:
        # Allow word wrapping after separators
        self.label = re.sub('([_-])', '\\1\u200b', self.path.name)


class ImageGalleryModel(QAbstractListModel):
    """List model for local images, with thumbnails and metadata"""

    on_pulse = Signal()  #: A row's 'updated' highlight was started

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._items: list[GalleryItem] = []
        #: Row for each image path, including paired RAW paths
        self._rows_by_path: dict[Path, int] = {}
        self._pulse_starts: dict[Path, float] = {}
        self._keys = itertools.count(1)
        self._pending: frozenset[str] = frozenset()
        # Incremented each time a metadata source is selected (or cleared)
        self._revision = 0

    # Read access
    # ----------------------------------------

    @property
    def paths(self) -> list[Path]:
        """Image path for each row. For a RAW+JPG/PNG pair, this is the JPG/PNG path."""
        return [item.path for item in self._items]

    @property
    def unpaired_paths(self) -> list[Path]:
        """Image paths for rows that aren't paired with a RAW file"""
        return [item.path for item in self._items if item.raw_path is None]

    @property
    def is_loading(self) -> bool:
        """Whether any images are still loading"""
        return any(not item.loaded for item in self._items)

    def contains(self, path: Path) -> bool:
        """Whether an image is loaded, either as a row's image or as its paired RAW file"""
        return path in self._rows_by_path

    def metadata(self, path: Path) -> Optional[DerivedMetadata]:
        item = self.item(path)
        return item.state.metadata if item and item.state else None

    def raw_path(self, path: Path) -> Optional[Path]:
        item = self.item(path)
        return item.raw_path if item else None

    def item(self, path: Path) -> Optional[GalleryItem]:
        """Get the row for an image path or a paired RAW path"""
        row = self.row_of(path)
        return self._items[row] if row is not None else None

    def row_of(self, path: Path) -> Optional[int]:
        return self._rows_by_path.get(path)

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = ROOT_INDEX) -> int:
        return 0 if parent.isValid() else len(self._items)

    # One branch per role, so the complexity check doesn't reflect how hard this is to follow
    def data(  # noqa: C901
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.DisplayRole
    ) -> Any:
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
        elif role == RawPathRole:
            return item.raw_path
        elif role == ErrorRole:
            return item.error
        elif role == WriteErrorRole:
            return item.write_error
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

    def _pulse_progress(self, item: GalleryItem) -> Optional[float]:
        if (start := self._pulse_starts.get(item.path)) is None:
            return None
        progress = (monotonic() - start) * 1000 / PULSE_DURATION_MS
        return progress if progress < 1 else None

    # Changes
    # ----------------------------------------

    def add_paths(self, paths: Iterable[Path]) -> dict[Path, MetadataOperation]:
        """Add each new path once as a standalone image, returning its load operation in insertion
        order
        """
        return self.add_pairs(ImagePair(path) for path in paths)

    def add_pairs(self, pairs: Iterable[ImagePair]) -> dict[Path, MetadataOperation]:
        """Add images, each optionally paired with a RAW file. Returns a load operation for each
        new row, in insertion order.

        A pair can also join images that are already loaded: if its JPG/PNG image is already a
        standalone row, the RAW file is attached to that row in place, without reloading it. If its
        RAW file is already a standalone row, that row is replaced by the pair.
        """
        new_items: list[GalleryItem] = []
        new_paths: set[Path] = set()
        for pair in pairs:
            if new_paths.intersection(pair.all_paths):
                continue  # Duplicate of a pair added in this call
            companion = self.item(pair.image_path)
            raw = self.item(pair.raw_path) if pair.raw_path else None
            if companion is not None and (pair.raw_path is None or raw is companion):
                continue  # Already loaded as-is
            if raw is not None:
                self.remove(raw.path)
            if companion is not None:
                self._attach_raw(companion, pair.raw_path)
            else:
                new_items.append(
                    GalleryItem(path=pair.image_path, raw_path=pair.raw_path, key=next(self._keys))
                )
                new_paths.update(pair.all_paths)

        if not new_items:
            return {}
        first = len(self._items)
        self.beginInsertRows(QModelIndex(), first, first + len(new_items) - 1)
        self._items.extend(new_items)
        self._reindex()
        self.endInsertRows()
        return {item.path: self._new_operation(item, 'load') for item in new_items}

    def _attach_raw(self, item: GalleryItem, raw_path: Optional[Path]):
        item.raw_path = raw_path
        # The RAW file hasn't been tagged yet, so show the row as pending again
        item.tagged_revision = -1
        self._reindex()
        self._emit_changed(self._rows_by_path[item.path])

    def remove(self, path: Path) -> bool:
        """Remove the row for an image or its paired RAW file (which removes both)"""
        if (row := self.row_of(path)) is None:
            return False
        self.beginRemoveRows(QModelIndex(), row, row)
        item = self._items.pop(row)
        self._pulse_starts.pop(item.path, None)
        self._reindex()
        self.endRemoveRows()
        return True

    def _reindex(self):
        self._rows_by_path = {}
        for row, item in enumerate(self._items):
            self._rows_by_path[item.path] = row
            if item.raw_path is not None:
                self._rows_by_path[item.raw_path] = row

    def clear(self):
        self.beginResetModel()
        self._items = []
        self._rows_by_path.clear()
        self._pulse_starts.clear()
        self.endResetModel()

    def begin_operation(self, path: Path, kind: OperationKind) -> Optional[MetadataOperation]:
        """Get context for a new metadata write for an image, superseding earlier ones"""
        if (item := self.item(path)) is None:
            return None
        return self._new_operation(item, kind)

    def _new_operation(self, item: GalleryItem, kind: OperationKind) -> MetadataOperation:
        if kind != 'load':
            item.operation += 1
        return MetadataOperation(item.path, item.key, item.operation, kind, self._revision)

    def apply_load(
        self,
        operation: MetadataOperation,
        image: Optional[QImage],
        state: Optional[MetadataState],
        error: Optional[str],
    ) -> bool:
        """Apply the results of an initial image load. If metadata was written to the image since
        the load was started, the newer metadata is kept. Return False if the row is gone.
        """
        if (row := self._operation_row(operation)) is None:
            return False
        item = self._items[row]
        item.loaded = True
        item.error = error
        if image is not None and not image.isNull():
            item.thumbnail = rounded_pixmap(QPixmap.fromImage(image), CARD_RADIUS)
        if state is not None and item.metadata_operation < operation.number:
            item.state = state
            item.metadata_operation = operation.number
        self._emit_changed(row)
        return True

    def update_metadata(
        self,
        operation: MetadataOperation,
        state: Optional[MetadataState],
        failures: Optional[Mapping[Path, str]] = None,
    ) -> bool:
        """Apply the result of a metadata write, if it's for a current row and newer than the
        displayed metadata. Any files that couldn't be written are shown as an error on the row,
        until a later write succeeds. A tag operation for the current selection that wrote every
        file also clears the row's pending indicators, so a partly failed pair can be retried.

        Args:
            operation: The write's operation, from :py:meth:`begin_operation`
            state: Updated metadata for the row's image, if it was written
            failures: Files that couldn't be read or written, with an error message for each

        Returns:
            ``True`` if the result was applied
        """
        if (state is None and not failures) or (row := self._operation_row(operation)) is None:
            return False
        item = self._items[row]
        if operation.number <= item.metadata_operation:
            return False

        item.write_error = _write_error_message(failures, operation.kind) if failures else None
        if state is not None:
            item.state = state
            item.metadata_operation = operation.number
        if not failures:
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

    def _start_pulse(self, item: GalleryItem) -> None:
        self._pulse_starts[item.path] = monotonic()
        self.on_pulse.emit()

    def pulsing_rows(self) -> list[int]:
        """Rows that need repainting for the 'updated' highlight."""
        return [self._rows_by_path[path] for path in self._pulse_starts]

    def expire_pulses(self) -> None:
        """End each highlight independently while other images are still being tagged."""
        cutoff = monotonic() - PULSE_DURATION_MS / 1000
        for path in [p for p, start in self._pulse_starts.items() if start <= cutoff]:
            del self._pulse_starts[path]

    def _operation_row(self, operation: MetadataOperation) -> Optional[int]:
        """Reject results for a path that was removed, even if it was added again."""
        row = self.row_of(operation.path)
        if row is None or self._items[row].key != operation.key:
            return None
        return row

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
        """The pending icon, or a write error icon in its place"""
        thumb = self.thumbnail_rect(cell)
        return QRect(thumb.right() - 40, thumb.bottom() - 40, 40, 40)

    def error_icon_rect(self, cell: QRect) -> QRect:
        thumb = self.thumbnail_rect(cell)
        return QRect(thumb.center().x() - 64, thumb.center().y() - 64, 128, 128)

    def icons_rect(self, cell: QRect) -> QRect:
        thumb = self.thumbnail_rect(cell)
        n_icons = len(METADATA_ICONS) + 1  # Plus RAW icon
        width = n_icons * META_ICON_SIZE + (n_icons - 1) * META_ICON_SPACING + 2 * META_ICON_PADDING
        height = META_ICON_SIZE + 2
        return QRect(thumb.left() + 3, thumb.bottom() - height - 2, width, height)

    def meta_icon_rect(self, cell: QRect, position: int) -> QRect:
        """The icon at a position (from the left) within the metadata icons"""
        icons = self.icons_rect(cell)
        x = icons.left() + META_ICON_PADDING + position * (META_ICON_SIZE + META_ICON_SPACING)
        return QRect(x, icons.top() + 1, META_ICON_SIZE, META_ICON_SIZE)

    def raw_icon_rect(self, cell: QRect) -> QRect:
        """The RAW icon, after the metadata icons"""
        return self.meta_icon_rect(cell, len(METADATA_ICONS))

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
            fill_rounded(painter, QRectF(thumb), SHADE_COLOR, CARD_RADIUS)
        if option.state & QStyle.State_HasFocus:
            painter.setPen(option.palette.highlight().color())
            painter.drawRoundedRect(
                QRectF(thumb).adjusted(0.5, 0.5, -0.5, -0.5), CARD_RADIUS, CARD_RADIUS
            )

        # Metadata icons
        icons_rect = self.icons_rect(cell)
        fill_rounded(painter, QRectF(icons_rect), DARK_SHADE_COLOR, 4)
        flags = index.data(FlagsRole) or frozenset()
        pending = index.data(PendingRole) or frozenset()
        for position, (key, icon_name) in enumerate(METADATA_ICONS.items()):
            if key in pending:
                pixmap = fa_pixmap(icon_name, META_ICON_SIZE, dpr=dpr)
            else:
                mode = QIcon.Mode.Normal if key in flags else QIcon.Mode.Disabled
                pixmap = fa_pixmap(icon_name, META_ICON_SIZE, secondary=True, mode=mode, dpr=dpr)
            painter.drawPixmap(self.meta_icon_rect(cell, position).topLeft(), pixmap)
        mode = QIcon.Mode.Normal if self._raw_description(index) else QIcon.Mode.Disabled
        pixmap = fa_pixmap(RAW_ICON, META_ICON_SIZE, secondary=True, mode=mode, dpr=dpr)
        painter.drawPixmap(self.raw_icon_rect(cell).topLeft(), pixmap)

        # Pending (or write error) and load error icons
        write_error = index.data(WriteErrorRole)
        if write_error or pending:
            rect = self.pending_icon_rect(cell)
            fill_rounded(painter, QRectF(rect), DARK_SHADE_COLOR, 4)
            if write_error:
                pixmap = fa_pixmap('fa6s.triangle-exclamation', 40, color=RED, dpr=dpr)
            else:
                pixmap = fa_pixmap('fa6s.floppy-disk', 40, dpr=dpr)
            painter.drawPixmap(rect.topLeft(), pixmap)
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
        fill_rounded(painter, QRectF(label_rect), SHADE_COLOR, 4)
        if pulse is not None:
            tint = option.palette.highlight().color()
            tint.setAlphaF((1 - pulse) ** 2)
            fill_rounded(painter, QRectF(label_rect), tint, 4)
        painter.setFont(self.label_font(option.font))
        painter.setPen(option.palette.text().color())
        painter.drawText(
            label_rect.adjusted(4, 2, -4, -2),
            Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
            index.data(Qt.DisplayRole),
        )
        painter.restore()

    @staticmethod
    def _raw_description(index: QModelIndex | QPersistentModelIndex) -> Optional[str]:
        """Describe the RAW file in a row, for the RAW icon's tooltip, or ``None`` if it has none"""
        if raw_path := index.data(RawPathRole):
            return f'Paired with {raw_path.name}'
        elif is_raw_path(index.data(PathRole)):
            return 'RAW image'
        return None

    def helpEvent(self, event: QHelpEvent, view: QAbstractItemView, option, index) -> bool:
        """Show tooltips for the pending, write error, load error, and RAW icons; otherwise, show
        the metadata summary
        """
        if event.type() != QHelpEvent.Type.ToolTip or not index.isValid():
            return super().helpEvent(event, view, option, index)
        cell = option.rect
        if (error := index.data(ErrorRole)) and self.error_icon_rect(cell).contains(event.pos()):
            text = f'Error loading image: {error}'
        elif (write_error := index.data(WriteErrorRole)) and self.pending_icon_rect(cell).contains(
            event.pos()
        ):
            text = write_error
        elif index.data(PendingRole) and self.pending_icon_rect(cell).contains(event.pos()):
            text = PENDING_TOOLTIP
        elif self.raw_icon_rect(cell).contains(event.pos()) and (
            raw_description := self._raw_description(index)
        ):
            text = raw_description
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
            pixmap.fill(PLACEHOLDER_COLOR)
            painter = QPainter(pixmap)
            painter.drawPixmap(
                (width - 64) // 2, (height - 64) // 2, fa_pixmap('ph.camera-slash', 64)
            )
            painter.end()
            self._placeholder = rounded_pixmap(pixmap, CARD_RADIUS)
        return self._placeholder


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
        self.pulse_timer = QTimer(self)
        self.pulse_timer.setInterval(16)
        self.pulse_timer.timeout.connect(self._repaint_pulsing)
        model.on_pulse.connect(self._start_pulse_animation)

    def model(self) -> ImageGalleryModel:
        return super().model()  # type: ignore[return-value]

    def _update_help(self):
        self.help.setVisible(self.model().rowCount() == 0)

    def _start_pulse_animation(self) -> None:
        if not self.pulse_timer.isActive():
            self.pulse_timer.start()

    def _repaint_pulsing(self) -> None:
        model = self.model()
        rows = model.pulsing_rows()
        if not rows:
            self.pulse_timer.stop()
            return
        # Include expired rows for one last repaint to clear their highlights.
        model.expire_pulses()
        viewport = self.viewport()
        visible = viewport.rect()
        for row in rows:
            rect = self.visualRect(model.index(row))
            if visible.intersects(rect):
                viewport.update(rect)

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
        model = self.model()
        self.context_menu.refresh_actions(path, model.metadata(path), model.raw_path(path))
        self.context_menu.exec(event.globalPos())


class ThumbnailContextMenu(QMenu):
    """Context menu for local image thumbnails"""

    on_view_taxon_id = Signal(int)  #: A taxon was selected from context menu
    on_view_observation_id = Signal(int)  #: An observation was selected from context menu
    on_copy = Signal(Path, str)  #: Tags were copied to the clipboard, with a status message
    on_remove = Signal(Path)  #: Request for the image to be removed from the gallery

    def refresh_actions(
        self,
        path: Path,
        metadata: Optional[DerivedMetadata],
        raw_path: Optional[Path] = None,
    ):
        """Update menu actions for an image, and its paired RAW file (if any). Actions that need
        metadata are disabled if it's not available.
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
            tooltip=(
                f'Remove this image and paired RAW file ({raw_path.name}) from the selection'
                if raw_path
                else 'Remove this image from the selection'
            ),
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

        # Scans that finish after the gallery is cleared are ignored
        self._clear_requests = RequestTracker(self)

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

    def get_raw_path(self, path: Path) -> Optional[Path]:
        """Get the RAW file paired with an image, if any"""
        return self.model.raw_path(path)

    def begin_operation(self, path: Path, kind: OperationKind) -> Optional[MetadataOperation]:
        """Get context for a new metadata write, to pass to :py:meth:`update_metadata`"""
        return self.model.begin_operation(path, kind)

    def update_metadata(
        self,
        operation: MetadataOperation,
        state: Optional[MetadataState],
        failures: Optional[Mapping[Path, str]] = None,
    ):
        """Apply the result of a metadata write; see :py:meth:`ImageGalleryModel.update_metadata`"""
        self.model.update_metadata(operation, state, failures)

    def clear(self):
        """Clear all images from the viewer"""
        self.app.threadpool.cancel(self.group)
        self._clear_requests.new()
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
        """Load multiple images, and ignore any duplicates. Folders are scanned in a worker thread,
        since a large folder can take a while.
        """
        self.app.threadpool.schedule(
            resolve_image_paths,
            paths=list(image_paths),
            priority=Priority.HIGH,
            group=self.group,
            # Use the current request, rather than a new one, so consecutive scans all load
            on_result=self._clear_requests.bind(self._add_images, self._clear_requests.latest),
        )

    def _add_images(self, images: list[Path]):
        """Add images to the gallery, and start loading their thumbnails and metadata. RAW+JPG/PNG
        pairs sharing a basename are shown as one image, including pairs with an image that was
        loaded earlier.
        """
        new_images = [path for path in images if not self.model.contains(path)]
        if not new_images:
            return
        # Only consider loaded images that share a basename with a new image, so adding unrelated
        # images doesn't pair up images that were already loaded
        new_basenames = {path.with_suffix('') for path in new_images}
        partners = [p for p in self.model.unpaired_paths if p.with_suffix('') in new_basenames]
        operations = self.model.add_pairs(get_image_pairs(sorted({*new_images, *partners})))

        logger.info(f'Loading {len(operations)} ({len(images) - len(new_images)} already loaded)')
        # A large folder queues many loads, so let other work run ahead of them
        for path, operation in operations.items():
            self.app.threadpool.schedule(
                load_thumbnail_meta,
                path=path,
                priority=Priority.LOW,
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
        if self.model.apply_load(operation, image, state, error) and error:
            self.on_message.emit(error)

    def _on_image_load_error(self, operation: MetadataOperation, exc: Exception):
        if isValid(self) and self.model.apply_load(operation, None, None, str(exc)):
            self.on_message.emit(f'Failed to load image: {exc}')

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

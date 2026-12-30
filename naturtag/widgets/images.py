"""Generic image widgets and base classes for other page-specific widgets.
Includes plain images, cards, scrollable lists, and fullscreen image views.
"""

import itertools
from collections import OrderedDict
from dataclasses import dataclass
from logging import getLogger
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Iterator, Optional, TypeAlias, Union

from pyinaturalist import Photo
from PySide6.QtCore import QRectF, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPixmap,
    QPixmapCache,
)
from PySide6.QtWidgets import QLabel, QLayout, QScrollArea, QSizePolicy, QWidget
from shiboken6 import isValid

from naturtag.constants import (
    SIZE_ICON,
    SIZE_ICON_SM,
    SIZE_SM,
    Dimensions,
    IconDimensions,
    IntOrStr,
    PathOrStr,
)
from naturtag.storage.remote_images import resolve_url
from naturtag.utils import generate_preview, is_raw_path, read_qimage
from naturtag.widgets import StylableWidget, VerticalLayout
from naturtag.widgets.layouts import GridLayout, HorizontalLayout
from naturtag.widgets.style import fa_icon, fa_pixmap

if TYPE_CHECKING:
    from naturtag.app.threadpool import WorkerSignals

    MIXIN_BASE: TypeAlias = QWidget
else:
    MIXIN_BASE = object

logger = getLogger(__name__)


class ClickableMixin(MIXIN_BASE):
    """Mixin for widgets that emit an on_click signal when left-clicked.

    Subclasses must define: on_click = Signal(...)
    """

    def mousePressEvent(self, _):
        """Placeholder to accept mouse press events"""

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.on_click.emit(self)
        super().mouseReleaseEvent(event)


#: Request IDs for image labels, so late results for superseded requests can be ignored
_pixmap_requests = itertools.count(1)
PIXMAP_REQUEST_PROPERTY = 'pixmap_request'


def fetch_image_async(
    on_image: Callable[[QImage], None],
    priority: QThread.Priority = QThread.NormalPriority,
    group: str = 'images',
    on_error: Optional[Callable[[Exception], None]] = None,
    **kwargs,
) -> 'WorkerSignals':
    """Fetch an image (local or remote) from a separate thread, and pass the resulting QImage to
    ``on_image`` on the main thread. ``kwargs`` are passed to :py:meth:`.ImageFetcher.get_qimage`.
    """
    from naturtag.controllers import get_app

    app = get_app()
    return app.threadpool.schedule(
        app.img_fetcher.get_qimage,
        priority=priority,
        group=group,
        on_result=on_image,
        on_error=on_error,
        **kwargs,
    )


def _new_pixmap_request(pixmap_label: QLabel) -> int:
    """Start a new image request for a label, superseding any previous ones"""
    request_id = next(_pixmap_requests)
    pixmap_label.setProperty(PIXMAP_REQUEST_PROPERTY, request_id)
    return request_id


def _pixmap_cache_key(
    photo: Optional[Photo] = None,
    url: Optional[str] = None,
    size: Optional[str] = None,
    **kwargs,
) -> Optional[str]:
    """Get the in-memory cache key for a remote image request, or ``None`` for local images.
    Equivalent requests (e.g. ``photo=`` with ``size=``, or the same URL) get the same key.
    """
    if kwargs.get('path'):
        return None
    resolved_url = resolve_url(photo, url, size)
    return f'naturtag:{resolved_url}' if resolved_url else None


def get_cached_pixmap(**kwargs) -> Optional[QPixmap]:
    """Get a remote image from the in-memory pixmap cache, if available (GUI thread only).
    Takes the same arguments as :py:meth:`.ImageFetcher.get_qimage`.
    """
    if not (key := _pixmap_cache_key(**kwargs)):
        return None
    pixmap = QPixmapCache.find(key)
    return pixmap if pixmap and not pixmap.isNull() else None


def _cache_pixmap(pixmap: QPixmap, **kwargs):
    """Add a remote image to the in-memory pixmap cache (GUI thread only)"""
    if not pixmap.isNull() and (key := _pixmap_cache_key(**kwargs)):
        QPixmapCache.insert(key, pixmap)


def set_pixmap_async(
    pixmap_label: QLabel,
    priority: QThread.Priority = QThread.NormalPriority,
    group: str = 'images',
    **kwargs,
) -> Optional['WorkerSignals']:
    """Fetch an image from a separate thread, and render it in the main thread when complete.
    If another image is requested for the same label in the meantime, or the label is deleted,
    the result is ignored.

    If the image is already in the in-memory cache, it's applied immediately, and no work is
    scheduled.

    Returns:
        Signals for the scheduled work, or ``None`` if the image was already cached
    """
    request_id = _new_pixmap_request(pixmap_label)
    if (cached := get_cached_pixmap(**kwargs)) is not None:
        pixmap_label.setPixmap(cached)
        return None

    def is_current() -> bool:
        return (
            isValid(pixmap_label) and pixmap_label.property(PIXMAP_REQUEST_PROPERTY) == request_id
        )

    def on_image(image: QImage):
        pixmap = QPixmap.fromImage(image)
        _cache_pixmap(pixmap, **kwargs)
        if is_current():
            pixmap_label.setPixmap(pixmap)

    def on_error(exc: Exception):
        if is_current():
            logger.debug(f'Failed to load image: {exc}')

    return fetch_image_async(on_image, priority=priority, group=group, on_error=on_error, **kwargs)


class FAIcon(QLabel):
    """A QLabel for displaying a FontAwesome icon"""

    def __init__(
        self,
        icon_str: str,
        align: Optional[Qt.AlignmentFlag] = None,
        parent: Optional[QWidget] = None,
        secondary: bool = False,
        size: IconDimensions = SIZE_ICON,
        color: str | None = None,
    ):
        super().__init__(parent)
        x = size if isinstance(size, int) else size[0]
        y = size if isinstance(size, int) else size[1]
        self.icon_str = icon_str
        self.secondary = secondary
        self.color = color
        self.icon_size = QSize(x, y)
        self._primary = False
        self._mode: Optional[QIcon.Mode] = None
        self._update_pixmap(primary=False, mode=QIcon.Mode.Normal)
        if align:
            self.setAlignment(align)

    def set_enabled(self, enabled: bool = True):
        mode = QIcon.Mode.Normal if enabled else QIcon.Mode.Disabled
        self._update_pixmap(self._primary, mode)

    def _update_pixmap(self, primary: bool, mode: QIcon.Mode):
        """Show the icon in either its own color or the primary color, if it has changed"""
        if (primary, mode) == (self._primary, self._mode):
            return
        self._primary = primary
        self._mode = mode
        self.setPixmap(
            fa_pixmap(
                self.icon_str,
                (self.icon_size.width(), self.icon_size.height()),
                secondary=False if primary else self.secondary,
                color=None if primary else self.color,
                mode=mode,
                dpr=self.devicePixelRatioF(),
            )
        )


class SwappableIcon(FAIcon):
    """An FAIcon that can switch between secondary (written) and primary (pending) colors."""

    def set_primary(self, primary: bool):
        """Swap between primary (highlight) and secondary (link) color."""
        self._update_pixmap(primary, QIcon.Mode.Normal)


class IconLabel(QWidget):
    def __init__(
        self,
        icon_str: str,
        text: IntOrStr,
        size: IconDimensions = SIZE_ICON,
        parent: Optional[QWidget] = None,
        **kwargs,
    ):
        super().__init__(parent)
        y = size if isinstance(size, int) else size[1]
        self.setFixedHeight(y + 15)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)

        self.icon = FAIcon(icon_str, size=size, **kwargs)
        self.label = QLabel()
        self.label.setTextFormat(Qt.RichText)
        self.set_text(text)
        root = HorizontalLayout(self)
        root.addWidget(self.icon)
        root.addWidget(self.label)
        root.setAlignment(Qt.AlignLeft)

    def set_text(self, text: IntOrStr):
        if isinstance(text, int):
            text = format_int(text)
        self.label.setText(text)


class IconLabelList(QWidget):
    """Widget that uses a grid to display a list of icons with labels"""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.grid = GridLayout(self, n_columns=2)
        self.grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)

    def add_line(self, icon_str: str, text: IntOrStr, size: int = SIZE_ICON_SM[0], **kwargs):
        icon = FAIcon(icon_str, size=size, **kwargs)
        self.grid.addWidget(icon)

        text = format_int(text) if isinstance(text, int) else text
        label = QLabel(text)
        label.setTextFormat(Qt.RichText)
        self.grid.addWidget(label)

    def clear(self):
        self.grid.clear()


def rounded_pixmap(pixmap: QPixmap, radius: float) -> QPixmap:
    """Get a copy of a pixmap with rounded corners. The radius is in device-independent pixels."""
    if pixmap.isNull():
        return pixmap
    dpr = pixmap.devicePixelRatio()
    result = QPixmap(pixmap.size())
    result.setDevicePixelRatio(dpr)
    result.fill(Qt.transparent)

    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, pixmap.width() / dpr, pixmap.height() / dpr), radius, radius)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, pixmap)
    painter.end()
    return result


class PixmapLabel(ClickableMixin, QLabel):
    """A QLabel containing a pixmap that preserves its aspect ratio when resizing, with optional
    description text
    """

    on_click = Signal(QLabel)
    corner_radius = 6
    _description_font: Optional[QFont] = None

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        pixmap: Optional[QPixmap] = None,
        description: Optional[str] = None,
        resample: bool = True,
        rounded: bool = False,
        scale: bool = True,
        idx: int = 0,
    ):
        super().__init__(parent)
        self.setMinimumSize(1, 1)
        self.setScaledContents(False)
        self._pixmap = None
        self.idx = idx
        self.path = None
        self.description = description
        self.rounded = rounded
        self.scale = scale
        self.xform = Qt.SmoothTransformation if resample else Qt.FastTransformation
        self._smooth_resize_timer = QTimer(self)
        self._smooth_resize_timer.setSingleShot(True)
        self._smooth_resize_timer.setInterval(50)
        self._smooth_resize_timer.timeout.connect(self._apply_smooth_scale)
        self.setPixmap(pixmap)

    def setPixmap(self, pixmap: QPixmap):
        self._pixmap = pixmap
        super().setPixmap(self.scaledPixmap())

    def clear(self):
        self.setPixmap(QPixmap())

    def heightForWidth(self, width: int) -> int:
        if self._pixmap and self._pixmap.width() > 0:
            return (self._pixmap.height() * width) / self._pixmap.width()
        else:
            return self.height()

    def paintEvent(self, event):
        """Optionally draw image description text"""
        super().paintEvent(event)
        if self.description:
            self._draw_description_text()

    @classmethod
    def description_font(cls) -> QFont:
        # Created on first use, since fonts require a running application
        if cls._description_font is None:
            cls._description_font = QFont()
            cls._description_font.setPixelSize(16)
        return cls._description_font

    def _draw_description_text(self):
        painter = QPainter(self)
        painter.setFont(self.description_font())

        # Get text dimensions
        lines = self.description.split('\n')
        longest_line = max(lines, key=len)
        metrics = painter.fontMetrics()
        text_width = painter.fontMetrics().horizontalAdvance(longest_line)
        text_height = metrics.height() * len(lines)

        # Draw text with a semitransparent background
        bg_color = self.palette().dark().color()
        bg_color.setAlpha(128)
        painter.fillRect(0, 0, text_width + 2, text_height + 2, bg_color)
        painter.drawText(self.rect(), Qt.AlignTop | Qt.AlignLeft, self.description)

    def resizeEvent(self, _):
        if self._pixmap:
            # Use fast scaling during active resize; schedule smooth scaling after resize stops
            super().setPixmap(self.scaledPixmap(Qt.FastTransformation))
            self._smooth_resize_timer.start()

    def _apply_smooth_scale(self):
        if self._pixmap:
            super().setPixmap(self.scaledPixmap())

    def scaledPixmap(self, transform: Optional[Qt.TransformationMode] = None) -> QPixmap:
        """Get the pixmap to display: scaled to fit the label at the screen's full resolution
        (if ``scale`` is set), and with rounded corners (if ``rounded`` is set)
        """
        if self._pixmap is None:
            self._pixmap = QPixmap()
            return self._pixmap
        elif self._pixmap.isNull():
            return self._pixmap

        pixmap = self._pixmap
        if self.scale:
            dpr = self.devicePixelRatioF()
            pixmap = pixmap.scaled(self.size() * dpr, Qt.KeepAspectRatio, transform or self.xform)
            pixmap.setDevicePixelRatio(dpr)
        if self.rounded:
            pixmap = rounded_pixmap(pixmap, self.corner_radius)
        return pixmap

    def sizeHint(self) -> QSize:
        return QSize(self.width(), self.heightForWidth(self.width()))


class HoverMixin(MIXIN_BASE):
    """Mixin that adds a transparent overlay to darken the image on hover (handled in QSS)

    Args:
        hover_icon: Add an 'open' icon on hover
        hover_event: Set to ``False`` to disable overlay on hover
            (e.g., to use parent widget hover event instead)
    """

    def __init__(self, *args, hover_icon: bool = False, hover_event: bool = True, **kwargs):
        super().__init__(*args, **kwargs)
        self.overlay = (
            FAIcon('mdi.open-in-new', parent=self, size=64) if hover_icon else QLabel(self)
        )
        self.overlay.setAlignment(Qt.AlignTop)
        self.overlay.setAutoFillBackground(True)
        self.overlay.setGeometry(self.geometry())
        self.overlay.setObjectName('hover_overlay')
        self.overlay.setVisible(False)
        self.hover_event = hover_event

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.overlay.setFixedSize(self.size())

    def enterEvent(self, event):
        if self.hover_event:
            self.overlay.setVisible(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self.hover_event:
            self.overlay.setVisible(False)
        super().leaveEvent(event)


class HoverPhoto(HoverMixin, PixmapLabel):
    """PixmapLabel with a hover effect"""


class HoverIcon(ClickableMixin, FAIcon):
    """IconLabel with a hover effect and click event"""

    on_click = Signal(object)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.set_enabled(False)

    def enterEvent(self, event):
        self.set_enabled(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.set_enabled(False)
        super().leaveEvent(event)


class NavButtonsMixin(MIXIN_BASE):
    """Mixin for fullscreen images that adds left and right navigation buttons"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.left_arrow = HoverIcon('ph.caret-left', parent=self, size=128)
        self.right_arrow = HoverIcon('ph.caret-right', parent=self, size=128)

    def resizeEvent(self, event):
        """Position nav buttons on left/right center"""
        self.left_arrow.setGeometry(0, (self.height() - 128) / 2, 128, 128)
        self.right_arrow.setGeometry(self.width() - 128, (self.height() - 128) / 2, 128, 128)
        super().resizeEvent(event)


class FullscreenPhoto(NavButtonsMixin, PixmapLabel):
    """A fullscreen photo widget with nav buttons"""


class InfoCard(StylableWidget):
    """Card containing a thumbnail and additional details"""

    on_click = Signal(int)

    def __init__(self, card_id: Optional[int] = None):
        super().__init__()
        card_layout = HorizontalLayout(self)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.card_id = card_id

        # Image
        self.thumbnail = HoverPhoto(rounded=True, hover_event=False)  # Use card hover event
        self.thumbnail.setFixedSize(*SIZE_SM)
        self.thumbnail.setObjectName('thumbnail')
        card_layout.addWidget(self.thumbnail)

        # Details
        self.title = QLabel()
        self.title.setTextFormat(Qt.RichText)
        self.title.setObjectName('h3')
        # Don't let text steal mouse focus; pass click events to the card
        self.title.mouseReleaseEvent = self.mouseReleaseEvent

        self.details_layout = VerticalLayout()
        self.details_layout.setAlignment(Qt.AlignLeft)
        self.details_layout.addWidget(self.title)
        card_layout.addLayout(self.details_layout)

    def add_row(self, item: Union[QLayout, QWidget]):
        """Add a layout or widget as a row of info to the card"""
        if isinstance(item, QLayout):
            self.details_layout.addLayout(item)
        else:
            self.details_layout.addWidget(item)

    def enterEvent(self, event):
        """Note on hover effect:
        * Thumbnail: this method triggers overlay
        * Card background: Handled in QSS
        """
        self.thumbnail.overlay.setVisible(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.thumbnail.overlay.setVisible(False)
        super().leaveEvent(event)

    def mousePressEvent(self, _):
        """Placeholder to accept mouse press events"""

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.on_click.emit(self.card_id)


class InfoCardList(StylableWidget):
    """A scrollable list of InfoCards"""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.root = VerticalLayout(self)
        self.root.setAlignment(Qt.AlignTop)
        self.root.setContentsMargins(0, 5, 5, 0)

        self.scroller = QScrollArea()
        self.scroller.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroller.setWidgetResizable(True)
        self.scroller.setWidget(self)

    @property
    def cards(self) -> Iterator[InfoCard]:
        for item in self.children():
            if isinstance(item, InfoCard):
                yield item

    def add_card(self, card: InfoCard, thumbnail_url: str, idx: Optional[int] = None):
        """Add a card immediately, and load its thumbnail from a separate thread"""
        if idx is not None:
            self.root.insertWidget(idx, card)
        else:
            self.root.addWidget(card)
        set_pixmap_async(card.thumbnail, url=thumbnail_url)

    def clear(self):
        self.root.clear()

    def contains(self, card_id: int) -> bool:
        return self.get_card_by_id(card_id) is not None

    def get_card_by_id(self, card_id: int) -> Optional[InfoCard]:
        for card in self.cards:
            if card.card_id == card_id:
                return card
        return None

    def move_card(self, card_id: int, idx: int = 0) -> bool:
        """Move a card to the specified position, if found; return ``False`` otherwise"""
        card = self.get_card_by_id(card_id)
        if card:
            self.root.removeWidget(card)
            self.root.insertWidget(idx, card)
            return True
        return False


def load_local_image(path: Path, max_size: Optional[Dimensions] = None) -> QImage:
    """Decode a local image file for display (thread-safe). RAW files use their embedded preview.

    Args:
        path: Image file path
        max_size: Fit the image within these dimensions, without enlarging smaller images

    Raises:
        Exception: If the image can't be decoded
    """
    if is_raw_path(path):
        return generate_preview(path, max_size)
    return read_qimage(path, max_size)


@dataclass(frozen=True)
class FrameKey:
    """Identifies a decoded fullscreen image: a version of an image file, at a target size in
    physical pixels
    """

    path: Path
    mtime_ns: int
    file_size: int
    target_size: Dimensions


def load_local_frame(
    path: Path, target_size: Dimensions, cached: frozenset[FrameKey] = frozenset()
) -> tuple[FrameKey, Optional[QImage]]:
    """Get the current version of an image file, and decode it to fit within the target size
    (thread-safe).

    Args:
        path: Image file path
        target_size: Maximum image size, in physical pixels
        cached: Frames that are already decoded. If the current version is one of these, it's not
            decoded again.

    Returns:
        The frame key, and the decoded image (or ``None`` if it's already cached)
    """
    stat = path.stat()
    key = FrameKey(path, stat.st_mtime_ns, stat.st_size, target_size)
    if key in cached:
        return key, None
    return key, load_local_image(path, target_size)


class ImageWindow(StylableWidget):
    """Display local images in fullscreen as a separate window

    Images are loaded in a separate thread. While the next image is loading, the previous one
    (and its caption) stays on screen. ``selected_path`` is the most recently requested image, and
    ``displayed_item`` is the one currently shown.

    Keyboard shortcuts: Escape to close window, Left and Right to cycle through images
    """

    on_remove = Signal(Path)  #: Request for image to be removed from list
    max_cached_frames = 3  #: Number of decoded images to keep (current, next, and previous)

    def __init__(self):
        super().__init__()
        self.image_paths: list[Path] = []
        self.selected_path = Path('.')
        self.displayed_item: Union[Path, Photo, None] = None
        self._request_id = 0
        self._frames: OrderedDict[FrameKey, QPixmap] = OrderedDict()
        self.setWindowTitle('Naturtag')

        self.image = FullscreenPhoto()
        self.image.setAlignment(Qt.AlignCenter)
        self.image_layout = VerticalLayout(self)
        self.image_layout.addWidget(self.image)
        self.image_layout.setContentsMargins(0, 0, 0, 0)

        # Nav button actions
        self.image.left_arrow.on_click.connect(self.select_prev_image)
        self.image.right_arrow.on_click.connect(self.select_next_image)

        # Keyboard shortcuts
        self.add_shortcut(Qt.Key_Escape, self.close)
        self.add_shortcut('Q', self.close)
        self.add_shortcut(Qt.Key_Right, self.select_next_image)
        self.add_shortcut(Qt.Key_Left, self.select_prev_image)
        self.add_shortcut(Qt.Key_Delete, self.remove_image)

    @property
    def idx(self) -> int:
        """The index of the currently selected image"""
        return self.image_paths.index(self.selected_path)

    @property
    def group(self) -> str:
        """Thread pool group for this window's image requests"""
        return f'fullscreen-{id(self)}'

    def display_image_fullscreen(self, selected_path: Path, image_paths: list[Path]):
        """Open window to a selected image, and save other available image paths for navigation"""
        self.image_paths = image_paths
        self.show_loading()
        self.set_pixmap_path(selected_path)
        self.showFullScreen()

    def select_image_idx(self, idx: int):
        """Select an image by index"""
        self.set_pixmap_path(self.image_paths[idx])

    def select_next_image(self):
        self.select_image_idx(self.wrap_idx(1))

    def select_prev_image(self):
        self.select_image_idx(self.wrap_idx(-1))

    def set_pixmap_path(self, path: PathOrStr):
        """Load a local image in a separate thread, and display it if it's still selected.
        Then preload the next and previous images.
        """
        path = Path(path)
        self.selected_path = path
        request_id = self.new_request()
        target_size, dpr = self.target_size()
        self._load_frame(path, target_size, dpr, request_id)
        self._preload_neighbors(target_size, dpr)

    def target_size(self) -> tuple[Dimensions, float]:
        """Get the size to decode fullscreen images at (in physical pixels), and the screen's
        device pixel ratio
        """
        screen = self.screen()
        dpr = screen.devicePixelRatio()
        size = screen.size()
        return (round(size.width() * dpr), round(size.height() * dpr)), dpr

    def _load_frame(
        self,
        path: Path,
        target_size: Dimensions,
        dpr: float,
        request_id: Optional[int] = None,
        cached: Optional[frozenset[FrameKey]] = None,
    ):
        """Load an image in a separate thread. If it's for the current request, display it;
        otherwise (``request_id=None``), just preload it into the frame cache.
        """
        from naturtag.controllers import get_app

        display = request_id is not None

        def should_display() -> bool:
            return display and self.is_current(request_id)  # type: ignore[arg-type]

        def on_frame(result: tuple[FrameKey, Optional[QImage]]):
            if not isValid(self):
                return
            key, image = result
            if image is None and key not in self._frames:
                # Removed from the cache since this was requested; decode it again
                if should_display():
                    self._load_frame(path, target_size, dpr, request_id, cached=frozenset())
                return

            pixmap = self._get_frame(key, image, dpr)
            if not should_display():
                return
            if pixmap.isNull():
                self.show_error(path, str(path))
            else:
                self.show_image(pixmap, path, str(path))

        def on_error(exc: Exception):
            if should_display():
                logger.warning(f'Failed to load image: {path}: {exc}')
                self.show_error(path, str(path))

        get_app().threadpool.schedule(
            load_local_frame,
            path=path,
            target_size=target_size,
            cached=frozenset(self._frames) if cached is None else cached,
            priority=QThread.HighPriority if display else QThread.LowPriority,
            group=self.group,
            on_result=on_frame,
            on_error=on_error,
        )

    def _get_frame(self, key: FrameKey, image: Optional[QImage], dpr: float) -> QPixmap:
        """Get a decoded image as a pixmap: from the frame cache if ``image`` is ``None``, or
        otherwise from a newly decoded image, which is added to the cache. A null image gives a
        null pixmap.
        """
        if image is None:
            self._frames.move_to_end(key)
            return self._frames[key]
        pixmap = QPixmap.fromImage(image)
        if not pixmap.isNull():
            pixmap.setDevicePixelRatio(dpr)
            self._add_frame(key, pixmap)
        return pixmap

    def _preload_neighbors(self, target_size: Dimensions, dpr: float):
        """Preload the next and previous images, if they're different from the selected one"""
        if len(self.image_paths) < 2:
            return
        neighbors = dict.fromkeys(
            [self.image_paths[self.wrap_idx(1)], self.image_paths[self.wrap_idx(-1)]]
        )
        for path in neighbors:
            if path != self.selected_path:
                self._load_frame(path, target_size, dpr)

    def _add_frame(self, key: FrameKey, pixmap: QPixmap):
        """Add a decoded image to the frame cache, replacing any other versions or sizes of the
        same file. Frames decoded for a previous screen size are discarded.
        """
        if key.target_size != self.target_size()[0]:
            return
        for old_key in [k for k in self._frames if k.path == key.path and k != key]:
            del self._frames[old_key]
        self._frames[key] = pixmap
        self._frames.move_to_end(key)
        while len(self._frames) > self.max_cached_frames:
            self._frames.popitem(last=False)

    def new_request(self) -> int:
        """Start a new image request, superseding any previous ones and cancelling queued work"""
        from naturtag.controllers import get_app

        self._request_id += 1
        get_app().threadpool.cancel(self.group)
        return self._request_id

    def is_current(self, request_id: int) -> bool:
        """Check if an image request is still the latest one for a window that still exists"""
        return isValid(self) and isValid(self.image) and self._request_id == request_id

    def show_loading(self):
        """Clear the previous image and caption, and show a placeholder until a new one is ready"""
        self.displayed_item = None
        self.image.description = None
        self.image.setPixmap(self._make_placeholder(self.size(), icon_str=None))

    def show_image(self, pixmap: QPixmap, item: Union[Path, Photo], caption: Optional[str]):
        """Display an image together with its caption and identity"""
        self.displayed_item = item
        self.image.description = caption
        self.image.setPixmap(pixmap)

    def show_error(self, item: Union[Path, Photo], caption: Optional[str]):
        """Display an error placeholder for an image that couldn't be loaded"""
        self.show_image(self._make_placeholder(self.size()), item, caption)

    @staticmethod
    def _make_placeholder(size: QSize, icon_str: Optional[str] = 'ph.camera-slash') -> QPixmap:
        """Create a placeholder pixmap for images that are loading or can't be loaded"""
        pixmap = QPixmap(size)
        pixmap.fill(QColor(60, 60, 60))
        if not icon_str:
            return pixmap

        icon_size = min(size.width(), size.height()) // 4
        icon_pixmap = fa_icon(icon_str).pixmap(icon_size, icon_size)
        painter = QPainter(pixmap)
        painter.drawPixmap(
            (size.width() - icon_size) // 2,
            (size.height() - icon_size) // 2,
            icon_pixmap,
        )
        painter.end()
        return pixmap

    def closeEvent(self, event):
        self.new_request()
        self._frames.clear()
        super().closeEvent(event)

    def remove_image(self):
        """Remove the current image from the list. This only applies to the displayed image, so
        it's ignored while a different one is still loading.
        """
        remove_path = self.displayed_item
        if not isinstance(remove_path, Path) or remove_path != self.selected_path:
            return

        if len(self.image_paths) > 1:
            self.select_next_image()
            self.image_paths.remove(remove_path)
        # If the last image was removed, close the window
        else:
            self.close()
        self.on_remove.emit(remove_path)

    def wrap_idx(self, increment: int):
        """Increment and wrap the index around to the other side of the list"""
        idx = self.idx + increment
        if idx < 0:
            idx = len(self.image_paths) - 1
        elif idx >= len(self.image_paths):
            idx = 0
        return idx


class RemoteImageWindow(ImageWindow):
    """Base for fullscreen windows displaying remote photos.

    For each photo, a cached smaller size is shown as a preview (if available) while the original
    size is downloading.
    """

    def __init__(self):
        super().__init__()
        self.photos: list[Photo] = []
        self.selected_photo: Photo = None

    @property
    def idx(self) -> int:
        """The index of the currently selected image"""
        return self.photos.index(self.selected_photo)

    def open_photo(self, photo: Photo):
        """Open the window to a photo, without showing any previous photo while it loads"""
        self.show_loading()
        self.set_photo(photo)
        self.showFullScreen()

    def select_image_idx(self, idx: int):
        """Select an image by index"""
        self.set_photo(self.photos[idx])

    def remove_image(self):
        pass

    def set_photo(self, photo: Photo):
        """Load a cached preview and the original size of a photo in separate threads.
        The original replaces the preview; if the original fails, the preview is kept.
        """
        from naturtag.controllers import get_app

        self.selected_photo = photo
        request_id = self.new_request()
        caption = self.photo_caption(photo)
        pending = {'preview', 'original'}
        shown: set[str] = set()

        def on_loaded(source: str, image: Optional[QImage]):
            if not self.is_current(request_id):
                return
            pending.discard(source)
            usable = image is not None and not image.isNull()
            if usable and 'original' not in shown:
                self.show_image(QPixmap.fromImage(image), photo, caption)
                shown.add(source)
            elif not pending and not shown:
                self.show_error(photo, caption)

        def on_failed(source: str, exc: Exception):
            if self.is_current(request_id):
                logger.debug(f'Failed to load {source} image for photo {photo.id}: {exc}')
            on_loaded(source, None)

        threadpool = get_app().threadpool
        img_fetcher = get_app().img_fetcher
        threadpool.schedule(
            img_fetcher.get_cached_qimage,
            photo=photo,
            priority=QThread.HighPriority,
            group=self.group,
            on_result=lambda image: on_loaded('preview', image),
            on_error=lambda exc: on_failed('preview', exc),
        )
        threadpool.schedule(
            img_fetcher.get_qimage,
            photo=photo,
            size='original',
            priority=QThread.HighPriority,
            group=self.group,
            on_result=lambda image: on_loaded('original', image),
            on_error=lambda exc: on_failed('original', exc),
        )

    def photo_caption(self, photo: Photo) -> Optional[str]:
        """Text to display over a photo"""
        return None


def format_int(value: int) -> str:
    if value >= 1000000:
        return f'{int(value / 1000000)}M'
    elif value >= 10000:
        return f'{int(value / 1000)}K'
    else:
        return str(value)

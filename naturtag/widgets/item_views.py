"""Model/view components for lists of info cards (taxa and observations).

Each card has a thumbnail, a title, an optional subtitle, and rows of icons with text. Rows are
painted by :py:class:`InfoCardDelegate` instead of being separate widgets, so large lists are cheap
to create, scroll, and clear.
"""

import html
import re
from logging import getLogger
from typing import Any, Iterable, Optional

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QPointF,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QPainter,
    QPainterPath,
    QPixmap,
    QStaticText,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)
from shiboken6 import isValid

from naturtag.constants import SIZE_ICON_SM, SIZE_SM, Priority
from naturtag.utils.tasks import task_group
from naturtag.widgets.images import (
    _cache_pixmap,
    fetch_image_async,
    get_cached_pixmap,
    rounded_pixmap,
)
from naturtag.widgets.style import fa_pixmap

logger = getLogger(__name__)

#: A row of (icon name, text) pairs
DetailRow = list[tuple[str, str]]

# Custom item data roles
TitleRole = Qt.UserRole + 1  #: Title as rich text (QStaticText)
SubtitleRole = Qt.UserRole + 2  #: Plain text subtitle
DetailRowsRole = Qt.UserRole + 3  #: Rows of icons with text (list[DetailRow])
IdRole = Qt.UserRole + 4  #: Item ID
ObjectRole = Qt.UserRole + 5  #: Item object (Taxon, Observation, etc.)

CARD_MARGIN = 3
CARD_PADDING = 6
CARD_RADIUS = 6
THUMBNAIL_RADIUS = 6
TEXT_SPACING = 2
ICON_SPACING = 4
DETAIL_SPACING = 12
TAG_PATTERN = re.compile(r'<[^>]+>')
ROOT_INDEX = QModelIndex()  #: Parent index for rows in a list model


class InfoCardModel(QAbstractListModel):
    """Base list model for info cards. Rows are ``(id, obj)`` pairs.

    Thumbnails are loaded lazily, when a row is first painted. Subclasses define how to get each
    part of a card from an item.
    """

    card_height = 90  #: Height of each card, in device-independent pixels

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._rows: list[tuple[int, Any]] = []
        self._titles: dict[int, QStaticText] = {}
        self._thumbnails: dict[int, QPixmap] = {}
        self._requested_thumbnails: set[int] = set()
        # Incremented when all rows are replaced, so thumbnails requested earlier are ignored
        self._generation = 0

    # Subclass hooks
    # ----------------------------------------

    def item_id(self, item: Any) -> int:
        raise NotImplementedError

    def title(self, item: Any) -> str:
        """Title as rich text. Any values in it should be escaped with :py:func:`html.escape`."""
        raise NotImplementedError

    def subtitle(self, item: Any) -> str:
        return ''

    def detail_rows(self, item: Any) -> list[DetailRow]:
        return []

    def tooltip(self, item: Any) -> Optional[str]:
        return None

    def thumbnail_url(self, item: Any) -> Optional[str]:
        return None

    # Model API
    # ----------------------------------------

    @property
    def group(self) -> str:
        """Thread pool group for this model's thumbnail requests"""
        return task_group(self, 'thumbnails')

    @property
    def ids(self) -> list[int]:
        return [item_id for item_id, _ in self._rows]

    @property
    def items(self) -> list[Any]:
        return [item for _, item in self._rows]

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = ROOT_INDEX) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.DisplayRole) -> Any:
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        item_id, item = self._rows[index.row()]

        if role == Qt.DisplayRole:
            return html.unescape(TAG_PATTERN.sub('', self.title(item)))
        elif role == TitleRole:
            return self._get_title(item_id, item)
        elif role == SubtitleRole:
            return self.subtitle(item)
        elif role == DetailRowsRole:
            return self.detail_rows(item)
        elif role == Qt.ToolTipRole:
            return self.tooltip(item)
        elif role == IdRole:
            return item_id
        elif role == ObjectRole:
            return item
        elif role == Qt.DecorationRole:
            return self._get_thumbnail(item_id, item)
        return None

    def set_items(self, items: Iterable[Any]):
        """Replace all rows. ``None`` items and duplicate IDs are skipped."""
        self._cancel_thumbnails()
        self.beginResetModel()
        self._rows = []
        seen: set[int] = set()
        for item in items:
            if item is None or (item_id := self.item_id(item)) in seen:
                continue
            seen.add(item_id)
            self._rows.append((item_id, item))
        self._titles.clear()
        self._thumbnails.clear()
        self._requested_thumbnails.clear()
        self.endResetModel()

    def clear(self):
        self.set_items([])

    def add_or_move(self, item: Any, idx: int = 0) -> bool:
        """Move an item's row to the specified position, or add a new row if it doesn't exist.

        Returns:
            ``True`` if a new row was added
        """
        item_id = self.item_id(item)
        idx = max(0, min(idx, len(self._rows)))
        row = self.row_of(item_id)
        if row is None:
            self.beginInsertRows(QModelIndex(), idx, idx)
            self._rows.insert(idx, (item_id, item))
            self.endInsertRows()
            return True

        idx = min(idx, len(self._rows) - 1)
        if row != idx:
            # The destination is the row *before which* the row is moved, before removal
            destination = idx + 1 if idx > row else idx
            self.beginMoveRows(QModelIndex(), row, row, QModelIndex(), destination)
            self._rows.insert(idx, self._rows.pop(row))
            self.endMoveRows()
        return False

    def contains(self, item_id: int) -> bool:
        return self.row_of(item_id) is not None

    def row_of(self, item_id: int) -> Optional[int]:
        for row, (row_id, _) in enumerate(self._rows):
            if row_id == item_id:
                return row
        return None

    # Internal helpers
    # ----------------------------------------

    def _get_title(self, item_id: int, item: Any) -> QStaticText:
        if (title := self._titles.get(item_id)) is None:
            title = QStaticText(self.title(item))
            title.setTextFormat(Qt.RichText)
            self._titles[item_id] = title
        return title

    def _get_thumbnail(self, item_id: int, item: Any) -> Optional[QPixmap]:
        """Get a row's thumbnail, if loaded. Otherwise, request it (once per row), and notify
        views when it's ready.
        """
        if (thumbnail := self._thumbnails.get(item_id)) is not None:
            return thumbnail
        if not (url := self.thumbnail_url(item)):
            return None
        if (cached := get_cached_pixmap(url=url)) is not None:
            thumbnail = self._round_thumbnail(cached)
            self._thumbnails[item_id] = thumbnail
            return thumbnail
        if item_id not in self._requested_thumbnails:
            self._requested_thumbnails.add(item_id)
            self._request_thumbnail(item_id, url)
        return None

    def _request_thumbnail(self, item_id: int, url: str):
        generation = self._generation

        def on_image(image: QImage):
            if not isValid(self):
                return
            pixmap = QPixmap.fromImage(image)
            _cache_pixmap(pixmap, url=url)
            if pixmap.isNull() or generation != self._generation:
                return
            # Rows may have moved since this was requested, so look up the row by ID
            if (row := self.row_of(item_id)) is None:
                return
            self._thumbnails[item_id] = self._round_thumbnail(pixmap)
            index = self.index(row)
            self.dataChanged.emit(index, index, [Qt.DecorationRole])

        def on_error(exc: Exception):
            logger.debug(f'Failed to load thumbnail {url}: {exc}')

        fetch_image_async(
            on_image, priority=Priority.NORMAL, group=self.group, on_error=on_error, url=url
        )

    def _cancel_thumbnails(self):
        """Cancel queued thumbnail requests, and ignore any that are still running"""
        from naturtag.controllers import get_app

        self._generation += 1
        if self._requested_thumbnails:
            get_app().threadpool.cancel(self.group)

    @staticmethod
    def _round_thumbnail(pixmap: QPixmap) -> QPixmap:
        """Scale a thumbnail to fit the card, and round its corners"""
        dpr = QApplication.instance().devicePixelRatio()
        size = QSize(*SIZE_SM) * dpr
        scaled = pixmap.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        scaled.setDevicePixelRatio(dpr)
        return rounded_pixmap(scaled, THUMBNAIL_RADIUS)


class InfoCardDelegate(QStyledItemDelegate):
    """Paints an info card: a rounded background, thumbnail, title, subtitle, and icon rows"""

    def __init__(self, card_height: int, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.card_height = card_height
        self._title_font: Optional[QFont] = None

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        return QSize(max(option.rect.width(), 1), self.card_height)

    def title_font(self, base_font: QFont) -> QFont:
        if self._title_font is None:
            self._title_font = QFont(base_font)
            self._title_font.setPointSize(12)
            self._title_font.setBold(True)
        return self._title_font

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        palette = option.palette
        hover = bool(option.state & QStyle.State_MouseOver)
        card = QRectF(option.rect.adjusted(CARD_MARGIN, CARD_MARGIN, -CARD_MARGIN, -CARD_MARGIN))

        # Background, with highlight border on focus
        background = palette.linkVisited().color() if hover else palette.base().color()
        if option.state & QStyle.State_HasFocus:
            painter.setPen(palette.highlight().color())
        else:
            painter.setPen(Qt.NoPen)
        painter.setBrush(background)
        painter.drawRoundedRect(card, CARD_RADIUS, CARD_RADIUS)
        painter.setClipRect(card)

        # Thumbnail, darkened on hover
        thumb_rect = QRectF(
            card.left() + CARD_PADDING,
            card.center().y() - SIZE_SM[1] / 2,
            SIZE_SM[0],
            SIZE_SM[1],
        )
        self._paint_thumbnail(painter, thumb_rect, index.data(Qt.DecorationRole), hover)

        # Text
        text_left = thumb_rect.right() + 2 * CARD_PADDING
        available = max(card.right() - CARD_PADDING - text_left, 1)
        y = card.top() + CARD_PADDING
        painter.setPen(palette.text().color())

        title: QStaticText = index.data(TitleRole)
        if title is not None:
            # Only re-layout the title when the width changes
            if title.textWidth() != available:
                title.setTextWidth(available)
            painter.setFont(self.title_font(option.font))
            painter.drawStaticText(QPointF(text_left, y), title)
            y += title.size().height() + TEXT_SPACING

        painter.setFont(option.font)
        metrics = QFontMetrics(option.font)
        if subtitle := index.data(SubtitleRole):
            text = metrics.elidedText(subtitle, Qt.ElideRight, int(available))
            painter.drawText(QPointF(text_left, y + metrics.ascent()), text)
            y += metrics.height() + TEXT_SPACING

        dpr = painter.device().devicePixelRatioF()
        for detail_row in index.data(DetailRowsRole) or []:
            self._paint_detail_row(painter, detail_row, text_left, y, metrics, dpr)
            y += max(SIZE_ICON_SM[1], metrics.height()) + TEXT_SPACING

        painter.restore()

    @staticmethod
    def _paint_thumbnail(
        painter: QPainter, rect: QRectF, thumbnail: Optional[QPixmap], hover: bool
    ):
        path = QPainterPath()
        path.addRoundedRect(rect, THUMBNAIL_RADIUS, THUMBNAIL_RADIUS)
        if thumbnail is None or thumbnail.isNull():
            painter.fillPath(path, QColor(60, 60, 60))
        else:
            # Center the (aspect-preserved) thumbnail within its box
            size = thumbnail.deviceIndependentSize()
            x = rect.left() + (rect.width() - size.width()) / 2
            y = rect.top() + (rect.height() - size.height()) / 2
            painter.drawPixmap(QPointF(x, y), thumbnail)
        if hover:
            painter.fillPath(path, QColor(0, 0, 0, 77))

    @staticmethod
    def _paint_detail_row(
        painter: QPainter,
        detail_row: DetailRow,
        x: float,
        y: float,
        metrics: QFontMetrics,
        dpr: float,
    ):
        icon_w, icon_h = SIZE_ICON_SM
        row_height = max(icon_h, metrics.height())
        for icon_name, text in detail_row:
            painter.drawPixmap(
                QPointF(x, y + (row_height - icon_h) / 2),
                fa_pixmap(icon_name, (icon_w, icon_h), dpr=dpr),
            )
            x += icon_w + ICON_SPACING
            text_y = y + (row_height - metrics.height()) / 2 + metrics.ascent()
            painter.drawText(QPointF(x, text_y), text)
            x += metrics.horizontalAdvance(text) + DETAIL_SPACING


class InfoCardList(QListView):
    """A scrollable list of info cards. Emits ``on_select`` with an item ID when a card is
    clicked, or when Enter is pressed on the current card.
    """

    on_select = Signal(int)  #: An item was selected

    def __init__(self, model: InfoCardModel, parent: Optional[QWidget] = None):
        super().__init__(parent)
        model.setParent(self)
        self.setModel(model)
        self.setItemDelegate(InfoCardDelegate(model.card_height, self))
        self.setUniformItemSizes(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setMouseTracking(True)
        self.viewport().setAttribute(Qt.WA_Hover, True)
        self.setFrameShape(QFrame.NoFrame)
        self.setObjectName('info_card_list')
        # Note: 'clicked' is used instead of 'activated'. On platforms where a single click
        # activates an item, one click would otherwise emit both.
        self.clicked.connect(self._on_clicked)

    def model(self) -> InfoCardModel:
        return super().model()  # type: ignore[return-value]

    def _on_clicked(self, index: QModelIndex):
        if index.isValid():
            self.on_select.emit(index.data(IdRole))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and self.currentIndex().isValid():
            self.on_select.emit(self.currentIndex().data(IdRole))
            return
        super().keyPressEvent(event)

    def set_items(self, items: Iterable[Any]):
        self.model().set_items(items)

    def add_or_move(self, item: Any, idx: int = 0) -> bool:
        return self.model().add_or_move(item, idx)

    def contains(self, item_id: int) -> bool:
        return self.model().contains(item_id)

    def clear(self):
        self.model().clear()

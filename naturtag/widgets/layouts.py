"""Source:
* https://doc.qt.io/qtforpython/examples/example_widgets_layouts_flowlayout.html
* Many hours of frustration
"""

from logging import getLogger
from typing import TYPE_CHECKING, Callable, Iterator, Optional, TypeAlias

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import delete as shiboken_delete

logger = getLogger(__name__)

if TYPE_CHECKING:
    MIXIN_BASE: TypeAlias = QLayout
    WIDGET_MIXIN_BASE: TypeAlias = QWidget
else:
    MIXIN_BASE = object
    WIDGET_MIXIN_BASE = object


def clear_layout(layout: QLayout):
    """Remove and delete all widgets and child layouts from a layout, recursively"""
    for i in reversed(range(layout.count())):
        item = layout.takeAt(i)
        if child_layout := item.layout():
            clear_layout(child_layout)
            child_layout.deleteLater()
            continue
        if widget := item.widget():
            widget.deleteLater()
        # The caller owns a taken item, but PySide leaves it owned by C++, so nothing else would
        # delete it. This doesn't delete the item's widget.
        shiboken_delete(item)


class GroupBoxLayout(QVBoxLayout):
    """GroupBox with a default layout"""

    def __init__(self, name: Optional[str] = None):
        self.box = QGroupBox(name)
        super().__init__(self.box)

    def set_title(self, title: str):
        self.box.setTitle(title)

    def clear(self):
        clear_layout(self)


class GroupMixin(MIXIN_BASE):
    def add_group(
        self,
        name: str,
        parent: Optional[QLayout] = None,
        width: Optional[int] = None,
        min_width: Optional[int] = None,
        max_width: Optional[int] = None,
        policy_min_height: bool = True,
    ) -> GroupBoxLayout:
        """Add a new groupbox to the widget or layout"""
        group_box_layout = GroupBoxLayout(name)
        parent = parent or self
        parent.addWidget(group_box_layout.box)
        if width:
            group_box_layout.box.setFixedWidth(width)
        if min_width:
            group_box_layout.box.setMinimumWidth(min_width)
        if max_width:
            group_box_layout.box.setMaximumWidth(max_width)
        if policy_min_height:
            x_policy = QSizePolicy.Fixed if width else QSizePolicy.Minimum
            group_box_layout.box.setSizePolicy(x_policy, QSizePolicy.Minimum)
        return group_box_layout


class ShortcutMixin:
    def add_shortcut(self, key_sequence, callback: Callable) -> QShortcut:
        """Add a keyboard shortcut to the widget or layout"""
        shortcut = QShortcut(QKeySequence(key_sequence), self)
        shortcut.activated.connect(callback)
        return shortcut


class StyleMixin(WIDGET_MIXIN_BASE):
    """Allow custom widgets to be styled with QSS (backgrounds and borders)"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setAttribute(Qt.WA_StyledBackground, True)


class LayoutMixin(GroupMixin, ShortcutMixin, MIXIN_BASE):
    """Layout mixin with some extra convenience methods"""

    def clear(self):
        clear_layout(self)

    @property
    def widgets(self) -> Iterator[QWidget]:
        for i in range(self.count()):
            item = self.itemAt(i)
            if item and (widget := item.widget()):
                yield widget


class WidgetMixin(GroupMixin, StyleMixin, ShortcutMixin):
    """Layout mixin with some extra convenience methods"""


class GridLayout(LayoutMixin, QGridLayout):
    """Simple layout with a grid of widgets"""

    def __init__(self, parent=None, n_columns: Optional[int] = None):
        super().__init__(parent)
        self._n_columns = n_columns
        self._col = 0
        self._row = 0

    def addWidget(self, item):
        super().addWidget(item, self._row, self._col)
        self._col += 1
        if self._n_columns and self._col >= self._n_columns:
            self._col = 0
            self._row += 1

    def clear(self):
        super().clear()
        self._col = 0
        self._row = 0


class ScrollableGridArea(QScrollArea):
    """A scrollable area containing a GridLayout"""

    def __init__(
        self,
        n_columns: int,
        item_width: int,
        spacing: int = 5,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setContentsMargins(0, 0, 0, 0)
        content = QWidget()
        self.setWidget(content)
        self.grid = GridLayout(content, n_columns=n_columns)
        self.grid.setSpacing(spacing)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setAlignment(Qt.AlignTop)
        # Fixed width: columns * item_width + spacing + scrollbar
        scrollbar_width = self.verticalScrollBar().sizeHint().width()
        total_width = n_columns * item_width + (n_columns - 1) * spacing + scrollbar_width + 4
        self.setFixedWidth(total_width)

    def addWidget(self, widget: QWidget):
        self.grid.addWidget(widget)

    def clear(self):
        self.grid.clear()


class HorizontalLayout(LayoutMixin, QHBoxLayout):
    pass


class VerticalLayout(LayoutMixin, QVBoxLayout):
    pass


class StylableWidget(WidgetMixin, QWidget):
    pass


TOGGLE_BAR_WIDTH = 14


class CollapsiblePanel(WidgetMixin, QWidget):
    """A widget with a content area and a narrow toggle strip that collapses/expands it.

    Subclasses should add their UI to ``self.content_layout`` (a VerticalLayout).
    """

    def __init__(self, content_width: int = 400):
        super().__init__()
        self._expanded = True
        self._content_width = content_width

        # Root layout: content panel + toggle strip
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)

        # Content panel
        self.content = QWidget()
        self.content.setFixedWidth(content_width)
        self.content_layout = VerticalLayout(self.content)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setAlignment(Qt.AlignTop)
        root.addWidget(self.content)

        # Toggle button strip
        self.toggle_btn = QPushButton()
        self.toggle_btn.setFixedWidth(TOGGLE_BAR_WIDTH)
        self.toggle_btn.setSizePolicy(
            self.toggle_btn.sizePolicy().horizontalPolicy(),
            QSizePolicy.Expanding,
        )
        self.toggle_btn.setToolTip('Collapse panel')
        self.toggle_btn.clicked.connect(self.toggle)
        root.addWidget(self.toggle_btn)

        self._update_toggle()

    def toggle(self):
        """Toggle between expanded and collapsed states"""
        self._expanded = not self._expanded
        self.content.setVisible(self._expanded)
        self._update_toggle()

    def _update_toggle(self):
        """Update the toggle button icon/tooltip and widget width for the current state"""
        from naturtag.widgets.style import fa_icon

        if self._expanded:
            self.toggle_btn.setIcon(fa_icon('fa5s.chevron-left'))
            self.toggle_btn.setToolTip('Collapse panel')
            self.setFixedWidth(self._content_width + TOGGLE_BAR_WIDTH + 4)
        else:
            self.toggle_btn.setIcon(fa_icon('fa5s.chevron-right'))
            self.toggle_btn.setToolTip('Expand panel')
            self.setFixedWidth(TOGGLE_BAR_WIDTH)

"""Tests for naturtag.widgets.layouts"""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QWidget
from shiboken6 import isValid

from naturtag.widgets.layouts import (
    CollapsiblePanel,
    GroupBoxLayout,
    HorizontalLayout,
    StylableWidget,
    VerticalLayout,
)


def _add_nested_items(layout) -> list[QLabel]:
    """Add a widget, and a child layout containing a widget and another nested layout"""
    labels = [QLabel('top'), QLabel('child'), QLabel('grandchild')]
    child_layout = HorizontalLayout()
    grandchild_layout = VerticalLayout()
    layout.addWidget(labels[0])
    layout.addLayout(child_layout)
    child_layout.addWidget(labels[1])
    child_layout.addLayout(grandchild_layout)
    grandchild_layout.addWidget(labels[2])
    return labels


@pytest.mark.parametrize('layout_cls', [VerticalLayout, GroupBoxLayout])
def test_clear__nested_layouts(qtbot, layout_cls):
    """Clearing a layout deletes widgets in nested child layouts, leaving no ghost widgets"""
    if layout_cls is GroupBoxLayout:
        layout = GroupBoxLayout('Group')
        parent = layout.box
    else:
        parent = QWidget()
        layout = layout_cls(parent)
    qtbot.addWidget(parent)
    labels = _add_nested_items(layout)

    layout.clear()

    # Deleted widgets are destroyed once the event loop processes deferred deletes
    qtbot.waitUntil(lambda: not any(isValid(label) for label in labels), timeout=1000)
    assert layout.count() == 0
    assert parent.findChildren(QLabel) == []


def test_clear__deletes_layout_items(qtbot):
    """Clearing a layout also deletes the layout items it removes (including spacers)"""
    parent = QWidget()
    qtbot.addWidget(parent)
    layout = HorizontalLayout(parent)
    layout.addWidget(QLabel('label'))
    layout.addStretch()
    items = [layout.itemAt(i) for i in range(layout.count())]

    layout.clear()

    assert not any(isValid(item) for item in items)


@pytest.mark.parametrize('widget_class', [StylableWidget, CollapsiblePanel])
def test_style_mixin__styled_background(qtbot, widget_class):
    widget = widget_class()
    qtbot.addWidget(widget)
    assert widget.testAttribute(Qt.WA_StyledBackground)


def test_style_mixin__positional_parent(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    child = StylableWidget(parent)
    assert child.parent() is parent

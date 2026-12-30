"""Tests for naturtag.widgets.layouts"""

import pytest
from PySide6.QtWidgets import QLabel, QWidget
from shiboken6 import isValid

from naturtag.widgets.layouts import GroupBoxLayout, HorizontalLayout, VerticalLayout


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

"""Tests for ToggleSwitch"""

import pytest
from PySide6.QtCore import QAbstractAnimation, QPropertyAnimation, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from naturtag.widgets.toggle_switch import ToggleSwitch


@pytest.fixture
def toggle_switch(qtbot):
    switch = ToggleSwitch()
    qtbot.addWidget(switch)
    return switch


@pytest.fixture
def restore_palette(qapp):
    """Test palette changes without an app stylesheet (which may override palette colors), and
    restore the original palette and stylesheet afterward
    """
    palette = QPalette(qapp.palette())
    stylesheet = qapp.styleSheet()
    qapp.setStyleSheet('')
    yield
    qapp.setPalette(palette)
    qapp.setStyleSheet(stylesheet)


def test_palette_change__updates_colors(toggle_switch, restore_palette):
    palette = QPalette(QApplication.instance().palette())
    palette.setColor(QPalette.Highlight, QColor('#123456'))
    QApplication.instance().setPalette(palette)
    QApplication.processEvents()  # Palette change events are posted

    assert toggle_switch._track_color[True].color() == QColor('#123456')
    assert toggle_switch._text_color[True] == QColor('#123456')


def test_click__animation_deleted_when_stopped(qtbot, toggle_switch):
    """The toggle animation is deleted after it finishes, instead of accumulating as children"""
    toggle_switch.show()
    qtbot.mouseClick(toggle_switch, Qt.LeftButton)
    (anim,) = toggle_switch.findChildren(QPropertyAnimation)
    assert anim.state() == QAbstractAnimation.Running
    assert toggle_switch.isChecked()

    qtbot.waitUntil(lambda: not toggle_switch.findChildren(QPropertyAnimation), timeout=1000)
    assert toggle_switch.offset == toggle_switch.width() - toggle_switch._base_offset

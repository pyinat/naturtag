from logging import getLogger
from typing import Union

import qdarktheme
from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QIcon, QPalette, QPixmap
from PySide6.QtWidgets import QApplication
from qtawesome import icon

from naturtag.constants import QSS_PATH, IconDimensions

CustomPalette = dict[QPalette.ColorRole, Union[str, tuple]]

PALEBLUE = '#80cfee'
PALEBLUE_DARK = '#62bee3'
YELLOWGREEN = '#9acd32'
YELLOWGREEN_DARK = '#82c32d'
AMBER = '#f5c518'
AMBER_DARK = '#b8900e'
RED = '#e53935'

# Colors and sizes for painted cards and thumbnails
PLACEHOLDER_COLOR = QColor(60, 60, 60)  #: Background for images that aren't loaded
SHADE_COLOR = QColor(0, 0, 0, 77)  #: Translucent shade for hover overlays and labels
DARK_SHADE_COLOR = QColor(0, 0, 0, 128)  #: Translucent background for icons
CARD_RADIUS = 6  #: Corner radius for cards and thumbnails

# SILVER = '#ada8b6'
# GRANITE = '#8b9f95'
# GRAYBLUE = '#3f71ac'
# CERULEAN = '#4059ad'
# UMBER = '#5f5449'
# LAVENDER = '#b4b4ff'
# VIOLET = '#2a1e5c'
# PRPL = '#c800c8'

logger = getLogger(__name__)

#: Rendered icon pixmaps, keyed by icon name, size, mode, pixel ratio, and color
_icon_pixmaps: dict[tuple, QPixmap] = {}


def fa_icon(icon_name, secondary: bool = False, color=None, **kwargs):
    """Get a FontAwesome icon, using a primary, secondary, or arbitrary color.

    Primary (default): palette highlight color
    Secondary: palette link color
    color: explicit color; skips palette lookup
    """
    color = _resolve_color(secondary, color)
    return icon(
        icon_name,
        color=color,
        color_disabled='gray',
        **kwargs,
    )


def fa_pixmap(
    icon_name: str,
    size: IconDimensions,
    *,
    secondary: bool = False,
    color=None,
    mode: QIcon.Mode = QIcon.Mode.Normal,
    dpr: float = 1.0,
) -> QPixmap:
    """Get a rendered FontAwesome icon pixmap. Pixmaps are cached, so widgets that show the same
    icon (or switch back and forth between icons) don't need to render it again.

    Args:
        icon_name: Icon name
        size: Icon size in device-independent pixels
        secondary: Use secondary color instead of primary color (see :py:func:`fa_icon`)
        color: Explicit color
        mode: Icon mode (normal, disabled, etc.)
        dpr: Device pixel ratio of the widget the icon will be shown on
    """
    width, height = (size, size) if isinstance(size, int) else size
    color = QColor(_resolve_color(secondary, color))
    key = (icon_name, width, height, color.name(QColor.HexArgb), mode, dpr)
    if (pixmap := _icon_pixmaps.get(key)) is None:
        pixmap = fa_icon(icon_name, color=color).pixmap(QSize(width, height), dpr, mode)
        _icon_pixmaps[key] = pixmap
    return pixmap


def _resolve_color(secondary: bool = False, color=None):
    """Get an explicit color, or the palette color for primary or secondary icons"""
    if color is not None:
        return color
    palette = QApplication.instance().palette()
    return palette.link().color() if secondary else palette.highlight().color()


def set_theme(dark_mode: bool = True):
    app = QApplication.instance()
    theme_str = 'dark' if dark_mode else 'light'
    logger.debug(f'Setting theme: {theme_str}')

    palette = qdarktheme.load_palette(theme_str)
    if dark_mode:
        palette = mod_dark_palette(palette)
    else:
        palette = mod_light_palette(palette)
    # Free icons rendered with the previous theme's colors
    _icon_pixmaps.clear()
    app.setPalette(palette)

    base_stylesheet = qdarktheme.load_stylesheet(theme=theme_str)
    with open(QSS_PATH) as f:
        extra_stylesheet = f.read()
    app.setStyleSheet(base_stylesheet + '\n' + extra_stylesheet)


# TODO: Update to use qdarktheme.setup_theme() from version 2
#   Requires strings for both color names and values?
def set_theme_2(dark_mode: bool = True):
    theme_str = 'dark' if dark_mode else 'light'
    logger.debug(f'Setting theme: {theme_str}')

    dark_palette = {
        'highlight': PALEBLUE,
        'link': YELLOWGREEN,  # Secondary highlight
        'link-visited': (46, 70, 94, 120),  # Hover/selection highlight
    }
    light_palette = {
        'highlight': PALEBLUE_DARK,
        'link': YELLOWGREEN,
        'link-visited': (181, 202, 244, 120),  # Hover/selection highlight
    }

    with open(QSS_PATH) as f:
        extra_stylesheet = f.read()
    qdarktheme.setup_theme(
        theme=theme_str,
        additional_qss=extra_stylesheet,
        custom_colors={'[dark]': dark_palette, '[light]': light_palette},
    )


def mod_dark_palette(palette: QPalette) -> QPalette:
    enabled: CustomPalette = {
        # QPalette.AlternateBase: (66, 66, 66),
        # QPalette.Base: (42, 42, 42),
        # QPalette.BrightText: (180, 180, 180),
        # QPalette.Button: (53, 53, 53),
        # QPalette.ButtonText: (180, 180, 180),
        # QPalette.Dark: (35, 35, 35),
        # QPalette.Highlight: (42, 130, 218),
        QPalette.Highlight: PALEBLUE,
        # QPalette.HighlightedText: (180, 180, 180),
        # QPalette.Light: (180, 180, 180),
        QPalette.Link: YELLOWGREEN,  # Secondary highlight
        QPalette.LinkVisited: (46, 70, 94, 120),  # Hover/selection highlight
        QPalette.PlaceholderText: AMBER,  # Tertiary highlight
        # QPalette.Midlight: (90, 90, 90),
        # QPalette.Shadow: (20, 20, 20),
        # QPalette.Text: (180, 180, 180),
        # QPalette.ToolTipBase: (53, 53, 53),
        # QPalette.ToolTipText: (180, 180, 180),
        # QPalette.Window: (53, 53, 53),
        # QPalette.WindowText: (180, 180, 180),
    }
    disabled: CustomPalette = {}
    return _modify_palette(palette, enabled, disabled)


def mod_light_palette(palette) -> QPalette:
    enabled: CustomPalette = {
        # QPalette.AlternateBase: (245, 245, 245),
        # QPalette.Base: (237, 237, 237),
        # QPalette.BrightText: (0, 0, 0),
        # QPalette.Button: (240, 240, 240),
        # QPalette.ButtonText: (0, 0, 0),
        # QPalette.Dark: (225, 225, 225),
        QPalette.Highlight: PALEBLUE_DARK,
        # QPalette.HighlightedText: (0, 0, 0),
        # QPalette.Light: (180, 180, 180),
        QPalette.Link: YELLOWGREEN,  # Secondary highlight
        QPalette.LinkVisited: (181, 202, 244, 120),  # Hover/selection highlight
        QPalette.PlaceholderText: AMBER_DARK,  # Tertiary highlight
        # QPalette.Midlight: (200, 200, 200),
        # QPalette.Shadow: (20, 20, 20),
        # QPalette.Text: (0, 0, 0),
        # QPalette.ToolTipBase: (240, 240, 240),
        # QPalette.ToolTipText: (0, 0, 0),
        # QPalette.Window: (240, 240, 240),
        # QPalette.WindowText: (0, 0, 0),
    }
    disabled: CustomPalette = {}
    return _modify_palette(palette, enabled, disabled)


def _modify_palette(palette: QPalette, enabled: CustomPalette, disabled: CustomPalette) -> QPalette:
    def _get_qcolor(color):
        return QColor(*color) if isinstance(color, tuple) else QColor(color)

    for role, color in enabled.items():
        palette.setColor(role, _get_qcolor(color))
    for role, color in disabled.items():
        palette.setColor(QPalette.Disabled, role, _get_qcolor(color))
    return palette

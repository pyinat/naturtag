"""This module contains utilities for the main UI controls:

* Toolbar
* Menu bar
* Global keyboard shortcuts
"""

from functools import partial
from logging import getLogger
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QSize, Qt, Signal, Slot
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QSizePolicy, QToolBar, QWidget

from naturtag.storage import Settings
from naturtag.widgets.style import fa_icon

HOME_DIR = str(Path.home())
logger = getLogger(__name__)


class Toolbar(QToolBar):
    """Contains all actions used by toolbar and menu bar.
    Action signals are connected in `app.py`.
    """

    def __init__(self, parent: QWidget, user_dirs: 'UserDirs'):
        super(Toolbar, self).__init__(parent)
        self.setIconSize(QSize(24, 24))
        self.user_dirs = user_dirs

        self.run_button = self.add_button(
            '&Run', tooltip='Apply tags to images', icon='fa5s.play', shortcut='Ctrl+R'
        )
        self.refresh_tags_button = self.add_button(
            'Refresh &tags',
            tooltip='Refresh previously tagged images with latest observation/taxon data',
            icon='msc.debug-rerun',
            shortcut='Ctrl+Shift+R',
        )
        self.addSeparator()
        self.open_button = self.add_button(
            '&Open', tooltip='Open images', icon='ri.image-add-fill', shortcut='Ctrl+O'
        )
        self.paste_button = self.add_button(
            '&Paste',
            tooltip='Paste photos or iNaturalist URLs',
            icon='fa5s.paste',
            shortcut='Ctrl+V',
        )
        self.clear_button = self.add_button(
            '&Clear', tooltip='Clear open images', icon='ei.remove', shortcut='Ctrl+X'
        )
        self.addSeparator()
        self.refresh_obs_button = self.add_button(
            '&Refresh observations',
            tooltip='Refresh observations with latest data from iNaturalist',
            icon='mdi.database-refresh',
            shortcut='F5',
        )

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.addWidget(spacer)
        self.fullscreen_button = self.add_button(
            '&Fullscreen',
            tooltip='Toggle fullscreen mode',
            icon='mdi.fullscreen',
            shortcut=Qt.Key_F11,
        )

        # Extra actions not added to the toolbar, but used by the menu
        self.open_app_dir_button = self.add_button(
            '&Open app directory',
            tooltip='Open application data/config directory',
            icon='mdi.folder-cog',
            visible=False,
        )
        self.reset_db_button = self.add_button(
            '&Reset database',
            tooltip='Reset local taxonomy & observation database',
            icon='mdi6.database-remove',
            visible=False,
        )
        self.settings_button = self.add_button(
            '&Settings',
            tooltip='Settings',
            icon='fa6s.gear',
            visible=False,
        )
        self.exit_button = self.add_button(
            '&Exit',
            tooltip='Exit to desktop',
            icon='mdi.exit-run',
            shortcut='Ctrl+Q',
            visible=False,
        )
        self.docs_button = self.add_button(
            '&Docs',
            tooltip='Open documentation',
            icon='fa5.question-circle',
            shortcut='F1',
            visible=False,
        )
        self.bug_report_button = self.add_button(
            '&Bug Report',
            tooltip='Report a bug on GitHub',
            icon='fa5s.bug',
            visible=False,
        )
        self.about_button = self.add_button(
            '&About',
            tooltip='Application information',
            icon='fa5s.info-circle',
            shortcut='Ctrl+F1',
            visible=False,
        )
        self.check_updates_button = self.add_button(
            'Check for &Updates',
            tooltip='Check for a newer version on GitHub',
            icon='mdi.update',
            visible=False,
        )

        # Add action to toggle toolbar visibility
        self.show_toolbar_button = self.toggleViewAction()
        self.show_toolbar_button.setText('Show &toolbar')
        self.show_toolbar_button.setShortcut('Ctrl+Shift+T')
        self.show_toolbar_button.setStatusTip('Show or hide the toolbar')

    def add_button(
        self,
        name: str,
        tooltip: str,
        icon: str,
        shortcut: Optional[str] = None,
        visible: bool = True,
    ) -> QAction:
        action = QAction(fa_icon(icon), name, self)
        if tooltip:
            action.setToolTip(tooltip)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        if visible:
            self.addAction(action)
        return action

    # TODO: Merge into init?
    def populate_menu(self, menu: QMenu):
        """Populate the application menu using actions defined on the toolbar"""
        file_menu = menu.addMenu('&File')
        file_menu.addAction(self.run_button)
        file_menu.addAction(self.refresh_tags_button)
        file_menu.addAction(self.open_button)

        file_menu.addMenu(self.user_dirs.favorite_dirs_submenu)
        file_menu.addMenu(self.user_dirs.recent_dirs_submenu)

        file_menu.addAction(self.refresh_obs_button)
        file_menu.addAction(self.paste_button)
        file_menu.addAction(self.clear_button)
        file_menu.addAction(self.exit_button)

        view_menu = menu.addMenu('&View')
        view_menu.addAction(self.fullscreen_button)
        view_menu.addAction(self.show_toolbar_button)

        tools_menu = menu.addMenu('&Tools')
        tools_menu.addAction(self.open_app_dir_button)
        tools_menu.addAction(self.reset_db_button)

        settings_menu = menu.addMenu('&Settings')
        settings_menu.addAction(self.settings_button)

        help_menu = menu.addMenu('&Help')
        help_menu.addAction(self.docs_button)
        help_menu.addAction(self.bug_report_button)
        help_menu.addAction(self.about_button)
        help_menu.addAction(self.check_updates_button)


class UserDirs(QObject):
    """Manages Recent and Favorite image directories (settings + menus)"""

    on_dir_open = Signal(Path)  # Request to open file chooser at a specific directory

    def __init__(self, settings: Settings):
        super().__init__()
        self.favorite_dirs: dict[Path, QAction] = {}
        self.favorite_dirs_submenu = QMenu('Open Favorites')
        self.favorite_dirs_submenu.setIcon(fa_icon('fa5.star'))

        self.recent_dirs: dict[Path, QAction] = {}
        self.recent_dirs_submenu = QMenu('Open Recent')
        self.recent_dirs_submenu.setIcon(fa_icon('mdi6.history'))

        # insertAction() requires a reference to another action to insert before
        self.last_opened_action = QAction()

        # Add action to top of favorites submenu to add a new favorite
        action = self.favorite_dirs_submenu.addAction(fa_icon('fa5.star'), 'Add a favorite')
        action.triggered.connect(self.choose_favorite_dir)
        action.setStatusTip('Add a new image directory to Favorites')
        action.setShortcut(QKeySequence('Ctrl+Shift+F'))
        self.favorite_dirs_submenu.addSeparator()

        # Populate directory submenus from settings
        self.settings = settings
        for image_dir in settings.favorite_image_dirs:
            self._add_favorite_action(image_dir)
        for image_dir in settings.recent_image_dirs[::-1]:
            self._add_recent_action(image_dir)

    def add_favorite_dir(self, image_dir: Path, write: bool = True) -> Optional[QAction]:
        """Add an image directory to Favorites (if not already added)

        Args:
            image_dir: Image directory to add
            write: Write settings to disk. Set to ``False`` to combine several changes into one
                write.
        """
        if action := self._add_favorite_action(image_dir):
            logger.debug(f'Adding favorite: {image_dir}')
            self.settings.add_favorite_dir(image_dir)
            if write:
                self.settings.write()
        return action

    def _add_favorite_action(self, image_dir: Path) -> Optional[QAction]:
        """Add an image directory to the Favorites submenu (if not already added)"""
        if image_dir in self.favorite_dirs:
            return None
        action = self.favorite_dirs_submenu.addAction(
            fa_icon('mdi.folder-star'),
            str(image_dir).replace(HOME_DIR, '~'),
        )
        action.triggered.connect(partial(self.open_or_remove_favorite_dir, image_dir))
        action.setStatusTip(f'Open images from {image_dir} (Ctrl-click to remove from favorites)')

        self.favorite_dirs[image_dir] = action
        return action

    def add_recent_dirs(self, paths: list[Path], save: bool = True):
        """Update recently used image directories in the menu and (optionally) settings

        Args:
            paths: Image or image directory paths
            save: Save directories to settings, and write settings to disk once for all of them
        """
        unique_image_dirs = {p.parent if p.is_file() else p for p in paths}
        for image_dir in unique_image_dirs:
            if save:
                self.add_recent_dir(image_dir, write=False)
            else:
                self._add_recent_action(image_dir)
        if save and unique_image_dirs:
            self.settings.write()

    def add_recent_dir(self, image_dir: Path, write: bool = True) -> Optional[QAction]:
        """Add an image directory to Recent (if not already added), or move it to the top

        Args:
            image_dir: Image directory to add
            write: Write settings to disk
        """
        self.settings.add_recent_dir(image_dir)
        if write:
            self.settings.write()
        return self._add_recent_action(image_dir)

    def _add_recent_action(self, image_dir: Path) -> Optional[QAction]:
        """Add an image directory to the top of the Recent submenu, or move it to the top if it's
        already there
        """
        # Move existing item to top of Recent submenu
        if image_dir in self.recent_dirs:
            self._move_to_top(image_dir)
            return None

        # Add new item to top of Recent submenu
        action = QAction(
            fa_icon('mdi6.folder-clock'),
            str(image_dir).replace(HOME_DIR, '~'),
        )
        if self.last_opened_action:
            self.recent_dirs_submenu.insertAction(self.last_opened_action, action)
        else:
            self.recent_dirs_submenu.addAction(action)
        action.setStatusTip(f'Open images from {image_dir} (Ctrl-click to add to favorites)')
        action.triggered.connect(partial(self.open_or_add_favorite_dir, image_dir))

        self.recent_dirs[image_dir] = action
        self.last_opened_action = action
        return action

    def choose_favorite_dir(self):
        """Open a file chooser to select a new favorite directory"""
        path = QFileDialog.getExistingDirectory(
            caption='Choose a directory to add:', dir=str(self.settings.start_image_dir)
        )
        if path:
            self.add_favorite_dir(Path(path))

    def _move_to_top(self, image_dir: Path):
        """Move an existing directory in history to the top of the submenu"""
        action = self.recent_dirs[image_dir]
        self.recent_dirs_submenu.removeAction(action)
        self.recent_dirs_submenu.insertAction(self.last_opened_action, action)
        self.last_opened_action = action

    def remove_favorite_dir(self, image_dir: Path, write: bool = True):
        """Remove an image directory from Favorites menu and settings

        Args:
            image_dir: Image directory to remove
            write: Write settings to disk. Set to ``False`` to combine several changes into one
                write.
        """
        logger.debug(f'Removing favorite: {image_dir}')
        self.settings.remove_favorite_dir(image_dir)
        if write:
            self.settings.write()
        if action := self.favorite_dirs.pop(image_dir, None):
            self.favorite_dirs_submenu.removeAction(action)

    def remove_recent_dir(self, image_dir: Path, write: bool = True):
        """Remove an image directory from Recent menu and settings

        Args:
            image_dir: Image directory to remove
            write: Write settings to disk. Set to ``False`` to combine several changes into one
                write.
        """
        self.settings.remove_recent_dir(image_dir)
        if write:
            self.settings.write()
        if action := self.recent_dirs.pop(image_dir, None):
            self.recent_dirs_submenu.removeAction(action)

    @Slot(Path)
    def open_or_add_favorite_dir(self, image_dir: Path):
        """Open a directory from the 'Open Recent' submenu, or Ctrl-click to add it as a favorite"""
        if QApplication.keyboardModifiers() == Qt.ControlModifier:
            self.add_favorite_dir(image_dir, write=False)
            self.remove_recent_dir(image_dir, write=False)
            self.settings.write()
        else:
            self.on_dir_open.emit(image_dir)

    @Slot(Path)
    def open_or_remove_favorite_dir(self, image_dir: Path):
        """Open a directory from the 'Open Favorites' submenu, or Ctrl-click to add it as a
        favorite"""
        if QApplication.keyboardModifiers() == Qt.ControlModifier:
            self.remove_favorite_dir(image_dir, write=False)
            self.add_recent_dir(image_dir, write=False)
            self.settings.write()
        else:
            self.on_dir_open.emit(image_dir)

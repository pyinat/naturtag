"""Main Qt app window and entry point"""

import sys
import threading
import traceback
import webbrowser
from datetime import datetime
from logging import getLogger
from typing import Optional

from PySide6.QtCore import QEvent, QEventLoop, QObject, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QCloseEvent,
    QDesktopServices,
    QIcon,
    QKeySequence,
    QPixmap,
    QPixmapCache,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QSplashScreen,
    QStatusBar,
    QTabWidget,
    QWidget,
)
from shiboken6 import isValid
from sqlalchemy.exc import OperationalError

from naturtag.app.controls import Toolbar, UserDirs
from naturtag.app.self_test import run_self_test
from naturtag.app.settings_menu import SettingsMenu
from naturtag.app.state_saver import StateSaver
from naturtag.app.threadpool import ThreadPool
from naturtag.constants import (
    APP_DIR,
    APP_ICON,
    APP_LOGO,
    ASSETS_DIR,
    BUG_REPORT_URL,
    DOCS_URL,
    REPO_URL,
)
from naturtag.controllers import ImageController, ObservationController, TaxonController
from naturtag.storage import ImageFetcher, Settings, iNatDbClient, setup
from naturtag.utils import check_for_update, get_version
from naturtag.widgets import (
    ResetDbDialog,
    VerticalLayout,
    WelcomeDialog,
    fa_icon,
    init_handler,
    set_theme,
)

# Provide an application group so Windows doesn't use the default 'python' icon
try:
    from ctypes import windll  # type: ignore

    windll.shell32.SetCurrentProcessExplicitAppUserModelID('pyinat.naturtag.app.1.0')
except ImportError:
    pass

logger = getLogger(__name__)


class NaturtagApp(QApplication):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setApplicationName('Naturtag')
        self.setApplicationVersion(get_version())
        self.setOrganizationName('pyinat')
        self.setDesktopFileName('naturtag')
        self.setWindowIcon(QIcon(QPixmap(str(APP_ICON))))

    def post_init(self):
        self.settings = Settings.read()
        self.log_handler = init_handler(
            self.settings.log_level,
            root_level=self.settings.log_level_external,
            logfile=self.settings.logfile,
        )

        # Run initial/post-update setup steps, if needed
        self.state = setup(self.settings.db_path)

        # Globally available application objects
        self.client = iNatDbClient(self.settings.db_path)
        self.img_fetcher = ImageFetcher(cache_path=self.settings.image_cache_path)
        self.threadpool = ThreadPool(num_workers=self.settings.num_workers)
        self.state_saver = StateSaver(self.state, self.threadpool, self.client.db_write_lock)
        self.user_dirs = UserDirs(self.settings)
        # In-memory cache for remote images (in KB)
        QPixmapCache.setCacheLimit(64 * 1024)
        install_excepthook()

    def shut_down(self):
        """Drop any tasks that were queued while closing, let running tasks (like metadata writes)
        finish, and then save app state. The window is already closed, so this doesn't block the GUI.
        """
        self.threadpool.cancel()
        self.threadpool.wait_for_done()
        try:
            self.state.write()
        # The database may be locked by another process
        except OperationalError:
            logger.warning('Failed to save app state:', exc_info=True)


class MainWindow(QMainWindow):
    def __init__(self, app: NaturtagApp):
        super().__init__()
        self.setWindowTitle('Naturtag')
        self.resize(*app.state.window_size)
        self.app = app

        # Controllers
        self.image_controller = ImageController()
        self.taxon_controller = TaxonController()
        self.observation_controller = ObservationController()
        self._init_settings_menu()

        # Connect controllers and their widgets to statusbar info
        self.image_controller.on_message.connect(self.info)
        self.image_controller.gallery.on_message.connect(self.info)
        self.taxon_controller.on_message.connect(self.info)
        self.observation_controller.on_message.connect(self.info)

        # Tabs
        self.tabs = QTabWidget()
        self.tabs.setIconSize(QSize(24, 24))
        idx = self.tabs.addTab(self.image_controller, fa_icon('fa6s.camera'), 'Photos')
        self.tabs.setTabToolTip(idx, 'Add and tag local photos')
        idx = self.tabs.addTab(self.taxon_controller, fa_icon('fa5s.spider'), 'Taxonomy')
        self.tabs.setTabToolTip(idx, 'Browse and search taxonomy')
        idx = self.tabs.addTab(
            self.observation_controller, fa_icon('fa5s.binoculars'), 'Observations'
        )
        self.tabs.setTabToolTip(idx, 'Browse your recent observations')

        # Root layout: tabs + progress bar
        self.root_widget = QWidget()
        self.root = VerticalLayout(self.root_widget)
        self.root.addWidget(self.tabs)
        self.root.addWidget(self.app.threadpool.progress)
        self.setCentralWidget(self.root_widget)

        # Optionally show Logs tab
        self.log_tab_idx = self.tabs.addTab(
            self.app.log_handler.widget, fa_icon('ph.file-text'), 'Logs'
        )
        self.tabs.setTabVisible(self.log_tab_idx, self.app.settings.show_logs)
        self.tabs.setTabToolTip(self.log_tab_idx, 'View application logs')

        # Photos tab: view taxon and switch tab
        self.image_controller.gallery.on_view_taxon_id.connect(
            self.taxon_controller.display_taxon_by_id
        )
        self.image_controller.gallery.on_view_taxon_id.connect(self.switch_tab_taxa)
        self.image_controller.on_view_taxon_id.connect(self.taxon_controller.display_taxon_by_id)
        self.image_controller.on_view_taxon_id.connect(self.switch_tab_taxa)

        # Photos tab: view observation and switch tab
        self.image_controller.gallery.on_view_observation_id.connect(
            self.observation_controller.display_observation_by_id
        )
        self.image_controller.gallery.on_view_observation_id.connect(self.switch_tab_observations)
        self.image_controller.on_view_observation_id.connect(
            self.observation_controller.display_observation_by_id
        )
        self.image_controller.on_view_observation_id.connect(self.switch_tab_observations)

        # Taxonomy tab: View observation and switch tab
        # self.taxon_controller.taxon_info.on_view_observations.connect(
        #     lambda obs: self.observation_controller.display_observation(obs, notify=False)
        # )
        # self.taxon_controller.taxon_info.on_view_observations.connect(self.switch_tab_observations)

        # Taxonomy tab: Select taxon for tagging and switch to Photos tab
        self.taxon_controller.taxon_info.on_select.connect(self.image_controller.select_taxon)
        self.taxon_controller.taxon_info.on_select.connect(
            lambda: self.tabs.setCurrentWidget(self.image_controller)
        )

        # Observations tab: View taxon and switch tab
        self.observation_controller.obs_info.on_view_taxon.connect(
            lambda taxon: self.taxon_controller.display_taxon(taxon, notify=False)
        )
        self.observation_controller.obs_info.on_view_taxon.connect(self.switch_tab_taxa)
        self.observation_controller.obs_info.on_view_taxon_by_id.connect(
            lambda taxon: self.taxon_controller.display_taxon_by_id(taxon)
        )
        self.observation_controller.obs_info.on_view_taxon_by_id.connect(self.switch_tab_taxa)

        # Observations tab: Select observation for tagging and switch to Photos tab
        self.observation_controller.obs_info.on_select.connect(
            self.image_controller.select_observation
        )
        self.observation_controller.obs_info.on_select.connect(
            lambda: self.tabs.setCurrentWidget(self.image_controller)
        )

        # Connect file picker <--> recent/favorite dirs
        self.image_controller.gallery.on_load_images.connect(self.app.user_dirs.add_recent_dirs)
        self.app.user_dirs.on_dir_open.connect(self.image_controller.gallery.load_file_dialog)

        # Toolbar actions
        self.toolbar = Toolbar(self, self.app.user_dirs)
        self.toolbar.run_button.triggered.connect(self.image_controller.run)
        self.toolbar.refresh_tags_button.triggered.connect(self.image_controller.refresh)
        self.toolbar.open_button.triggered.connect(self.image_controller.gallery.load_file_dialog)
        self.toolbar.paste_button.triggered.connect(self.image_controller.paste)
        self.toolbar.clear_button.triggered.connect(self.image_controller.clear)
        self.toolbar.refresh_obs_button.triggered.connect(self.observation_controller.refresh)
        self.toolbar.fullscreen_button.triggered.connect(self.toggle_fullscreen)
        self.toolbar.reset_db_button.triggered.connect(self.reset_db)
        self.toolbar.open_app_dir_button.triggered.connect(self.open_app_dir)
        self.toolbar.settings_button.triggered.connect(self.show_settings)
        # Close the window instead of quitting directly, so closeEvent() can check for pending writes
        self.toolbar.exit_button.triggered.connect(self.close)
        self.toolbar.docs_button.triggered.connect(self.open_docs)
        self.toolbar.about_button.triggered.connect(self.open_about)
        self.toolbar.check_updates_button.triggered.connect(self.check_for_updates)
        self.toolbar.bug_report_button.triggered.connect(self.open_bug_report)

        # Menu bar and status bar
        self.toolbar.populate_menu(self.menuBar())
        self.addToolBar(self.toolbar)
        self.statusbar = QStatusBar(self)
        self.setStatusBar(self.statusbar)
        # self.status_widget = QLabel('This is a status widget')
        # self.statusbar.addWidget(self.status_widget)
        # self.status_widget.setAttribute(Qt.WA_TransparentForMouseEvents)

        # Load any valid image paths provided on command line (or from drag & drop)
        self.image_controller.gallery.load_images(
            [a for a in sys.argv if not (a == __file__ or a.endswith('.exe'))]
        )

        # Debug
        if self.app.settings.debug:
            QShortcut(QKeySequence('F9'), self).activated.connect(self.reload_qss)
            demo_images = list((ASSETS_DIR / 'demo_images').glob('*.jpg'))
            self.image_controller.gallery.load_images(demo_images)  # type: ignore
            self.observation_controller.display_observation_by_id(56830941)

    def check_first_run(self):
        """On the user's first run, show the welcome/download dialog"""
        if self.app.settings.username or self.app.settings.disable_obs_sync:
            return

        dialog = WelcomeDialog(self, self.app, self.observation_controller)
        dialog.exec()
        dialog.deleteLater()

    def closeEvent(self, event: Optional[QCloseEvent]):
        """Stop background workers and save settings before closing the app. Also close any other
        top-level windows (settings, fullscreen image viewers), so the app can quit after the last
        one is closed.

        If photo metadata is still being written, ask before closing. Tasks that are already running
        are allowed to finish after the window is closed, and then app state is saved; see
        :py:meth:`.NaturtagApp.shut_down`.
        """
        if not self._confirm_close():
            if event is not None:
                event.ignore()
            return
        self.image_controller.stop_writes()
        self.app.threadpool.cancel()
        self.app.settings.write()
        for widget in QApplication.topLevelWidgets():
            if widget is not self and widget.isVisible():
                widget.close()

    def _confirm_close(self) -> bool:
        """If there are pending metadata writes, ask whether to quit anyway"""
        if not (pending := self.image_controller.pending_writes):
            return True
        response = QMessageBox.question(
            self,
            'Quit?',
            f'Metadata is still being written to photos ({pending} writes pending). Quit anyway?',
        )
        return response == QMessageBox.Yes

    def info(self, message: str, timeout: int = 3000):
        """Show a message both in the status bar and in the logs"""
        self.statusbar.showMessage(message, timeout)
        logger.info(message)

    def mousePressEvent(self, event):
        """Deselect focus from text edit fields when clicking anywhere else on the window"""
        focused_widget = QApplication.focusWidget()
        if isinstance(focused_widget, QLineEdit):
            focused_widget.clearFocus()
        super().mousePressEvent(event)

    def open_app_dir(self):
        """Open the native file explorer to the app data/config dir"""
        url = QUrl.fromLocalFile(str(APP_DIR))
        QDesktopServices.openUrl(url)

    def open_bug_report(self):
        """Open the GitHub bug report template in a web browser"""
        webbrowser.open(BUG_REPORT_URL)

    def open_docs(self):
        """Open the documentation in a web browser"""
        webbrowser.open(DOCS_URL)

    def check_for_updates(self):
        """Check GitHub for a newer release and show the result in a dialog."""
        dialog = QMessageBox(self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setWindowTitle('Check for Updates')
        dialog.setTextFormat(Qt.RichText)
        dialog.setText('Checking for updates...')
        dialog.setStandardButtons(QMessageBox.Cancel)
        dialog.show()

        def on_result(result: tuple[str, str] | None):
            if not isValid(dialog):
                return
            if result is not None:
                latest, url = result
                dialog.setText(
                    f'Naturtag <b>v{latest}</b> is available.'
                    f'<br/><br/><a href="{url}">View release on GitHub</a>'
                )
            else:
                dialog.setText(f"You're running the latest version (v{self.app.state.version}).")
            dialog.setStandardButtons(QMessageBox.Ok)

        def on_error(exc: Exception):
            if not isValid(dialog):
                return
            logger.warning('Update check failed:', exc_info=exc)
            dialog.setText('Could not check for updates. Please check your internet connection.')
            dialog.setStandardButtons(QMessageBox.Ok)

        self.app.threadpool.schedule(check_for_update, on_result=on_result, on_error=on_error)

    def open_about(self):
        """Show an About dialog with basic app information"""
        about = QMessageBox(self)
        about.setIconPixmap(QPixmap(str(APP_ICON)))
        about.setTextFormat(Qt.RichText)

        repo_link = f"<a href='{REPO_URL}'>{REPO_URL}</a>"
        license_link = f"<a href='{REPO_URL}/LICENSE'>MIT License</a>"
        attribution = f'Ⓒ {datetime.now().year} Jordan Cook, {license_link}'
        data_dir = self.app.settings.data_dir
        app_dir_link = f"<a href='file://{data_dir}'>{data_dir}</a>"

        about.setText(
            f'<b>Naturtag v{self.app.state.version}</b><br/>'
            f'{attribution}'
            f'<br/>Source: {repo_link}'
            f'<br/>User data directory: {app_dir_link}'
        )
        about.exec()

    def reload_qss(self):
        """Reload Qt stylesheet"""
        set_theme(dark_mode=self.app.settings.dark_mode)

    def reset_db(self):
        """Reset the database. This isn't allowed during an observation sync, which is still
        writing to the database. Thumbnail pre-caching, which reads from it, is stopped.
        """
        if self.observation_controller.sync_in_progress:
            self.info('Observation sync in progress; reset the database after it finishes')
            return
        response = QMessageBox.question(
            self,
            'Reset database?',
            'This will delete all observation and taxonomy data saved in the local database. Continue?',
        )
        if response != QMessageBox.Yes:
            return

        self.observation_controller.cancel_precache()
        # setup() saves its own copy of the app state, but the GUI keeps using (and saving) the
        # live one, so it must be updated too. If the reset fails, setup runs again on next startup.
        self.app.state.setup_complete = False
        self.app.state.reset_obs_sync()
        dialog = ResetDbDialog(self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.show()

        def on_result(result):
            if isValid(dialog):
                dialog.on_result(result)
            if isValid(self):
                self.app.state.setup_complete = True
                self.app.state_saver.save()
                self.observation_controller.refresh()

        def on_error(exc: Exception):
            if isValid(dialog):
                dialog.on_error(exc)

        def reset():
            # Tasks that are still running (like taxon lookups) can't save records while tables
            # are being replaced
            with self.app.client.db_write_lock:
                return setup(db_path=self.app.settings.db_path, overwrite=True)

        self.app.threadpool.schedule(
            reset,
            on_result=on_result,
            on_error=on_error,
        )

    def _init_settings_menu(self):
        """Create (or recreate) the settings menu and connect its signals."""
        if hasattr(self, 'settings_menu'):
            self.settings_menu.deleteLater()
        self.settings_menu = SettingsMenu()
        self.settings_menu.on_message.connect(self.info)
        self.settings_menu.all_ranks.on_click.connect(self.taxon_controller.search.reset_ranks)
        self.settings_menu.dark_mode.on_click.connect(set_theme)
        self.settings_menu.show_logs.on_click.connect(self.toggle_log_tab)
        # TODO: enable along with the precache_thumbnails setting in SettingsMenu
        # self.settings_menu.precache_thumbnails.on_click.connect(
        #     self._on_precache_thumbnails_toggle
        # )

    def show_settings(self):
        """Show the settings menu. If it's not already open, first reload settings from disk and
        rebuild the menu.
        """
        if self.settings_menu.isVisible():
            self.settings_menu.raise_()
            self.settings_menu.activateWindow()
            return
        self.app.settings.reload()
        self._init_settings_menu()
        self.settings_menu.show()

    def _on_precache_thumbnails_toggle(self, checked: bool):
        """Trigger thumbnail pre-cache when user enables the setting."""
        if checked:
            self.observation_controller.start_precache_when_ready()

    def switch_tab_observations(self):
        self.tabs.setCurrentWidget(self.observation_controller)

    def switch_tab_taxa(self):
        self.tabs.setCurrentWidget(self.taxon_controller)

    def switch_tab_photos(self):
        self.tabs.setCurrentWidget(self.image_controller)

    def toggle_fullscreen(self) -> bool:
        """Toggle fullscreen, and change icon for toolbar fullscreen button"""
        if not self.isFullScreen():
            # Preserve all original flags instead of replacing them
            self._flags = self.windowFlags()
            self.setWindowFlags(self._flags | Qt.WindowType_Mask)
            self.showFullScreen()
            self.toolbar.fullscreen_button.setIcon(fa_icon('mdi.fullscreen-exit'))
        else:
            self.setWindowFlags(self._flags)
            self.showNormal()
            self.toolbar.fullscreen_button.setIcon(fa_icon('mdi.fullscreen'))
        return self.isFullScreen()

    def toggle_log_tab(self, checked: bool = True):
        self.tabs.setTabVisible(self.log_tab_idx, checked)


_showing_error = False  #: An error dialog is open; used to avoid stacking dialogs


def install_excepthook():
    """Install a custom sys.excepthook that logs unhandled exceptions and shows a dialog.

    Exceptions raised outside of the main (GUI) thread, or while an error dialog is already open,
    are only logged.
    """
    _default_hook = sys.excepthook

    def excepthook(exc_type, exc_value, exc_tb):
        global _showing_error
        if issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
            _default_hook(exc_type, exc_value, exc_tb)
            return
        logger.critical('Unhandled exception', exc_info=(exc_type, exc_value, exc_tb))
        if _showing_error or threading.current_thread() is not threading.main_thread():
            return

        msg = ''.join(traceback.format_exception(exc_type, exc_value, exc_tb))
        dialog = QMessageBox(QApplication.activeWindow())
        dialog.setIcon(QMessageBox.Critical)
        dialog.setWindowTitle('Unexpected Error')
        dialog.setText(f'An unexpected error occurred:\n\n{exc_value}')
        dialog.setDetailedText(msg)
        _showing_error = True
        try:
            dialog.exec()
        finally:
            _showing_error = False

    sys.excepthook = excepthook


class _ExposeFilter(QObject):
    """Event filter that quits an event loop when a window is exposed"""

    def __init__(self, loop: QEventLoop):
        super().__init__()
        self.loop = loop

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Expose:
            self.loop.quit()
        return False


def wait_for_expose(widget: QWidget, timeout_ms: int = 500):
    """Run the event loop until a top-level widget is actually exposed (visible on screen), or
    until a timeout. Some platforms (like offscreen) may never send an expose event.
    """
    window = widget.windowHandle()
    if window is None or window.isExposed():
        return

    loop = QEventLoop()
    expose_filter = _ExposeFilter(loop)
    window.installEventFilter(expose_filter)
    QTimer.singleShot(timeout_ms, loop.quit)  # Fallback timeout
    try:
        loop.exec()
    finally:
        window.removeEventFilter(expose_filter)


def main():
    if '--version' in sys.argv:
        print(f'naturtag v{get_version()}')
        sys.exit(0)
    if '--self-test' in sys.argv:
        sys.exit(run_self_test())

    app = NaturtagApp(sys.argv)
    splash = QSplashScreen(QPixmap(str(APP_LOGO)).scaledToHeight(512))
    splash.show()
    # Otherwise the splash screen won't be painted until setup() finishes
    wait_for_expose(splash)

    app.post_init()
    set_theme(dark_mode=app.settings.dark_mode)
    window = MainWindow(app)
    window.show()
    splash.finish(window)
    window.check_first_run()
    exit_code = app.exec()
    app.shut_down()
    sys.exit(exit_code)


if __name__ == '__main__':
    main()

"""Tests for MainWindow."""

import sys
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, PropertyMock, call, patch

import pytest
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent, QWindow
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QMessageBox, QWidget
from sqlalchemy.exc import OperationalError

from naturtag.app.app import (
    MainWindow,
    NaturtagApp,
    install_excepthook,
    main,
    wait_for_expose,
)
from naturtag.app.controls import UserDirs
from naturtag.controllers import ImageController, ObservationController
from naturtag.controllers.observation_controller import PRECACHE_GROUP
from naturtag.storage import Settings


def test_main__version(capsys):
    with pytest.raises(SystemExit) as exc_info:
        with patch('sys.argv', ['naturtag', '--version']):
            main()
    assert exc_info.value.code == 0
    assert 'naturtag v' in capsys.readouterr().out


@pytest.mark.parametrize('result', [0, 1])
def test_main__self_test(result):
    with (
        patch('sys.argv', ['naturtag', '--self-test']),
        patch('naturtag.app.app.run_self_test', return_value=result),
        pytest.raises(SystemExit) as exc_info,
    ):
        main()
    assert exc_info.value.code == result


@patch('naturtag.app.app.set_theme')
@patch('naturtag.app.app.wait_for_expose')
@patch('naturtag.app.app.QSplashScreen')
@patch('naturtag.app.app.MainWindow')
def test_main__shut_down(_window, _splash, _expose, _theme, qapp):
    """After the window is closed, the app is shut down before exiting"""
    app = MagicMock()
    app.exec.return_value = 0
    with (
        patch('sys.argv', ['naturtag']),
        patch('naturtag.app.app.NaturtagApp', return_value=app),
        pytest.raises(SystemExit) as exc_info,
    ):
        main()

    assert exc_info.value.code == 0
    assert app.mock_calls[-2:] == [call.exec(), call.shut_down()]


@pytest.fixture
def window(qtbot, mock_app):
    win = MainWindow(mock_app)
    qtbot.addWidget(win)
    return win


def test_init__tabs(window):
    tab_labels = [window.tabs.tabText(i) for i in range(window.tabs.count())]
    assert 'Photos' in tab_labels
    assert 'Taxonomy' in tab_labels
    assert 'Observations' in tab_labels


def test_init__log_tab_visible(qtbot, mock_app):
    """Log tab is visible when show_logs is True in settings."""
    mock_app.settings.show_logs = True
    win = MainWindow(mock_app)
    qtbot.addWidget(win)

    assert win.tabs.isTabVisible(win.log_tab_idx)


def test_toggle_log_tab(window):
    """toggle_log_tab shows and hides the log tab."""
    assert not window.tabs.isTabVisible(window.log_tab_idx)

    window.toggle_log_tab(True)
    assert window.tabs.isTabVisible(window.log_tab_idx)

    window.toggle_log_tab(False)
    assert not window.tabs.isTabVisible(window.log_tab_idx)


def test_info(window):
    """info() shows message in the status bar."""
    window.info('Test message', timeout=1000)
    assert window.statusbar.currentMessage() == 'Test message'


@pytest.mark.parametrize(
    'method, controller_attr',
    [
        ('switch_tab_observations', 'observation_controller'),
        ('switch_tab_taxa', 'taxon_controller'),
        ('switch_tab_photos', 'image_controller'),
    ],
    ids=['observations', 'taxa', 'photos'],
)
def test_switch_tab(window, method, controller_attr):
    getattr(window, method)()
    assert window.tabs.currentWidget() is getattr(window, controller_attr)


def test_toggle_fullscreen(window):
    """toggle_fullscreen saves window flags and attempts to enter fullscreen.

    Note: isFullScreen() always returns False on the offscreen QPA platform,
    so we verify the method runs and saves the original window flags.
    """
    assert not window.isFullScreen()
    assert not hasattr(window, '_flags')
    window.toggle_fullscreen()
    assert hasattr(window, '_flags')


@pytest.mark.parametrize(
    'username, disable_obs_sync',
    [
        ('testuser', False),
        ('', True),
    ],
    ids=['username_set', 'disable_obs_sync'],
)
def test_check_first_run__skipped(window, mock_app, username, disable_obs_sync):
    """No dialog shown when username is set or obs sync is disabled."""
    mock_app.settings.username = username
    mock_app.settings.disable_obs_sync = disable_obs_sync

    with patch('naturtag.app.app.WelcomeDialog') as mock_dialog_cls:
        window.check_first_run()

    mock_dialog_cls.assert_not_called()


def test_check_first_run__shows_dialog(window, mock_app):
    """WelcomeDialog is shown when username is empty and obs sync is not disabled."""
    mock_app.settings.username = ''
    mock_app.settings.disable_obs_sync = False

    with patch('naturtag.app.app.WelcomeDialog') as mock_dialog_cls:
        window.check_first_run()

    mock_dialog_cls.assert_called_once()
    mock_dialog_cls.return_value.exec.assert_called_once()


@patch('naturtag.app.app.ResetDbDialog')
@patch('naturtag.app.app.QMessageBox.question', return_value=QMessageBox.Yes)
@patch.object(ObservationController, 'refresh')
def test_reset_db(mock_refresh, _mock_question, _mock_dialog, window, mock_app):
    """Confirming stops thumbnail pre-caching, resets the live app state, and schedules setup().
    Only on success is setup marked as complete, before observations are refreshed.
    """
    window.observation_controller._sync_in_progress = False
    mock_app.threadpool.schedule.reset_mock()
    mock_app.threadpool.cancel.reset_mock()
    window.reset_db()

    mock_app.threadpool.cancel.assert_called_once_with(PRECACHE_GROUP)
    mock_app.threadpool.schedule.assert_called_once()
    mock_app.state.reset_obs_sync.assert_called_once()
    assert mock_app.state.setup_complete is False
    mock_app.state_saver.save.assert_not_called()

    calls: list[tuple[str, bool]] = []
    mock_app.state_saver.save.side_effect = lambda: calls.append(
        ('write', mock_app.state.setup_complete)
    )
    mock_refresh.side_effect = lambda: calls.append(('refresh', mock_app.state.setup_complete))
    mock_app._futures[-1].on_result.emit(None)
    assert calls == [('write', True), ('refresh', True)]


@patch('naturtag.app.app.ResetDbDialog')
@patch('naturtag.app.app.QMessageBox.question', return_value=QMessageBox.Yes)
def test_reset_db__write_lock(_mock_question, _mock_dialog, window, mock_app):
    """Other tasks can't save to the database while it's being reset"""
    lock = mock_app.client.db_write_lock = threading.Lock()
    window.observation_controller._sync_in_progress = False
    window.reset_db()

    with patch('naturtag.app.app.setup', side_effect=lambda **_: lock.locked()) as mock_setup:
        assert mock_app._futures[-1].run() is True
    mock_setup.assert_called_once_with(db_path=mock_app.settings.db_path, overwrite=True)
    assert not lock.locked()


@patch('naturtag.app.app.ResetDbDialog')
@patch('naturtag.app.app.QMessageBox.question', return_value=QMessageBox.Yes)
@patch.object(ObservationController, 'refresh')
def test_reset_db__error(mock_refresh, _mock_question, _mock_dialog, window, mock_app):
    """If a reset fails, setup stays incomplete, so it runs again on the next startup"""
    window.observation_controller._sync_in_progress = False
    window.reset_db()
    mock_app._futures[-1].on_error.emit(OSError('disk full'))

    assert mock_app.state.setup_complete is False
    mock_refresh.assert_not_called()


@patch('naturtag.app.app.QMessageBox.question', return_value=QMessageBox.Yes)
def test_reset_db__sync_in_progress(mock_question, window, mock_app):
    """Reset isn't allowed while an observation sync is still writing to the database"""
    window.observation_controller._sync_in_progress = True
    mock_app.threadpool.schedule.reset_mock()
    window.reset_db()

    mock_question.assert_not_called()
    mock_app.threadpool.schedule.assert_not_called()


@patch('naturtag.app.app.QMessageBox.question', return_value=QMessageBox.No)
def test_reset_db__cancelled(mock_question, window, mock_app):
    """Declining the confirmation dialog does not schedule any work."""
    window.observation_controller._sync_in_progress = False
    mock_app.threadpool.schedule.reset_mock()
    window.reset_db()

    mock_question.assert_called_once()
    mock_app.threadpool.schedule.assert_not_called()


def test_close_event(window, mock_app):
    """closeEvent saves settings, without waiting for running tasks. App state is saved later, in
    NaturtagApp.shut_down().
    """
    with patch.object(Settings, 'write') as mock_write:
        window.closeEvent(None)

    mock_write.assert_called_once()
    mock_app.state_saver.save.assert_not_called()
    mock_app.threadpool.cancel.assert_called_once()
    mock_app.threadpool.wait_for_done.assert_not_called()


def test_close_event__other_windows(window, mock_app, qtbot):
    """Any other open windows are also closed"""
    other_window = QWidget()
    qtbot.addWidget(other_window)
    window.show()
    other_window.show()

    assert window.close() is True
    assert not other_window.isVisible()


@pytest.mark.parametrize('locked', [False, True])
def test_shut_down(mock_app, locked):
    """Queued tasks are dropped, and app state is saved after running tasks finish. If it
    can't be saved, the app still exits.
    """
    calls = MagicMock()
    mock_app.threadpool = calls.threadpool
    mock_app.state = calls.state
    if locked:
        calls.state.write.side_effect = OperationalError(
            'DELETE FROM app_state', {}, Exception('database is locked')
        )

    NaturtagApp.shut_down(mock_app)

    assert calls.mock_calls == [
        call.threadpool.cancel(),
        call.threadpool.wait_for_done(),
        call.state.write(),
    ]


@pytest.mark.parametrize(
    'pending, response, should_close',
    [(0, None, True), (3, QMessageBox.Yes, True), (3, QMessageBox.No, False)],
    ids=['no_pending_writes', 'confirmed', 'declined'],
)
def test_close_event__pending_writes(window, mock_app, pending, response, should_close):
    """With pending metadata writes, closing asks for confirmation first"""
    event = QCloseEvent()
    with (
        patch.object(
            ImageController, 'pending_writes', new_callable=PropertyMock, return_value=pending
        ),
        patch.object(ImageController, 'stop_writes') as mock_stop,
        patch('naturtag.app.app.QMessageBox.question', return_value=response) as mock_question,
        patch.object(Settings, 'write'),
    ):
        window.closeEvent(event)

    assert mock_question.called == bool(pending)
    assert event.isAccepted() == should_close
    assert mock_stop.called == should_close
    assert mock_app.threadpool.cancel.called == should_close


def test_exit_button__checks_pending_writes(window, qtbot):
    """The Exit action closes the window (instead of quitting directly), so pending writes are
    checked
    """
    window.show()
    with (
        patch.object(ImageController, 'pending_writes', new_callable=PropertyMock, return_value=1),
        patch(
            'naturtag.app.app.QMessageBox.question', return_value=QMessageBox.No
        ) as mock_question,
    ):
        window.toolbar.exit_button.trigger()

    mock_question.assert_called_once()
    assert window.isVisible()


def test_post_init__installs_excepthook(mock_app):
    """post_init() replaces sys.excepthook with a custom handler."""
    assert sys.excepthook is not sys.__excepthook__


def test_excepthook__logs_and_shows_dialog():
    """Custom excepthook logs critical and shows a QMessageBox for unhandled exceptions."""
    install_excepthook()
    hook = sys.excepthook

    with (
        patch('naturtag.app.app.logger') as mock_logger,
        patch('naturtag.app.app.QMessageBox') as mock_msgbox,
    ):
        try:
            raise RuntimeError('boom')
        except RuntimeError:
            hook(*sys.exc_info())

    args, kwargs = mock_logger.critical.call_args
    assert args == ('Unhandled exception',)
    assert kwargs['exc_info'][0] is RuntimeError
    mock_msgbox.return_value.exec.assert_called_once()
    assert 'boom' in mock_msgbox.return_value.setText.call_args[0][0]


def test_excepthook__passthrough_for_keyboard_interrupt():
    """KeyboardInterrupt is forwarded to the default hook, not shown as a dialog."""
    mock_default = MagicMock()
    with patch.object(sys, 'excepthook', mock_default):
        install_excepthook()
        hook = sys.excepthook

    exc = KeyboardInterrupt()
    hook(KeyboardInterrupt, exc, None)

    mock_default.assert_called_once_with(KeyboardInterrupt, exc, None)


# --- Settings ---


def test_show_settings__reloads_in_place(window, mock_app):
    """show_settings() keeps the same Settings object, and picks up changes made on disk"""
    settings = mock_app.settings
    on_disk = Settings(path=settings.path)
    on_disk.username = 'changed_on_disk'
    on_disk.write()

    window.show_settings()

    assert mock_app.settings is settings
    assert settings.username == 'changed_on_disk'
    window.settings_menu.hide()


def test_show_settings__already_open(window, mock_app):
    """Showing settings while already open keeps the same editor and unsaved values"""
    mock_app.settings.write()
    window.show_settings()
    settings_menu = window.settings_menu
    username_input = settings_menu.findChildren(QLineEdit)[0]
    username_input.setText('unsaved_user')

    window.show_settings()

    assert window.settings_menu is settings_menu
    assert username_input.text() == 'unsaved_user'
    assert mock_app.settings.username == 'unsaved_user'
    settings_menu.hide()


def test_show_settings__no_parentless_widgets(window, qtbot):
    """Rebuilding the settings menu doesn't leave any other widgets without a parent"""

    def parentless_widgets() -> set[QWidget]:
        # Top-level widgets also include popups (like combo box lists) that have a parent
        return {w for w in QApplication.topLevelWidgets() if w.parentWidget() is None}

    window.show_settings()
    window.settings_menu.hide()
    old_menu = window.settings_menu
    before = parentless_widgets()

    window.show_settings()
    window.settings_menu.hide()
    qtbot.waitUntil(lambda: not shiboken6.isValid(old_menu), timeout=1000)

    assert parentless_widgets() - before == {window.settings_menu}


@pytest.fixture
def user_dirs(qapp, tmp_path):
    settings = Settings(path=tmp_path / 'settings.yml')
    settings.favorite_image_dirs = [tmp_path / 'fav']
    settings.recent_image_dirs = [tmp_path / 'recent']
    settings.write()
    return UserDirs(Settings.read(settings.path))


def _count_writes(settings: Settings):
    """Count settings writes, while still writing to disk"""
    return patch.object(Settings, 'write', autospec=True, side_effect=Settings.write)


def _assert_dirs(user_dirs: UserDirs, favorites: list[Path], recent: list[Path]):
    """Check menus, settings in memory, and settings on disk"""
    settings = user_dirs.settings
    assert list(user_dirs.favorite_dirs) == favorites
    assert set(user_dirs.recent_dirs) == set(recent)
    assert settings.favorite_image_dirs == favorites
    assert settings.recent_image_dirs == recent
    assert settings.path is not None
    on_disk = Settings.read(settings.path)
    assert on_disk.favorite_image_dirs == favorites
    assert on_disk.recent_image_dirs == recent


def test_user_dirs__init_does_not_write(qapp, tmp_path):
    settings = Settings(path=tmp_path / 'settings.yml')
    settings.recent_image_dirs = [tmp_path / 'a', tmp_path / 'b']
    with _count_writes(settings) as mock_write:
        UserDirs(settings)
    mock_write.assert_not_called()


@pytest.mark.parametrize(
    'method, arg, expected_favorites, expected_recent',
    [
        ('add_favorite_dir', 'new', ['fav', 'new'], ['recent']),
        ('add_recent_dir', 'new', ['fav'], ['new', 'recent']),
        ('remove_favorite_dir', 'fav', [], ['recent']),
        ('remove_recent_dir', 'recent', ['fav'], []),
    ],
)
def test_user_dirs__standalone_changes(
    user_dirs, tmp_path, method, arg, expected_favorites, expected_recent
):
    """Each standalone directory change is written to disk once"""
    with _count_writes(user_dirs.settings) as mock_write:
        getattr(user_dirs, method)(tmp_path / arg)

    assert mock_write.call_count == 1
    _assert_dirs(
        user_dirs,
        [tmp_path / d for d in expected_favorites],
        [tmp_path / d for d in expected_recent],
    )


def test_user_dirs__add_recent_dirs(user_dirs, tmp_path):
    """A batch of recent directories is written to disk once"""
    paths = [tmp_path / 'a', tmp_path / 'b']
    with _count_writes(user_dirs.settings) as mock_write:
        user_dirs.add_recent_dirs(paths)

    assert mock_write.call_count == 1
    assert set(Settings.read(user_dirs.settings.path).recent_image_dirs) == {
        tmp_path / 'a',
        tmp_path / 'b',
        tmp_path / 'recent',
    }


@pytest.mark.parametrize(
    'method, image_dir, expected_favorites, expected_recent',
    [
        ('open_or_add_favorite_dir', 'recent', ['fav', 'recent'], []),
        ('open_or_remove_favorite_dir', 'fav', [], ['fav', 'recent']),
    ],
    ids=['recent_to_favorite', 'favorite_to_recent'],
)
def test_user_dirs__ctrl_click_move(
    user_dirs, tmp_path, method, image_dir, expected_favorites, expected_recent
):
    """Ctrl-clicking moves a directory between Recent and Favorites, with one write"""
    on_dir_open = MagicMock()
    user_dirs.on_dir_open.connect(on_dir_open)
    with (
        patch(
            'naturtag.app.controls.QApplication.keyboardModifiers', return_value=Qt.ControlModifier
        ),
        _count_writes(user_dirs.settings) as mock_write,
    ):
        getattr(user_dirs, method)(tmp_path / image_dir)

    on_dir_open.assert_not_called()
    assert mock_write.call_count == 1
    _assert_dirs(
        user_dirs,
        [tmp_path / d for d in expected_favorites],
        [tmp_path / d for d in expected_recent],
    )


# --- Window lifecycle ---


def test_close_event__closes_other_windows(window, qtbot):
    """Closing the main window also closes other open top-level windows"""
    other_window = QWidget()
    qtbot.addWidget(other_window)
    other_window.show()

    with patch.object(Settings, 'write'):
        window.closeEvent(None)

    assert not other_window.isVisible()


def test_excepthook__reentrant():
    """An exception raised while the error dialog is open is logged without another dialog"""
    install_excepthook()
    hook = sys.excepthook
    dialogs_shown = []

    def exec_dialog():
        dialogs_shown.append(True)
        # Simulate an exception raised from an event handler while the dialog is open
        try:
            raise RuntimeError('nested')
        except RuntimeError:
            hook(*sys.exc_info())

    with (
        patch('naturtag.app.app.logger') as mock_logger,
        patch('naturtag.app.app.QMessageBox') as mock_msgbox,
    ):
        mock_msgbox.return_value.exec.side_effect = exec_dialog
        try:
            raise RuntimeError('outer')
        except RuntimeError:
            hook(*sys.exc_info())
        # After the dialog is closed, a new exception shows a new dialog
        try:
            raise RuntimeError('later')
        except RuntimeError:
            hook(*sys.exc_info())

    assert len(dialogs_shown) == 2
    assert mock_logger.critical.call_count == 4


def test_excepthook__worker_thread():
    """An exception from a non-main thread is only logged"""
    install_excepthook()
    hook = sys.excepthook

    def raise_in_thread():
        try:
            raise RuntimeError('in thread')
        except RuntimeError:
            hook(*sys.exc_info())

    with (
        patch('naturtag.app.app.logger') as mock_logger,
        patch('naturtag.app.app.QMessageBox') as mock_msgbox,
    ):
        thread = threading.Thread(target=raise_in_thread)
        thread.start()
        thread.join()

    mock_logger.critical.assert_called_once()
    mock_msgbox.assert_not_called()


def test_wait_for_expose__already_exposed(qtbot):
    """wait_for_expose() returns immediately if the window is already exposed"""
    widget = QWidget()
    qtbot.addWidget(widget)
    widget.show()

    with (
        patch.object(QWindow, 'isExposed', return_value=True),
        patch('naturtag.app.app.QEventLoop') as mock_loop,
    ):
        wait_for_expose(widget, timeout_ms=5000)
    mock_loop.assert_not_called()


def test_wait_for_expose__timeout(qtbot):
    """wait_for_expose() returns after the timeout if no expose event arrives"""
    widget = QWidget()
    qtbot.addWidget(widget)
    widget.show()
    with patch.object(QWindow, 'isExposed', return_value=False):
        start = time.monotonic()
        wait_for_expose(widget, timeout_ms=50)
    assert time.monotonic() - start < 2


def test_open_about__parent(window):
    """The About dialog is owned by the main window"""
    with patch('naturtag.app.app.QMessageBox.exec') as mock_exec:
        window.open_about()
    mock_exec.assert_called_once()
    assert window.findChildren(QMessageBox, options=Qt.FindDirectChildrenOnly)


@pytest.mark.parametrize(
    'signal, value, expected_text',
    [
        ('on_result', ('2.0.0', 'https://example.org/release'), 'https://example.org/release'),
        ('on_result', None, "You're running the latest version (v1.0.0)"),
        ('on_error', OSError('offline'), 'Could not check for updates'),
    ],
    ids=['update-available', 'up-to-date', 'error'],
)
def test_check_for_updates(window, mock_app, signal, value, expected_text):
    """The update dialog shows the result of the update check once it finishes"""
    mock_app.state.version = '1.0.0'
    window.check_for_updates()
    dialog = window.findChildren(QMessageBox, options=Qt.FindDirectChildrenOnly)[-1]
    assert dialog.text() == 'Checking for updates...'
    assert dialog.standardButtons() == QMessageBox.Cancel

    getattr(mock_app._futures[-1], signal).emit(value)

    assert expected_text in dialog.text()
    assert dialog.standardButtons() == QMessageBox.Ok


def test_check_for_updates__dialog_closed(window, mock_app):
    """A result that arrives after the dialog is deleted is ignored"""
    window.check_for_updates()
    dialog = window.findChildren(QMessageBox, options=Qt.FindDirectChildrenOnly)[-1]
    shiboken6.delete(dialog)

    mock_app._futures[-1].on_result.emit(None)


def test_dialogs__deleted_when_closed(window, mock_app, qtbot):
    """Closed dialogs are deleted, instead of accumulating until the main window is closed"""

    def get_dialogs() -> list[QDialog]:
        return window.findChildren(QDialog, options=Qt.FindDirectChildrenOnly)

    existing = len(get_dialogs())
    window.check_for_updates()
    window.observation_controller._sync_in_progress = False
    with patch('naturtag.app.app.QMessageBox.question', return_value=QMessageBox.Yes):
        window.reset_db()
    mock_app._futures[-1].on_error.emit(OSError('disk full'))
    dialogs = get_dialogs()[existing:]
    assert len(dialogs) == 2

    for dialog in dialogs:
        dialog.reject()
    qtbot.waitUntil(lambda: len(get_dialogs()) == existing)

    mock_app.settings.username = ''
    with patch('naturtag.app.app.WelcomeDialog.exec'):
        window.check_first_run()
    qtbot.waitUntil(lambda: len(get_dialogs()) == existing)

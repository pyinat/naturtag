"""Tests for WelcomeDialog and ResetDbDialog."""

from unittest.mock import MagicMock, patch

import pytest

from naturtag.storage import Settings
from naturtag.widgets.dialogs import ResetDbDialog, WelcomeDialog

LOCALES = {'en': 'English (en)', 'fr': 'French (fr)'}


# WelcomeDialog
# ----------------------------------------


@pytest.fixture
def dialog(qtbot, mock_app):
    mock_app.settings.username = ''  # mock_app fixture defaults to 'testuser'

    with patch('naturtag.widgets.dialogs.read_display_locales', return_value=LOCALES):
        dlg = WelcomeDialog(None, mock_app, MagicMock())
    qtbot.addWidget(dlg)
    return dlg


def test_skip(dialog, mock_app):
    """Clicking Skip sets disable_obs_sync, writes settings, and rejects the dialog."""
    with patch.object(Settings, 'write') as mock_write:
        dialog._on_cancel()

    assert mock_app.settings.disable_obs_sync is True
    mock_write.assert_called_once()


def test_ok(dialog, mock_app):
    """OK with a username schedules a background observation count fetch."""
    dialog.username_input.setText('naturalist')
    dialog._on_ok()
    mock_app.threadpool.schedule.assert_called_once()


def test_ok__empty_username(dialog, mock_app):
    dialog.username_input.setText('')
    dialog._on_ok()
    mock_app.threadpool.schedule.assert_not_called()


def test_on_count_received(dialog, mock_app):
    """A successful count saves username, locale, and writes settings."""
    dialog.username_input.setText('naturalist')
    dialog.locale_combo.setCurrentText('French (fr)')

    with patch.object(Settings, 'write') as mock_write:
        dialog._on_count_received(42)

    assert mock_app.settings.username == 'naturalist'
    assert mock_app.settings.locale == 'fr'
    mock_write.assert_called_once()


def test_on_count_error(dialog):
    """A failed count shows the error label and returns to the input step."""
    dialog.username_input.setText('baduser')
    # Simulate being mid-count (step advanced by _on_ok, but don't need threadpool side effects)
    dialog._step = 'counting'

    dialog._on_count_error(Exception('not found'))

    assert dialog._step == 'input'
    assert not dialog.error_label.isHidden()
    assert 'baduser' in dialog.error_label.text()


@pytest.mark.parametrize('signal, value', [('on_result', 42), ('on_error', OSError('offline'))])
def test_dismissed_while_counting(dialog, mock_app, signal, value):
    """If the dialog is closed while getting the count, nothing is saved or downloaded"""
    dialog.username_input.setText('naturalist')
    dialog._on_ok()
    dialog.reject()

    with patch.object(Settings, 'write') as mock_write:
        getattr(mock_app._futures[-1], signal).emit(value)

    mock_write.assert_not_called()
    assert mock_app.settings.username == ''
    dialog.observation_controller.start_background_sync.assert_not_called()
    assert dialog._step == 'counting'


@pytest.mark.parametrize('succeeded', [True, False])
def test_on_sync_finished(dialog, succeeded):
    """The dialog closes itself after a successful download, and otherwise shows a message"""
    dialog._start_download(10)
    with patch('naturtag.widgets.dialogs.QTimer.singleShot') as mock_timer:
        dialog._on_sync_finished(succeeded)

    assert mock_timer.called is succeeded
    assert ('stopped' in dialog.status_label.text()) is not succeeded
    assert (dialog.background_button.text() == 'Close') is not succeeded


# ResetDbDialog
# ----------------------------------------


@pytest.fixture
def reset_dialog(qtbot):
    dlg = ResetDbDialog(None)
    qtbot.addWidget(dlg)
    return dlg


def test_reset_dialog__initial_state(reset_dialog):
    """Dialog starts with spinner visible and OK button hidden."""
    assert not reset_dialog.progress_bar.isHidden()
    assert reset_dialog.button_box.isHidden()


def test_reset_dialog__on_result(reset_dialog):
    """on_result hides the spinner, shows OK, and updates the status text."""
    reset_dialog.on_result(None)

    assert reset_dialog.progress_bar.isHidden()
    assert not reset_dialog.button_box.isHidden()
    assert 'complete' in reset_dialog.status_label.text().lower()


@pytest.mark.parametrize('finish', [None, 'on_result', 'on_error'])
def test_reset_dialog__reject(reset_dialog, finish):
    """The dialog is modal, and can't be closed with Escape until the reset has finished"""
    reset_dialog.show()
    if finish == 'on_result':
        reset_dialog.on_result(None)
    elif finish == 'on_error':
        reset_dialog.on_error(Exception('disk full'))

    reset_dialog.reject()

    assert reset_dialog.isModal()
    assert reset_dialog.isVisible() == (finish is None)


def test_reset_dialog__on_error(reset_dialog):
    """on_error hides the spinner, shows OK, and includes the error message."""
    reset_dialog.on_error(Exception('disk full'))

    assert reset_dialog.progress_bar.isHidden()
    assert not reset_dialog.button_box.isHidden()
    assert 'disk full' in reset_dialog.status_label.text()

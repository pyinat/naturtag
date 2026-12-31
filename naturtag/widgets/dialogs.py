"""QDialogs shown by NaturtagApp"""

from logging import getLogger
from time import monotonic

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QVBoxLayout,
)

from naturtag.utils import read_display_locales
from naturtag.utils.tasks import RequestTracker
from naturtag.widgets.layouts import GroupBoxLayout

logger = getLogger(__name__)

# steps used to track which UI state the dialog is in
_STEP_INPUT = 'input'
_STEP_SYNCING = 'syncing'


class ResetDbDialog(QDialog):
    """Progress dialog shown while the database is being reset. It's modal, so nothing else that
    uses the database can be started in the meantime, and it can't be closed until the reset has
    finished.
    """

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle('Reset database')
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.setMinimumWidth(300)
        self.setModal(True)
        self.finished_reset = False

        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(20, 16, 20, 16)

        self.status_label = QLabel('Resetting database...')
        layout.addWidget(self.status_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setMinimum(0)
        self.progress_bar.setMaximum(0)  # indeterminate
        layout.addWidget(self.progress_bar)

        self.button_box = QDialogButtonBox(QDialogButtonBox.Ok)
        self.button_box.accepted.connect(self.accept)
        self.button_box.setVisible(False)
        layout.addWidget(self.button_box)

    def on_result(self, _):
        self._show_status('Database reset complete.')

    def on_error(self, exc: Exception):
        logger.warning('Database reset failed:', exc_info=exc)
        self._show_status(f'Database reset failed: {exc}')

    def reject(self):
        """Ignore Escape and the window close button until the reset has finished"""
        if self.finished_reset:
            super().reject()

    def _show_status(self, message: str):
        self.finished_reset = True
        self.status_label.setText(message)
        self.progress_bar.setVisible(False)
        self.button_box.setVisible(True)


class WelcomeDialog(QDialog):
    """Dialog shown on first app startup.

    Main steps:
    * Input: user enters their iNaturalist username and optionally locale
    * Download: download observations in background and show progress bar

    Closing during step 1 (including while getting the observation count) cancels everything.
    Closing during step 2 just
    dismisses the dialog; the download continues in the background.
    """

    def __init__(self, parent, app, observation_controller):
        super().__init__(parent)
        self.app = app
        self.observation_controller = observation_controller
        self._step = _STEP_INPUT
        self._count_requests = RequestTracker(self)

        self.setWindowTitle('iNaturalist Setup')
        self.setMinimumWidth(420)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(20, 16, 20, 16)

        # Heading
        title_label = QLabel('Download iNaturalist Observations')
        title_label.setObjectName('h2')
        layout.addWidget(title_label)

        # Step 1: username input
        self.intro_label = QLabel(
            'Welcome to Naturtag!\n\n'
            'I recommend downloading your iNaturalist observations for easier\n'
            "browsing and tagging, but it's not required.\n\n"
            'Enter your iNaturalist username to begin download:'
        )
        self.intro_label.setWordWrap(True)
        layout.addWidget(self.intro_label)

        username_row = QHBoxLayout()
        self.username_label = QLabel('Username:')
        username_row.addWidget(self.username_label)
        self.username_input = QLineEdit()
        self.username_input.setPlaceholderText('iNaturalist username')
        self.username_input.returnPressed.connect(self._on_ok)
        username_row.addWidget(self.username_input)
        layout.addLayout(username_row)

        locales = read_display_locales()
        self._locale_lookup = {v: k for k, v in locales.items()}
        locale_row = QHBoxLayout()
        self.locale_label = QLabel('Locale:')
        self.locale_label.setToolTip('Affects common names shown for species')
        locale_row.addWidget(self.locale_label)
        self.locale_combo = QComboBox()
        self.locale_combo.addItems(locales.values())
        self.locale_combo.setToolTip('Affects common names shown for species')
        current_locale = locales.get(self.app.settings.locale, self.app.settings.locale)
        self.locale_combo.setCurrentText(current_locale)
        locale_row.addWidget(self.locale_combo)
        layout.addLayout(locale_row)

        # Error label (hidden until needed)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setObjectName('error_label')
        self.error_label.hide()
        layout.addWidget(self.error_label)

        # Step 2: progress group (hidden until count starts)
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        self.status_label.setMinimumHeight(40)

        self.progress_bar = QProgressBar()
        self.progress_bar.setMinimum(0)
        self.progress_bar.setMaximum(0)  # indeterminate until we know the total

        self.background_note = QLabel('You can use the app while downloading continues.')
        self.background_note.setWordWrap(True)

        self.sync_group = GroupBoxLayout()
        self.sync_group.addWidget(self.status_label)
        self.sync_group.addWidget(self.progress_bar)
        self.sync_group.addWidget(self.background_note)
        layout.addWidget(self.sync_group.box)
        self.sync_group.box.hide()

        # Button box: OK/Skip in step 1; "Run in background" added for step 2
        self.button_box = QDialogButtonBox(QDialogButtonBox.Ok)
        self.button_box.button(QDialogButtonBox.Ok).setEnabled(False)
        self.button_box.accepted.connect(self._on_ok)
        self.username_input.textChanged.connect(self._on_username_changed)
        self.skip_button = self.button_box.addButton('Skip', QDialogButtonBox.RejectRole)
        self.skip_button.clicked.connect(self._on_cancel)
        self.background_button = self.button_box.addButton(
            'Run in background', QDialogButtonBox.AcceptRole
        )
        self.background_button.clicked.connect(self.accept)
        self.background_button.hide()
        layout.addWidget(self.button_box)

    def showEvent(self, event):
        super().showEvent(event)
        self.username_input.setFocus()

    @Slot(str)
    def _on_username_changed(self, text: str):
        self.button_box.button(QDialogButtonBox.Ok).setEnabled(bool(text.strip()))

    # Transitions
    # ----------------------------------------

    def _start_count(self, username: str):
        """Switch to the indeterminate spinner while we fetch the total count."""
        self._step = 'counting'

        self.intro_label.hide()
        self.username_label.hide()
        self.username_input.hide()
        self.locale_label.hide()
        self.locale_combo.hide()
        self.button_box.button(QDialogButtonBox.Ok).hide()
        self.skip_button.hide()
        self.error_label.hide()

        self.status_label.setText(f'Checking observations for <b>{username}</b>…')
        self.progress_bar.setMaximum(0)  # indeterminate
        self.background_note.hide()
        self.sync_group.box.show()
        self.adjustSize()

    def _start_download(self, total: int):
        """Switch to the determinate progress bar now that we know the total."""
        self._step = _STEP_SYNCING
        self._sync_start_time = monotonic()

        self.progress_bar.setMaximum(total if total > 0 else 1)
        self.progress_bar.setValue(0)
        self._update_dl_label(0, total)
        self.background_note.show()
        self.background_button.show()

    def _update_dl_label(self, loaded: int, total: int):
        self.progress_bar.setFormat(f'%p%  ({loaded:,}/{total:,})')
        if loaded > 0 and total > loaded:
            elapsed = monotonic() - self._sync_start_time
            remaining_secs = elapsed / loaded * (total - loaded)
            self.status_label.setText(
                '<b style="color: palette(highlight);">~'
                f'{_format_duration(remaining_secs)} remaining</b>'
            )
        else:
            if total > 0:
                self.status_label.setText('Downloading\u2026')
            else:
                self.status_label.clear()

    # Button handlers
    # ----------------------------------------

    def _on_ok(self):
        """Handle OK / Enter in the username input step."""
        if self._step != _STEP_INPUT:
            return

        username = self.username_input.text().strip()
        if not username:
            self.username_input.setFocus()
            return

        self._start_count(username)

        # Fetch total count from API in a background thread
        request_id = self._count_requests.new()
        self.app.threadpool.schedule(
            lambda: self.app.client.observations.count(username),
            on_result=self._count_requests.bind(self._on_count_received, request_id),
            on_error=self._count_requests.bind(self._on_count_error, request_id),
        )

    def _on_cancel(self):
        """Skip during step 1 — do not start a download, but suppress the dialog on future runs."""
        if self._step == _STEP_INPUT:
            self.app.settings.disable_obs_sync = True
            self.app.settings.write()
            self.reject()
        else:
            # Shouldn't normally be reachable (button is hidden), but be safe
            self.accept()

    # Slots for threadpool/controller signals
    # ----------------------------------------

    @Slot(object)
    def _on_count_received(self, total: int):
        """API returned the total observation count; start downloading."""
        logger.info(f'Total observations for user: {total}')

        # Save username and locale now that we've confirmed the username is valid
        username = self.username_input.text().strip()
        self.app.settings.username = username
        self.app.settings.locale = self._locale_lookup.get(
            self.locale_combo.currentText(), self.app.settings.locale
        )
        self.app.settings.write()

        self._start_download(total)

        # Connect to live download progress
        self.observation_controller.on_sync_progress.connect(self._on_sync_progress)
        self.observation_controller.on_sync_finished.connect(self._on_sync_finished)

        # Set total results so on_sync_progress emits meaningful values from the first page.
        self.observation_controller.total_results = total

        # DB is empty on first run; set this flag so the observations tab populates when 1st page arrives
        self.observation_controller._is_cold_start = True

        # Kick off the actual download
        self.observation_controller.start_background_sync()

    @Slot(Exception)
    def _on_count_error(self, exc: Exception):
        """Show an error and let the user correct the username."""
        logger.warning('Could not fetch observation count:', exc_info=exc)
        self._step = _STEP_INPUT

        self.sync_group.box.hide()
        self.adjustSize()
        self.intro_label.show()
        self.username_label.show()
        self.username_input.show()
        self.locale_label.show()
        self.locale_combo.show()
        self.button_box.button(QDialogButtonBox.Ok).show()
        self.skip_button.show()
        self.background_button.hide()

        self.error_label.setText(
            f'Could not fetch observations for <b>{self.username_input.text().strip()}</b>. '
            'Please check the username and your internet connection.'
        )
        self.error_label.show()
        self.username_input.setFocus()
        self.username_input.selectAll()

    def done(self, result: int):
        """Close the dialog. If the observation count is still loading, its result is ignored."""
        self._count_requests.new()
        try:
            self.observation_controller.on_sync_progress.disconnect(self._on_sync_progress)
            self.observation_controller.on_sync_finished.disconnect(self._on_sync_finished)
        except RuntimeError:
            pass  # already disconnected
        super().done(result)

    @Slot(int, int)
    def _on_sync_progress(self, loaded: int, total: int):
        """Update the progress bar as sync pages arrive."""
        if self._step != _STEP_SYNCING:
            return
        if total > 0 and self.progress_bar.maximum() != total:
            self.progress_bar.setMaximum(total)
        self.progress_bar.setValue(loaded)
        self._update_dl_label(loaded, total)

    @Slot(bool)
    def _on_sync_finished(self, succeeded: bool):
        """Auto-close when the download completes. If it failed, show a message instead."""
        if not succeeded:
            self.status_label.setText(
                'Download stopped before finishing. Use Refresh to try again.'
            )
            self.background_note.hide()
            self.background_button.setText('Close')
            return
        logger.info('Download finished; closing sync dialog')
        self.status_label.setText('<b>Download complete!</b>')
        QTimer.singleShot(1000, self.accept)


def _format_duration(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    return f'{minutes}m {secs:02d}s'

from logging import getLogger
from typing import Optional

from attr import fields
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication, QIntValidator, QValidator
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QWidget,
)

from naturtag.controllers import BaseController
from naturtag.storage import Settings
from naturtag.utils import read_display_locales
from naturtag.widgets import FAIcon, HorizontalLayout, ToggleSwitch, VerticalLayout

logger = getLogger(__name__)


class SettingsMenu(BaseController):
    """Application settings menu, with input widgets connected to values in settings file"""

    def __init__(self):
        super().__init__()

        # Wrap settings content in a scroll area
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.content = QWidget()
        self.scroll.setWidget(self.content)
        root = VerticalLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.scroll)

        self.settings_layout = VerticalLayout(self.content)
        # Dictionary of locale codes and display names
        self.locales = read_display_locales()

        # iNaturalist settings
        inat = self.add_group('iNaturalist', self.settings_layout)
        inat.addLayout(
            TextSetting(
                self.app.settings,
                icon_str='fa6s.user',
                setting_attr='username',
            )
        )
        inat.addLayout(
            ChoiceAltDisplaySetting(
                self.app.settings,
                icon_str='fa6s.globe',
                setting_attr='locale',
                choices=self.locales,
            )
        )
        inat.addLayout(
            ToggleSetting(
                self.app.settings,
                icon_str='fa6s.language',
                setting_attr='search_locale',
            )
        )
        inat.addLayout(
            IntSetting(
                self.app.settings,
                icon_str='mdi.home-city-outline',
                setting_attr='preferred_place_id',
            )
        )
        inat.addLayout(
            ToggleSetting(
                self.app.settings,
                icon_str='mdi6.cat',
                setting_attr='casual_observations',
            )
        )
        self.all_ranks = ToggleSetting(
            self.app.settings,
            icon_str='fa6s.circle-chevron-up',
            setting_attr='all_ranks',
        )
        inat.addLayout(self.all_ranks)

        # Metadata settings
        metadata = self.add_group('Metadata', self.settings_layout)
        metadata.addLayout(
            ToggleSetting(
                self.app.settings,
                icon_str='fa6s.language',
                setting_attr='common_names',
            )
        )
        metadata.addLayout(
            ToggleSetting(
                self.app.settings,
                icon_str='mdi.file-tree',
                setting_attr='hierarchical',
            )
        )
        metadata.addLayout(
            ToggleSetting(
                self.app.settings,
                icon_str='fa5s.file-code',
                setting_attr='sidecar',
            )
        )
        metadata.addLayout(
            ToggleSetting(
                self.app.settings,
                icon_str='fa5s.file-alt',
                setting_attr='exif',
                setting_title='EXIF',
            )
        )
        metadata.addLayout(
            ToggleSetting(
                self.app.settings,
                icon_str='fa5s.file-alt',
                setting_attr='iptc',
                setting_title='IPTC',
            )
        )
        metadata.addLayout(
            ToggleSetting(
                self.app.settings,
                icon_str='fa5s.file-alt',
                setting_attr='xmp',
                setting_title='XMP',
            )
        )

        # User data settings
        user_data = self.add_group('User Data', self.settings_layout)
        # TODO: enable after more testing (and the on_click connection in MainWindow). It's not
        #   created until then, since a setting that isn't in a layout has no parent widget.
        # self.precache_thumbnails = ToggleSetting(
        #     self.app.settings,
        #     icon_str='fa6s.images',
        #     setting_attr='precache_thumbnails',
        # )
        # user_data.addLayout(self.precache_thumbnails)
        use_last_dir = ToggleSetting(
            self.app.settings,
            icon_str='mdi.folder-clock-outline',
            setting_attr='use_last_dir',
            setting_title='Use last directory',
        )
        user_data.addLayout(use_last_dir)
        self.default_image_dir = PathSetting(
            self.app.settings,
            icon_str='fa5.images',
            setting_attr='default_image_dir',
            setting_title='Default image directory',
            dialog_parent=self,
        )
        user_data.addLayout(self.default_image_dir)

        # Disable default_image_dir option when use_last_dir is enabled
        self.default_image_dir.setEnabled(not self.app.settings.use_last_dir)
        use_last_dir.on_click.connect(
            lambda checked: self.default_image_dir.setEnabled(not checked)
        )

        # Display settings
        display = self.add_group('Display', self.settings_layout)
        self.dark_mode = ToggleSetting(
            self.app.settings,
            icon_str='mdi.theme-light-dark',
            setting_attr='dark_mode',
        )
        display.addLayout(self.dark_mode)

        # Debug settings
        debug = self.add_group('Debug', self.settings_layout)
        self.show_logs = ToggleSetting(
            self.app.settings,
            icon_str='ph.file-text',
            setting_attr='show_logs',
        )
        debug.addLayout(self.show_logs)
        self.log_level = ChoiceSetting(
            self.app.settings,
            icon_str='fa5s.thermometer-half',
            setting_attr='log_level',
            choices=['DEBUG', 'INFO', 'WARNING', 'ERROR'],
        )
        debug.addLayout(self.log_level)

        # Press escape to save and close window
        self.add_shortcut(Qt.Key_Escape, self.close)

    def add_group(self, *args, **kwargs):
        group = super().add_group(*args, **kwargs)
        group.box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        return group

    def showEvent(self, event):
        super().showEvent(event)
        # QScrollArea doesn't propagate its content's sizeHint, so compute
        # the ideal height from the content widget and cap to the screen.
        content_height = self.content.sizeHint().height()
        margins = self.contentsMargins()
        ideal_height = content_height + margins.top() + margins.bottom()
        screen = QGuiApplication.primaryScreen().availableGeometry()
        max_height = int(screen.height() * 0.9)
        self.resize(self.width(), min(ideal_height, max_height))

    def closeEvent(self, event):
        """Save settings when closing the window"""
        self.app.settings.write()
        self.on_message.emit('Settings saved')
        event.accept()


class SettingContainer(HorizontalLayout):
    """Layout for an icon, description, and input widget for a single setting"""

    def __init__(self, icon_str: str, setting_attr: str, setting_title: Optional[str] = None):
        super().__init__()
        self.setAlignment(Qt.AlignLeft)
        self.addWidget(FAIcon(icon_str, size=32))

        title_str = setting_title or setting_attr.replace('_', ' ').title()
        title = QLabel(title_str)
        title.setObjectName('h3')
        self.title_layout = VerticalLayout()
        self.title_layout.addWidget(title)

        attr_meta = getattr(fields(Settings), setting_attr).metadata  # type: ignore  # false positive
        description = attr_meta.get('doc')
        if description:
            self.title_layout.addWidget(QLabel(description))
        self.addLayout(self.title_layout)
        self.addStretch()


class ChoiceSetting(SettingContainer):
    def __init__(
        self,
        settings: Settings,
        icon_str: str,
        setting_attr: str,
        setting_title: Optional[str] = None,
        choices: Optional[list] = None,
    ):
        super().__init__(icon_str, setting_attr, setting_title)

        def set_text(text):
            setattr(settings, setting_attr, text)

        widget = QComboBox()
        widget.addItems(choices or [])
        widget.setCurrentText(str(getattr(settings, setting_attr)))
        widget.currentTextChanged.connect(set_text)
        self.addWidget(widget)


class ChoiceAltDisplaySetting(SettingContainer):
    def __init__(
        self,
        settings: Settings,
        icon_str: str,
        setting_attr: str,
        setting_title: Optional[str] = None,
        choices: Optional[dict] = None,
    ):
        """Modified ChoiceSetting that allows the display value to differ from the setting value"""
        super().__init__(icon_str, setting_attr, setting_title)
        choices = choices or {}
        self.lookup = {v: k for k, v in choices.items()}
        reverse_lookup = choices

        current_value = str(getattr(settings, setting_attr))
        current_display_value = reverse_lookup.get(current_value) or current_value

        # On setting value, first look up correct value based on display text
        def set_text(text):
            setattr(settings, setting_attr, self.lookup[text])

        widget = QComboBox()
        widget.addItems(choices.values() or [])
        widget.setCurrentText(current_display_value)
        widget.currentTextChanged.connect(set_text)
        self.addWidget(widget)


class TextSetting(SettingContainer):
    """Text input setting"""

    def __init__(
        self,
        settings: Settings,
        icon_str: str,
        setting_attr: str,
        setting_title: Optional[str] = None,
        validator: Optional[QValidator] = None,
    ):
        super().__init__(icon_str, setting_attr, setting_title)

        def set_text(text):
            setattr(settings, setting_attr, text)

        text_box = QLineEdit()
        text_box.setFixedWidth(150)
        text_box.setText(str(getattr(settings, setting_attr)))
        text_box.textChanged.connect(set_text)
        if validator:
            text_box.setValidator(validator)
        self.addWidget(text_box)


class PathSetting(SettingContainer):
    def __init__(
        self,
        settings: Settings,
        icon_str: str,
        setting_attr: str,
        setting_title: Optional[str] = None,
        dialog_parent: Optional[QWidget] = None,
    ):
        super().__init__(icon_str, setting_attr, setting_title)
        self.settings = settings
        self.setting_attr = setting_attr
        self.dialog_parent = dialog_parent
        path_layout = HorizontalLayout()
        self.title_layout.addLayout(path_layout)

        self.text_box = QLineEdit()
        self.text_box.setFixedWidth(450)
        self.text_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.text_box.setText(str(getattr(settings, setting_attr)))
        self.text_box.textChanged.connect(self.set_text)
        path_layout.addWidget(self.text_box)

        self.browse_button = QPushButton('Browse...')
        self.browse_button.clicked.connect(self.browse)
        path_layout.addWidget(self.browse_button)

    def set_text(self, text):
        setattr(self.settings, self.setting_attr, str(text))

    def setEnabled(self, enabled: bool):
        self.text_box.setEnabled(enabled)
        self.browse_button.setEnabled(enabled)
        super().setEnabled(enabled)

    def browse(self):
        """Browse for a directory"""
        if path := QFileDialog.getExistingDirectory(
            self.dialog_parent,
            'Select directory',
            str(getattr(self.settings, self.setting_attr)),
        ):
            self.text_box.setText(path)


class IntSetting(TextSetting):
    """Text input setting, integer values only"""

    def __init__(self, settings: Settings, icon_str: str, setting_attr: str):
        super().__init__(settings, icon_str, setting_attr, validator=QIntValidator())


class ToggleSetting(SettingContainer):
    """Boolean setting with toggle switch"""

    on_click = Signal(bool)

    def __init__(
        self,
        settings: Settings,
        icon_str: str,
        setting_attr: str,
        setting_title: Optional[str] = None,
    ):
        super().__init__(icon_str, setting_attr, setting_title)

        def set_state(checked: bool):
            setattr(settings, setting_attr, checked)

        self.switch = ToggleSwitch()
        setting_value = getattr(settings, setting_attr)
        self.switch.setChecked(setting_value)
        self.switch.clicked.connect(set_state)
        self.switch.clicked.connect(lambda checked: self.on_click.emit(checked))
        self.addWidget(self.switch)

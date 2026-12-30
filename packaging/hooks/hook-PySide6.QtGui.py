"""Override of PyInstaller's built-in hook for PySide6.QtGui, to skip unused Qt plugins.

Plugins are removed here, before binary dependency analysis, so their dependencies aren't collected:
* qgtk3 (platform theme): pulls in the build host's GTK3, cairo, pango, and glib libraries, which can
  conflict with other distros' versions. Without it, Qt falls back to its own theme and dialogs.
* qtvirtualkeyboardplugin (input context): pulls in QtQml, QtQuick, and QtVirtualKeyboard
* qpdf (image format): pulls in QtPdf
"""

from pathlib import Path

from PyInstaller.utils.hooks.qt import add_qt6_dependencies

EXCLUDED_PLUGINS = {'qgtk3', 'qtvirtualkeyboardplugin', 'qpdf'}


def _is_excluded_plugin(src: str) -> bool:
    # Plugin file names are e.g. 'libqpdf.so' or 'libqpdf.dylib' on Linux/macOS, and 'qpdf.dll' on Windows
    return Path(src).stem.removeprefix('lib') in EXCLUDED_PLUGINS


hiddenimports, binaries, datas = add_qt6_dependencies(__file__)
binaries = [(src, dest) for src, dest in binaries if not _is_excluded_plugin(src)]

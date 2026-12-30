import shutil
import tomllib
from importlib.util import find_spec
from pathlib import Path

from packaging.version import Version
from PyInstaller.compat import is_darwin, is_linux, is_win
from PyInstaller.utils.hooks import collect_data_files, copy_metadata

PROJECT_NAME = 'naturtag'
PROJECT_DIR = Path(SPEC).resolve().parent.parent
ASSETS_DIR = PROJECT_DIR / 'assets'
ICONS_DIR = ASSETS_DIR / 'icons'
ASSETS_DATA_DIR = ASSETS_DIR / 'data'
PACKAGE_DIR = PROJECT_DIR / 'naturtag'

with open(PROJECT_DIR / 'pyproject.toml', 'rb') as f:
    APP_VERSION = tomllib.load(f)['project']['version']

# Locate pyexiv2 binaries from the installed package, wherever the active environment keeps it
PYEXIV2_LIB_DIR = Path(find_spec('pyexiv2').origin).parent / 'lib'


def get_win_version_info(version: str, exe_name: str):
    """Build a Windows version resource, shown in the executable's file properties"""
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo,
        StringFileInfo,
        StringStruct,
        StringTable,
        VarFileInfo,
        VarStruct,
        VSVersionInfo,
    )

    # Windows requires a numeric 4-part version; pre-release/dev suffixes are dropped
    version_tuple = (Version(version).release + (0, 0, 0, 0))[:4]
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=version_tuple, prodvers=version_tuple),
        kids=[
            StringFileInfo(
                [
                    StringTable(
                        '040904B0',
                        [
                            StringStruct('CompanyName', 'pyinat'),
                            StringStruct('FileDescription', 'Naturtag'),
                            StringStruct('FileVersion', version),
                            StringStruct('InternalName', exe_name),
                            StringStruct('OriginalFilename', f'{exe_name}.exe'),
                            StringStruct('ProductName', 'Naturtag'),
                            StringStruct('ProductVersion', version),
                        ],
                    )
                ]
            ),
            VarFileInfo([VarStruct('Translation', [1033, 1200])]),
        ],
    )


datas = [
    (str(ICONS_DIR / '*.ico'), 'assets/icons'),
    (str(ICONS_DIR / '*.png'), 'assets/icons'),
    (str(ASSETS_DATA_DIR / '*.json'), 'assets/data'),
    (str(ASSETS_DATA_DIR / '*.qss'), 'assets/data'),
    (str(ASSETS_DATA_DIR / '*.tar.gz'), 'assets/data'),
]

# Define platform-specific dependencies.
# Note: rawpy's bundled libraries (LibRaw, lcms2, etc.) don't need to be listed here; PyInstaller
# finds and collects them via binary dependency analysis of rawpy's extension module.
if is_win:
    binaries = [
        (str(PYEXIV2_LIB_DIR / 'exiv2.dll'), 'pyexiv2/lib'),
        (str(PYEXIV2_LIB_DIR / 'exiv2api.pyd'), 'pyexiv2/lib'),
    ]
elif is_darwin:
    binaries = [
        (str(PYEXIV2_LIB_DIR / 'libexiv2.dylib'), 'pyexiv2/lib'),
        (str(PYEXIV2_LIB_DIR / 'exiv2api.so'), 'pyexiv2/lib'),
    ]
elif is_linux:
    # pyexiv2/lib/__init__.py loads libexiv2.so by path (via ctypes.CDLL), then imports
    # exiv2api.so which has a dynamic dependency on libexiv2.so.28 (its SONAME). Both
    # names must exist in the same directory so the dynamic linker resolves the SONAME.
    # The SONAME copy is made in the build dir, to avoid modifying the installed package.
    _workpath = Path(workpath)
    _workpath.mkdir(parents=True, exist_ok=True)
    _libexiv2_soname = _workpath / 'libexiv2.so.28'
    shutil.copy2(PYEXIV2_LIB_DIR / 'libexiv2.so', _libexiv2_soname)
    binaries = [
        (str(PYEXIV2_LIB_DIR / 'libexiv2.so'), 'pyexiv2/lib'),
        (str(_libexiv2_soname), 'pyexiv2/lib'),
        (str(PYEXIV2_LIB_DIR / 'exiv2api.so'), 'pyexiv2/lib'),
    ]
else:
    raise NotImplementedError

# Dev/build-time packages that are only imported lazily or optionally by runtime code (e.g., pandas
# by pyinaturalist_convert's conversion functions; IPython by rich; babel by naturtag.utils.i18n to
# generate locales.json; psutil by numpy.testing). Excluded so they aren't bundled when present in
# the build environment.
# Also excludes unused Qt modules that qtpy (used by qtawesome) imports optionally.
EXCLUDES = [
    'babel',
    'IPython',
    'pandas',
    'psutil',
    'pyarrow',
    'PySide6.QtDataVisualization',
    'PySide6.QtOpenGL',
    'PySide6.QtOpenGLWidgets',
]

# Imports that PyInstaller can't detect: pyinaturalist_convert's alembic env.py is collected as a data
# file (loaded by alembic at runtime), so its imports aren't analyzed
HIDDEN_IMPORTS = ['logging.config']

# Ensure package metadata is available for importlib.metadata
datas += copy_metadata('naturtag')
datas += copy_metadata('pyinaturalist')
datas += collect_data_files('pyinaturalist_convert', include_py_files=True)

a = Analysis(
    [str(PACKAGE_DIR / 'main.py')],
    pathex=[str(PROJECT_DIR)],
    binaries=binaries,
    datas=datas,
    hiddenimports=HIDDEN_IMPORTS,
    # Local hook overrides; see packaging/hooks/ for details
    hookspath=[str(PROJECT_DIR / 'packaging' / 'hooks')],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data)


def make_exe(name: str, console: bool) -> EXE:
    """Both executables share the same Analysis and entry point (naturtag/main.py), which
    dispatches to the CLI or GUI based on executable name and arguments
    """
    return EXE(
        pyz,
        a.scripts,
        [],
        icon=str(ICONS_DIR / 'logo.ico'),
        exclude_binaries=True,
        name=name,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=console,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        version=get_win_version_info(APP_VERSION, name) if is_win else None,
    )


# GUI executable must be listed first, so BUNDLE uses it as the macOS app's main executable
gui_exe = make_exe(PROJECT_NAME, console=False)
cli_exe = make_exe('nt', console=True)

coll = COLLECT(
    gui_exe,
    cli_exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    name=PROJECT_NAME,
    strip=False,
    upx=False,
    upx_exclude=[],
)
app = BUNDLE(
    coll,
    name=f'{PROJECT_NAME}.app',
    icon=str(ICONS_DIR / 'logo.icns'),
    bundle_identifier='org.pyinat.naturtag',
    # CFBundleShortVersionString must be numeric (e.g. '0.10.0', not '0.10.0.dev1')
    version=Version(APP_VERSION).base_version,
)

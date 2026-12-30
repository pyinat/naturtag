"""Self-test for packaged builds, run with ``naturtag --self-test``.

Checks components that a ``--version`` smoke test doesn't load, and that are most likely to break
due to missing files or shared libraries in a PyInstaller package. Exits with a nonzero status if
any check fails.
"""

import gc
import sqlite3
import sys
import tarfile
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QLibraryInfo, QPluginLoader
from PySide6.QtGui import QGuiApplication, QImageReader

from naturtag.constants import PACKAGED_TAXON_DB
from naturtag.storage import setup

TAXONOMY_ARCHIVE_FILES = {'taxon.csv', 'taxon_fts.csv'}
QT_IMAGE_FORMATS = {'gif', 'jpeg', 'png', 'webp'}
QT_PLATFORM_PLUGINS = {
    'darwin': 'libqcocoa.dylib',
    'linux': 'libqxcb.so',
    'win32': 'qwindows.dll',
}


class SelfTestError(Exception):
    """A self-test check found a problem"""


def check_exiv2() -> str:
    import pyexiv2

    return f'exiv2 {pyexiv2.__exiv2_version__}'


def check_rawpy() -> str:
    # Importing rawpy loads LibRaw and its bundled shared libraries
    import rawpy

    return 'LibRaw {}.{}.{}'.format(*rawpy.libraw_version)


def check_qt_plugins() -> str:
    """Load the native plugin without opening a display, even when Qt runs offscreen."""
    plugins_dir = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath))

    platform_plugin = plugins_dir / 'platforms' / QT_PLATFORM_PLUGINS[sys.platform]
    if not platform_plugin.is_file():
        raise SelfTestError(f'Qt platform plugin not found: {platform_plugin}')
    loader = QPluginLoader(str(platform_plugin))
    if not loader.load():
        raise SelfTestError(f'Failed to load {platform_plugin.name}: {loader.errorString()}')

    QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    formats = {bytes(fmt).decode() for fmt in QImageReader.supportedImageFormats()}
    if missing := QT_IMAGE_FORMATS - formats:
        raise SelfTestError(f'Qt image formats not supported: {sorted(missing)}')
    return f'{platform_plugin.name}; image formats: {sorted(QT_IMAGE_FORMATS)}'


def check_taxonomy_archive() -> str:
    if not PACKAGED_TAXON_DB.is_file():
        raise SelfTestError(f'Packaged taxonomy archive not found: {PACKAGED_TAXON_DB}')
    with tarfile.open(PACKAGED_TAXON_DB) as tar:
        names = set(tar.getnames())
    if missing := TAXONOMY_ARCHIVE_FILES - names:
        raise SelfTestError(f'Taxonomy archive is missing files: {sorted(missing)}')
    return str(PACKAGED_TAXON_DB)


def check_database() -> str:
    """Run first-time database setup on a temporary database: create tables, stamp the alembic
    revision (requires bundled migration scripts), and load the packaged taxonomy archive
    """
    with TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / 'naturtag.db'
        try:
            setup(db_path)
        finally:
            # Windows requires handles to be closed before the temporary directory is removed
            gc.collect()
        with closing(sqlite3.connect(db_path)) as conn:
            revision = conn.execute('SELECT version_num FROM alembic_version').fetchone()
            n_taxa = conn.execute('SELECT COUNT(*) FROM taxon').fetchone()[0]
            n_fts = conn.execute('SELECT COUNT(*) FROM taxon_fts').fetchone()[0]

    if not revision:
        raise SelfTestError('Database has no alembic revision')
    if not (n_taxa and n_fts):
        raise SelfTestError(f'Taxonomy not loaded: {n_taxa} taxa, {n_fts} FTS rows')
    return f'revision {revision[0]}; {n_taxa} taxa; {n_fts} FTS rows'


CHECKS: dict[str, Callable[[], str]] = {
    'exiv2': check_exiv2,
    'rawpy': check_rawpy,
    'qt plugins': check_qt_plugins,
    'taxonomy archive': check_taxonomy_archive,
    'database': check_database,
}


def run_self_test() -> int:
    """Run all checks, print results, and return an exit code (0 if all checks passed)"""
    n_failed = 0
    for name, check in CHECKS.items():
        try:
            detail = check()
        # Any error is a failed check; report it and continue with remaining checks
        except Exception as e:
            n_failed += 1
            print(f'FAIL {name}: {type(e).__name__}: {e}')
        else:
            print(f'PASS {name}: {detail}')

    print(f'{len(CHECKS) - n_failed}/{len(CHECKS)} checks passed')
    return 1 if n_failed else 0

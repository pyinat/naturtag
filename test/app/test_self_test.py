import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QApplication

from naturtag.app.self_test import (
    CHECKS,
    QT_PLATFORM_PLUGINS,
    SelfTestError,
    check_database,
    check_qt_plugins,
    run_self_test,
)


@pytest.fixture
def offscreen_plugin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise a real Qt plugin on headless Linux test hosts without XCB libraries."""
    monkeypatch.setitem(QT_PLATFORM_PLUGINS, 'linux', 'libqoffscreen.so')


def test_run_self_test(
    qapp: QApplication, capsys: pytest.CaptureFixture[str], offscreen_plugin: None
) -> None:
    assert run_self_test() == 0
    output = capsys.readouterr().out
    for name in CHECKS:
        assert f'PASS {name}:' in output
    assert f'{len(CHECKS)}/{len(CHECKS)} checks passed' in output


def test_run_self_test__missing_taxonomy_archive(
    qapp: QApplication, capsys: pytest.CaptureFixture[str], tmp_path: Path, offscreen_plugin: None
) -> None:
    """A missing taxonomy archive should fail the archive and database checks, and still run the
    remaining checks
    """
    missing_archive = tmp_path / 'taxonomy.tar.gz'
    with (
        patch('naturtag.app.self_test.PACKAGED_TAXON_DB', missing_archive),
        patch('naturtag.storage.setup.PACKAGED_TAXON_DB', missing_archive),
    ):
        assert run_self_test() == 1

    output = capsys.readouterr().out
    assert 'FAIL taxonomy archive:' in output
    assert 'FAIL database:' in output
    assert 'PASS rawpy:' in output
    assert 'PASS qt plugins:' in output
    assert f'{len(CHECKS) - 2}/{len(CHECKS)} checks passed' in output


def test_check_qt_plugins__unloadable(qapp: QApplication, tmp_path: Path) -> None:
    plugin = tmp_path / 'platforms' / QT_PLATFORM_PLUGINS[sys.platform]
    plugin.parent.mkdir()
    plugin.write_bytes(b'invalid plugin')
    with (
        patch('naturtag.app.self_test.QLibraryInfo.path', return_value=str(tmp_path)),
        pytest.raises(SelfTestError, match=f'Failed to load {plugin.name}: .+'),
    ):
        check_qt_plugins()


def test_check_database__closes_connection_on_error() -> None:
    conn = sqlite3.connect(':memory:')
    with (
        patch('naturtag.app.self_test.setup'),
        patch('naturtag.app.self_test.sqlite3.connect', return_value=conn),
        pytest.raises(sqlite3.OperationalError, match='no such table'),
    ):
        check_database()

    with pytest.raises(sqlite3.ProgrammingError, match='closed'):
        conn.execute('SELECT 1')

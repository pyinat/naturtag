"""Tests for naturtag/storage/setup.py"""

import sqlite3
import tarfile
from collections.abc import Iterator
from contextlib import closing
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest
import requests
from pyinaturalist import Taxon
from pyinaturalist_convert.db import save_taxa
from requests_mock import Mocker

from naturtag.constants import TAXON_DB_URL
from naturtag.storage import AppState
from naturtag.storage.setup import _download_taxon_db, _load_taxon_db, _taxon_table_populated, setup


@pytest.fixture
def db_path(tmp_path) -> Path:
    return tmp_path / 'naturtag.db'


@pytest.fixture
def mock_setup_deps():
    """Patch all external dependencies of setup() and return a pre-configured mock AppState."""
    mock_state = MagicMock()
    mock_state.setup_complete = False

    with (
        patch('naturtag.storage.setup.create_tables') as mock_create_tables,
        patch('naturtag.storage.setup.create_taxon_fts_table') as mock_create_taxon_fts,
        patch('naturtag.storage.setup.create_observation_fts_table') as mock_create_obs_fts,
        patch('naturtag.storage.setup._load_taxon_db') as mock_load_taxon_db,
        patch(
            'naturtag.storage.setup._taxon_table_populated', return_value=False
        ) as mock_populated,
        patch('naturtag.storage.setup.AppState') as mock_app_state_cls,
    ):
        mock_app_state_cls.read.return_value = mock_state
        yield {
            'state': mock_state,
            'create_tables': mock_create_tables,
            'create_taxon_fts': mock_create_taxon_fts,
            'create_obs_fts': mock_create_obs_fts,
            'load_taxon_db': mock_load_taxon_db,
            'taxon_table_populated': mock_populated,
        }


@pytest.fixture
def mock_load_taxon_db_deps():
    """Patch external dependencies shared by multiple _load_taxon_db() tests."""
    mock_tar = MagicMock()
    mock_conn = MagicMock()

    with (
        patch('naturtag.storage.setup.load_table'),
        patch('naturtag.storage.setup.vacuum_analyze'),
        patch('naturtag.storage.setup.TarFile') as mock_tarfile_cls,
        patch('naturtag.storage.setup.sqlite3.connect') as mock_connect,
    ):
        mock_tarfile_cls.open.return_value.__enter__.return_value = mock_tar
        mock_connect.return_value.__enter__.return_value = mock_conn
        yield {'tar': mock_tar, 'conn': mock_conn}


@pytest.fixture
def packaged_archive(tmp_path) -> Iterator[Path]:
    """Patch the packaged taxonomy archive path to a location separate from the database dir"""
    archive = tmp_path / 'assets' / 'taxonomy.tar.gz'
    archive.parent.mkdir()
    with patch('naturtag.storage.setup.PACKAGED_TAXON_DB', archive):
        yield archive


def test_setup__creates_tables_on_first_run(mock_setup_deps, db_path):
    setup(db_path=db_path)

    mock_setup_deps['create_tables'].assert_called_once_with(db_path)
    mock_setup_deps['create_taxon_fts'].assert_called_once_with(db_path)
    mock_setup_deps['create_obs_fts'].assert_called_once_with(db_path)
    mock_setup_deps['load_taxon_db'].assert_called_once_with(db_path, False)

    state = mock_setup_deps['state']
    assert state.setup_complete is True
    assert state.last_obs_check is None
    state.write.assert_called_once()


def test_setup__skips_if_already_complete(mock_setup_deps, db_path):
    mock_setup_deps['state'].setup_complete = True

    result = setup(db_path=db_path)

    mock_setup_deps['create_tables'].assert_not_called()
    mock_setup_deps['load_taxon_db'].assert_not_called()
    assert result is mock_setup_deps['state']


def test_setup__overwrite_drops_correct_tables_and_recreates(mock_setup_deps, db_path):
    """With overwrite=True, all known tables are dropped in order, then recreated."""
    mock_setup_deps['state'].setup_complete = True
    db_path.touch()

    with patch('naturtag.storage.setup.sqlite3.connect') as mock_connect:
        mock_conn = MagicMock()
        mock_connect.return_value.__enter__.return_value = mock_conn

        setup(db_path=db_path, overwrite=True)

    expected_drops = [
        call('DROP TABLE IF EXISTS observation'),
        call('DROP TABLE IF EXISTS observation_fts'),
        call('DROP TABLE IF EXISTS taxon'),
        call('DROP TABLE IF EXISTS taxon_fts'),
        call('DROP TABLE IF EXISTS photo'),
        call('DROP TABLE IF EXISTS user'),
    ]
    mock_conn.execute.assert_has_calls(expected_drops, any_order=False)
    mock_setup_deps['create_tables'].assert_called_once_with(db_path)
    mock_setup_deps['load_taxon_db'].assert_called_once_with(db_path, False)


def test_setup__recover_from_failed_overwrite(db_path):
    """If overwriting fails after tables are dropped, the next startup runs setup again, even if
    individual taxa were saved in the meantime
    """
    with patch('naturtag.storage.setup._load_taxon_db'):
        state = setup(db_path)
    state.sync_started_at = datetime.now(timezone.utc)
    state.set_obs_checkpoint()
    state.write()

    with (
        patch('naturtag.storage.setup._load_taxon_db', side_effect=OSError('disk full')),
        pytest.raises(OSError),
    ):
        setup(db_path, overwrite=True)
    state = AppState.read(db_path)
    assert state.setup_complete is False
    assert state.last_obs_check is None

    save_taxa([Taxon(id=1, name='taxon', rank='species')], db_path)
    with patch('naturtag.storage.setup._load_taxon_db') as mock_load:
        state = setup(db_path)
    mock_load.assert_called_once()
    assert state.setup_complete is True


def test_setup__creates_parent_dirs(mock_setup_deps, tmp_path):
    nested_db = tmp_path / 'a' / 'b' / 'naturtag.db'
    assert not nested_db.parent.exists()

    setup(db_path=nested_db)

    assert nested_db.parent.exists()


@pytest.mark.parametrize('download', [False, True])
def test_setup__passes_download_flag_to_load(mock_setup_deps, db_path, download):
    setup(db_path=db_path, download=download)
    mock_setup_deps['load_taxon_db'].assert_called_once_with(db_path, download)


def test_setup__skips_load_if_taxon_table_populated(mock_setup_deps, db_path):
    """After a version bump, setup_complete is reset but _load_taxon_db should not run if the
    taxon table is already populated — prevents UNIQUE constraint errors on second tag invocation.
    """
    mock_setup_deps['taxon_table_populated'].return_value = True

    setup(db_path=db_path)

    mock_setup_deps['load_taxon_db'].assert_not_called()
    assert mock_setup_deps['state'].setup_complete is True


@pytest.mark.parametrize(
    'rows, expected',
    [
        ([(1,)], True),
        ([(0,)], False),
    ],
)
def test_taxon_table_populated(tmp_path, rows, expected):
    db_path = tmp_path / 'naturtag.db'
    with patch('naturtag.storage.setup.sqlite3.connect') as mock_connect:
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = rows[0]
        mock_connect.return_value.__enter__.return_value = mock_conn
        assert _taxon_table_populated(db_path) is expected


def test_taxon_table_populated__missing_table(tmp_path):
    db_path = tmp_path / 'naturtag.db'
    with patch('naturtag.storage.setup.sqlite3.connect') as mock_connect:
        mock_conn = MagicMock()
        mock_conn.execute.side_effect = sqlite3.OperationalError('no such table: taxon')
        mock_connect.return_value.__enter__.return_value = mock_conn
        assert _taxon_table_populated(db_path) is False


def test_load_taxon_db__download(db_path, packaged_archive, mock_load_taxon_db_deps):
    """If there's no packaged archive, it should be downloaded to the database dir"""
    with patch('naturtag.storage.setup._download_taxon_db') as mock_download:
        _load_taxon_db(db_path, download=True)

    mock_download.assert_called_once_with(db_path.parent / 'taxonomy.tar.gz')


def test_load_taxon_db__no_download(db_path, packaged_archive, mock_load_taxon_db_deps):
    with (
        patch('naturtag.storage.setup._download_taxon_db') as mock_download,
        patch('naturtag.storage.setup.load_table') as mock_load_table,
    ):
        _load_taxon_db(db_path, download=False)

    mock_download.assert_not_called()
    mock_load_table.assert_not_called()


@pytest.mark.parametrize('download', [False, True])
def test_load_taxon_db__previously_downloaded(
    db_path, packaged_archive, mock_load_taxon_db_deps, download
):
    """A previous download in the database dir should be used without downloading again"""
    (db_path.parent / 'taxonomy.tar.gz').touch()
    with (
        patch('naturtag.storage.setup._download_taxon_db') as mock_download,
        patch('naturtag.storage.setup.load_table') as mock_load_table,
    ):
        _load_taxon_db(db_path, download=download)

    mock_download.assert_not_called()
    assert mock_load_table.call_count == 2


def test_load_taxon_db(db_path, packaged_archive, mock_load_taxon_db_deps):
    packaged_archive.touch()
    with (
        patch('naturtag.storage.setup._download_taxon_db') as mock_download,
        patch('naturtag.storage.setup.load_table') as mock_load_table,
        patch('naturtag.storage.setup.vacuum_analyze') as mock_vacuum,
    ):
        _load_taxon_db(db_path, download=True)

    mock_download.assert_not_called()
    table_names = [c.kwargs.get('table_name') or c.args[2] for c in mock_load_table.call_args_list]
    assert table_names == ['taxon', 'taxon_fts']
    mock_vacuum.assert_called_once_with(['taxon', 'taxon_fts'], db_path)


@pytest.mark.parametrize('is_packaged', [True, False])
def test_load_taxon_db__corrupt_tar(
    db_path, packaged_archive, mock_load_taxon_db_deps, is_packaged
):
    """A corrupt downloaded archive is deleted so the next run with download=True can refetch it.
    A corrupt packaged archive is left in place.
    """
    corrupt_tar = packaged_archive if is_packaged else db_path.parent / 'taxonomy.tar.gz'
    corrupt_tar.touch()

    with patch('naturtag.storage.setup.TarFile') as mock_tarfile_cls:
        mock_tarfile_cls.open.return_value.__enter__.side_effect = tarfile.TarError('bad file')

        with pytest.raises(tarfile.TarError):
            _load_taxon_db(db_path, download=False)

    assert corrupt_tar.exists() is is_packaged


@pytest.mark.parametrize(
    'cache, download, expected_requests',
    [('valid', False, 0), ('valid', True, 0), ('missing', True, 1), ('corrupt', True, 1)],
)
def test_setup__recover_corrupt_package(
    db_path: Path,
    packaged_archive: Path,
    requests_mock: Mocker,
    cache: str,
    download: bool,
    expected_requests: int,
) -> None:
    packaged_archive.write_bytes(b'corrupt package')
    cached = db_path.parent / packaged_archive.name
    data = BytesIO()
    with tarfile.open(fileobj=data, mode='w:gz') as tar:
        for name, content in (
            ('taxon.csv', b'id,name\n42,Corvus\n'),
            ('taxon_fts.csv', b'taxon_id,name\n42,Corvus\n'),
        ):
            member = tarfile.TarInfo(name)
            member.size = len(content)
            tar.addfile(member, BytesIO(content))
    if cache == 'valid':
        cached.write_bytes(data.getvalue())
    elif cache == 'corrupt':
        cached.write_bytes(b'corrupt cache')
    requests_mock.get(TAXON_DB_URL, content=data.getvalue())

    setup(db_path, download=download)

    assert requests_mock.call_count == expected_requests
    assert packaged_archive.read_bytes() == b'corrupt package'
    assert cached.read_bytes() == data.getvalue()
    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute('SELECT name FROM taxon WHERE id=42').fetchone() == ('Corvus',)
        assert conn.execute('SELECT name FROM taxon_fts').fetchone() == ('Corvus',)


def test_download_taxon_db(tmp_path, requests_mock):
    dest = tmp_path / 'taxonomy.tar.gz'
    content = b'x' * (1024 * 1024)
    requests_mock.get(TAXON_DB_URL, content=content)

    _download_taxon_db(dest)

    assert dest.stat().st_size == len(content)


def test_download_taxon_db__error(tmp_path):
    mock_response = MagicMock()
    mock_response.raise_for_status.side_effect = requests.HTTPError('404 Not Found')

    with (
        patch('naturtag.storage.setup.requests.get') as mock_get,
        patch('builtins.open', create=True),
    ):
        mock_get.return_value.__enter__.return_value = mock_response

        with pytest.raises(requests.HTTPError):
            _download_taxon_db(tmp_path / 'taxonomy.tar.gz')

"""Tests for naturtag/storage/settings.py"""

from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from naturtag.constants import MAX_DIR_HISTORY
from naturtag.storage import Settings


def test_write_read__round_trip(tmp_path):
    settings = Settings(
        path=tmp_path / 'settings.yml',
        username='user',
        preferred_place_id=6,
        default_image_dir=tmp_path / 'photos',
        recent_image_dirs=[tmp_path / 'a', tmp_path / 'b'],
        favorite_image_dirs=[tmp_path / 'c'],
    )
    settings.write()

    assert Settings.read(settings.path) == settings


def test_read__new_file(tmp_path):
    """If there's no config file yet, defaults are used, and the config dir is created"""
    path = tmp_path / 'config' / 'settings.yml'

    settings = Settings.read(path)

    assert settings == Settings(path=path)
    assert path.parent.is_dir()
    assert not path.exists()


def test_read__converts_values(tmp_path):
    path = tmp_path / 'settings.yml'
    path.write_text(yaml.safe_dump({'default_image_dir': '~/photos', 'preferred_place_id': '6'}))

    settings = Settings.read(path)

    assert settings.default_image_dir == Path.home() / 'photos'
    assert settings.preferred_place_id == 6


def test_read__alternate_path(tmp_path):
    """A config file that only specifies another path is followed to that file"""
    alt_path = tmp_path / 'portable' / 'settings.yml'
    Settings(path=alt_path, username='portable_user').write()
    stub_path = tmp_path / 'settings.yml'
    stub_path.write_text(yaml.safe_dump({'path': str(alt_path)}))

    settings = Settings.read(stub_path)

    assert settings.username == 'portable_user'
    assert settings.path == alt_path


@pytest.mark.parametrize('default_dir, path_saved', [(True, False), (False, True)])
def test_write__path(tmp_path, default_dir, path_saved):
    """The config path is only saved if it's not in the default app dir"""
    app_dir = tmp_path / 'app'
    path = (app_dir if default_dir else tmp_path / 'other') / 'settings.yml'

    with patch('naturtag.storage.settings.APP_DIR', app_dir):
        Settings(path=path).write()

    assert ('path' in yaml.safe_load(path.read_text())) is path_saved


def test_add_recent_dir():
    """Recent dirs are listed newest first, without duplicates, up to a maximum number"""
    settings = Settings()
    for i in range(MAX_DIR_HISTORY + 2):
        settings.add_recent_dir(f'/photos/{i}')
    settings.add_recent_dir('/photos/5')

    assert len(settings.recent_image_dirs) == MAX_DIR_HISTORY
    assert settings.recent_image_dirs[:3] == [
        Path('/photos/5'),
        Path('/photos/11'),
        Path('/photos/10'),
    ]
    assert settings.recent_image_dirs.count(Path('/photos/5')) == 1


@pytest.mark.parametrize(
    'use_last_dir, recent_dirs, expected',
    [
        (True, [Path('/recent')], Path('/recent')),
        (True, [], Path('/default')),
        (False, [Path('/recent')], Path('/default')),
    ],
)
def test_start_image_dir(use_last_dir, recent_dirs, expected):
    settings = Settings(
        default_image_dir=Path('/default'),
        use_last_dir=use_last_dir,
        recent_image_dirs=recent_dirs,
    )
    assert settings.start_image_dir == expected

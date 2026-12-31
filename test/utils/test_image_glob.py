from pathlib import Path, PosixPath, PureWindowsPath
from unittest.mock import patch

import pytest

from naturtag.constants import APP_LOGO, ASSETS_DIR, ICONS_DIR, RAW_FILETYPES
from naturtag.utils.image_glob import (
    get_images_from_dir,
    get_sidecar_path,
    get_valid_image_paths,
    is_image_path,
    is_raw_path,
    uri_to_path,
)
from test.conftest import SAMPLE_DATA_DIR


@pytest.mark.parametrize(
    'input, expected',
    [
        ('file:///home/user/img.jpg', '/home/user/img.jpg'),
        ('file:///home/user', '/home/user'),
        ('file:///home/user/My+Photos/img.jpg', '/home/user/My+Photos/img.jpg'),
        ('/home/user/img.jpg', '/home/user/img.jpg'),
    ],
)
@patch('naturtag.utils.image_glob.Path', PosixPath)
def test_uri_to_path__posix(input, expected):
    assert str(uri_to_path(input)) == expected


@pytest.mark.parametrize(
    'input, expected',
    [
        (
            'file:///C:/My%20Pictures/My%20Observations/img.jpg',
            'C:\\My Pictures\\My Observations\\img.jpg',
        ),
        (
            'file:///C:/My%20Pictures/My%20Observations',
            'C:\\My Pictures\\My Observations',
        ),
        # '+' is a literal character in file URIs (RFC 8089), not an encoded space
        (
            'file:///C:/My%20Pictures/My+Observations/img.jpg',
            'C:\\My Pictures\\My+Observations\\img.jpg',
        ),
        ('C:\\My Pictures\\My Observations\\img.jpg', 'C:\\My Pictures\\My Observations\\img.jpg'),
    ],
)
@patch('naturtag.utils.image_glob.Path', PureWindowsPath)
def test_uri_to_path__windows(input, expected):
    assert str(uri_to_path(input)) == expected


def test_get_valid_image_paths__dir():
    assert len(get_valid_image_paths([ICONS_DIR])) == 6


@pytest.mark.parametrize(
    'recursive, include_raw, expected',
    [
        (False, False, {'a.jpg', 'B.PNG'}),
        (False, True, {'a.jpg', 'B.PNG', 'c.Orf'}),
        (True, False, {'a.jpg', 'B.PNG', 'sub/d.JPEG'}),
        (True, True, {'a.jpg', 'B.PNG', 'c.Orf', 'sub/d.JPEG', 'sub/e.cr2'}),
    ],
)
def test_get_images_from_dir(tmp_path, recursive, include_raw, expected):
    """Supported file types are matched case-insensitively, optionally including subfolders and
    RAW files
    """
    (tmp_path / 'sub').mkdir()
    for name in ('a.jpg', 'B.PNG', 'c.Orf', 'notes.txt', 'a.xmp', 'sub/d.JPEG', 'sub/e.cr2'):
        (tmp_path / name).touch()

    paths = get_images_from_dir(tmp_path, recursive=recursive, include_raw=include_raw)
    assert {p.relative_to(tmp_path).as_posix() for p in paths} == expected
    assert len(paths) == len(expected)


def test_get_valid_image_paths__glob():
    expected = SAMPLE_DATA_DIR / 'raw_with_sidecar.jpg'
    result_path = list(get_valid_image_paths([f'{SAMPLE_DATA_DIR}/*.jpg']))[0]
    assert result_path == expected

    result_path = list(get_valid_image_paths([SAMPLE_DATA_DIR / '*.jpg']))[0]
    assert result_path == expected


def test_get_valid_image_paths__recursive():
    assert len(get_valid_image_paths([ASSETS_DIR], recursive=True)) == 30


def test_get_valid_image_paths__uri():
    assert get_valid_image_paths([f'file://{APP_LOGO.absolute()}']) == {APP_LOGO}


def test_get_valid_image_paths__sidecar():
    sidecar_path = SAMPLE_DATA_DIR / 'raw_with_sidecar.xmp'
    assert len(get_valid_image_paths([sidecar_path])) == 0
    assert len(get_valid_image_paths([sidecar_path], include_sidecars=True)) == 1


def test_get_valid_image_paths__raw_with_sidecar():
    raw_path = SAMPLE_DATA_DIR / 'raw_with_sidecar.ORF'
    sidecar_path = SAMPLE_DATA_DIR / 'raw_with_sidecar.xmp'
    assert len(get_valid_image_paths([raw_path])) == 0

    # Passing a raw image (or other non-writable file) path should use its sidecar if it exists
    result_path = list(get_valid_image_paths([raw_path], include_sidecars=True))[0]
    assert result_path == sidecar_path


def test_get_valid_image_paths__glob_raw_with_sidecar():
    raw_glob = SAMPLE_DATA_DIR / '*.ORF'
    sidecar_path = SAMPLE_DATA_DIR / 'raw_with_sidecar.xmp'
    assert len(get_valid_image_paths([raw_glob])) == 0

    result_path = list(get_valid_image_paths([raw_glob], include_sidecars=True))[0]
    assert result_path == sidecar_path


def test_get_valid_image_paths__exclude_non_images(tmp_path: Path) -> None:
    notes = tmp_path / 'notes.txt'
    notes.touch()
    notes.with_suffix('.xmp').touch()
    (tmp_path / 'folder.jpg').mkdir()
    assert not get_valid_image_paths([notes, tmp_path], include_sidecars=True, include_raw=True)


def test_get_sidecar_path__case_and_precedence(tmp_path: Path) -> None:
    path = tmp_path / 'upper.JPG'
    path.touch()
    sidecar = tmp_path / 'upper.XMP'
    sidecar.touch()
    assert get_valid_image_paths([sidecar], include_sidecars=True) == {sidecar}
    assert get_sidecar_path(path) == sidecar
    alternate = tmp_path / 'upper.JPG.xMp'
    alternate.touch()
    assert get_sidecar_path(path) == alternate


def test_get_valid_image_paths__removes_duplicates():
    assert len(get_valid_image_paths([APP_LOGO, f'file://{APP_LOGO.absolute()}'])) == 1


def test_get_valid_image_paths__nonexistent():
    assert len(get_valid_image_paths(['file://nonexistent', Path('nonexistent')])) == 0


def test_get_valid_image_paths__unsupported_type():
    assert len(get_valid_image_paths([ASSETS_DIR / 'style.qss'])) == 0


@pytest.mark.parametrize(
    'filename, expected',
    [
        ('photo.ORF', True),
        ('photo.orf', True),
        ('photo.cr2', True),
        ('photo.nef', True),
        ('photo.jpg', False),
        ('photo.png', False),
        ('photo.xmp', False),
    ],
)
def test_is_raw_path(filename, expected):
    assert is_raw_path(Path(filename)) == expected


def test_get_valid_image_paths__include_raw_file():
    raw_path = SAMPLE_DATA_DIR / 'raw_with_sidecar.ORF'
    assert len(get_valid_image_paths([raw_path])) == 0
    results = get_valid_image_paths([raw_path], include_raw=True)
    assert raw_path in results


def test_get_valid_image_paths__include_raw_dir():
    results_without = get_valid_image_paths([SAMPLE_DATA_DIR], include_raw=False)
    results_with = get_valid_image_paths([SAMPLE_DATA_DIR], include_raw=True)
    assert len(results_with) > len(results_without)

    raw_paths = results_with - results_without
    assert all(is_raw_path(p) for p in raw_paths)


def test_get_valid_image_paths__include_raw_without_sidecar():
    """RAW files without sidecars are accepted directly when include_raw=True"""
    raw_path = SAMPLE_DATA_DIR / 'raw_without_sidecar.ORF'
    assert len(get_valid_image_paths([raw_path])) == 0
    results = get_valid_image_paths([raw_path], include_raw=True)
    assert raw_path in results


@pytest.mark.parametrize('ext', RAW_FILETYPES)
def test_raw_filetypes_recognized(ext, tmp_path):
    """Every extension in RAW_FILETYPES should be recognized by is_raw_path, and by
    is_image_path only when include_raw=True"""
    path = tmp_path / f'photo{ext.lstrip("*")}'
    path.touch()

    assert is_raw_path(path) is True
    assert is_image_path(path, include_raw=True) is True
    assert is_image_path(path, include_raw=False) is False


def test_get_valid_image_paths__raw_without_sidecar_logged(caplog: pytest.LogCaptureFixture):
    """A RAW path is skipped with a warning if RAW images are disabled and it has no sidecar"""
    raw_path = SAMPLE_DATA_DIR / 'raw_without_sidecar.ORF'
    assert get_valid_image_paths([raw_path], include_sidecars=True) == set()
    assert 'no sidecar was found' in caplog.text

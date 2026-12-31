"""Tests for naturtag/storage/remote_images.py"""

from functools import partial
from io import BytesIO
from unittest.mock import MagicMock, create_autospec, patch

import pytest
from PIL import Image
from pyinaturalist import ClientSession, Photo
from requests_mock import Mocker

from naturtag.storage.remote_images import ImageFetcher, _cache_key
from test.conftest import _make_rotated_jpeg

THUMB_URL = 'https://static.inaturalist.org/photos/10/square.jpg'


MEDIUM_URL = 'https://static.inaturalist.org/photos/10/medium.jpg'


def _fetcher(tmp_path) -> ImageFetcher:
    """Make a fetcher with a separate mock for each session"""
    with patch('naturtag.storage.remote_images.ClientSession', side_effect=lambda **_: MagicMock()):
        return ImageFetcher(cache_path=tmp_path / 'images.db')


@pytest.fixture
def fetcher(tmp_path) -> ImageFetcher:
    f = _fetcher(tmp_path)
    f.get_image = create_autospec(f.get_image)  # type: ignore[method-assign]
    return f


def test_precache_image(tmp_path):
    """precache_image downloads and caches each URL with the precache session, and skips URLs
    that are already cached
    """
    fetcher = _fetcher(tmp_path)
    fetcher.precache_session.get.return_value.content = b'data'
    fetcher.precache_image([THUMB_URL, MEDIUM_URL])
    fetcher.precache_image([THUMB_URL])

    assert fetcher.precache_session.get.call_count == 2
    fetcher.session.get.assert_not_called()
    assert fetcher.get_image(Photo(url=MEDIUM_URL)) == b'data'


def test_precache_image__empty(tmp_path):
    """precache_image does nothing for an empty URL list."""
    fetcher = _fetcher(tmp_path)
    fetcher.precache_image([])

    fetcher.precache_session.get.assert_not_called()


def test_precache_image__suppresses_errors(tmp_path):
    """precache_image suppresses exceptions and continues processing remaining URLs."""
    fetcher = _fetcher(tmp_path)
    fetcher.precache_session.get.side_effect = [
        OSError('Network error'),
        MagicMock(content=b'data'),
    ]

    fetcher.precache_image([THUMB_URL, MEDIUM_URL])

    assert fetcher.precache_session.get.call_count == 2
    assert fetcher.get_image(Photo(url=MEDIUM_URL)) == b'data'


def test_get_image__uses_display_session(tmp_path):
    """Images requested for display don't wait on the precache rate limit"""
    fetcher = _fetcher(tmp_path)
    fetcher.session.get.return_value.content = b'data'

    assert fetcher.get_image(Photo(url=THUMB_URL)) == b'data'
    fetcher.precache_session.get.assert_not_called()


@pytest.mark.parametrize('method', ['get_image', 'precache_image'])
def test_download__real_sessions(tmp_path, requests_mock: Mocker, method):
    """Images can be downloaded and cached using real sessions, including their rate limits"""
    # Keep session cache and rate limit files out of the user data dir
    session_class = partial(
        ClientSession,
        cache_file=tmp_path / 'api_requests.db',
        ratelimit_path=tmp_path / 'api_ratelimit.db',
    )
    with patch('naturtag.storage.remote_images.ClientSession', session_class):
        fetcher = ImageFetcher(cache_path=tmp_path / 'images.db')
    requests_mock.get(THUMB_URL, content=b'data')
    photo = Photo(url=THUMB_URL)

    # precache_image suppresses errors, so check the cache directly
    if method == 'get_image':
        fetcher.get_image(photo)
    else:
        fetcher.precache_image([THUMB_URL])

    assert fetcher.image_cache[_cache_key(photo, THUMB_URL)] == b'data'
    assert requests_mock.call_count == 1


def test_get_qimage__local_path__exif_orientation(fetcher, tmp_path, qapp):
    path = _make_rotated_jpeg(tmp_path / 'rotated.jpg')
    image = fetcher.get_qimage(path=path)
    assert (image.width(), image.height()) == (100, 200)
    fetcher.get_image.assert_not_called()


def _jpeg_bytes(size: tuple[int, int]) -> bytes:
    buffer = BytesIO()
    Image.new('RGB', size).save(buffer, format='JPEG')
    return buffer.getvalue()


@pytest.mark.parametrize(
    'cached, expected_width',
    [
        ({}, None),
        ({'square': _jpeg_bytes((20, 20))}, 20),
        ({'medium': _jpeg_bytes((50, 50)), 'square': _jpeg_bytes((20, 20))}, 50),
        ({'medium': b'corrupt', 'small': _jpeg_bytes((30, 30))}, 30),
        ({'medium': b'corrupt'}, None),
    ],
    ids=['miss', 'square_only', 'prefers_medium', 'skips_corrupt', 'only_corrupt'],
)
def test_get_cached_qimage(fetcher, qapp, cached, expected_width):
    """get_cached_qimage returns the first valid cached size, or None, without downloading"""
    photo = Photo(id=10, url=THUMB_URL)
    for size, data in cached.items():
        fetcher.image_cache[_cache_key(photo, photo.url_size(size))] = data

    image = fetcher.get_cached_qimage(photo)

    if expected_width is None:
        assert image is None
    else:
        assert image.width() == expected_width
    fetcher.get_image.assert_not_called()
    fetcher.session.get.assert_not_called()


def test_get_cached_qimage__matches_get_image_cache(tmp_path, qapp):
    """An image downloaded by get_image is found by get_cached_qimage"""
    fetcher = _fetcher(tmp_path)
    fetcher.session.get.return_value.content = _jpeg_bytes((50, 50))
    photo = Photo(id=10, url=THUMB_URL)

    fetcher.get_image(photo, size='medium')
    image = fetcher.get_cached_qimage(photo)

    assert image is not None and image.width() == 50
    fetcher.session.get.assert_called_once()


@pytest.mark.parametrize(
    'request_kwargs',
    [{'url': MEDIUM_URL}, {'photo': Photo(id=10, url=THUMB_URL), 'size': 'medium'}],
    ids=['url', 'photo'],
)
def test_get_local_qimage__cached(tmp_path, qapp, request_kwargs):
    """Only images that were previously downloaded are returned"""
    fetcher = _fetcher(tmp_path)
    fetcher.session.get.return_value.content = _jpeg_bytes((50, 50))
    assert fetcher.get_local_qimage(**request_kwargs) is None
    fetcher.session.get.assert_not_called()

    fetcher.get_qimage(**request_kwargs)
    assert fetcher.get_local_qimage(**request_kwargs).width() == 50
    fetcher.session.get.assert_called_once()


def test_get_local_qimage__single_read(tmp_path, qapp):
    """A cached image is only read from the cache once"""
    fetcher = _fetcher(tmp_path)
    fetcher.image_cache = MagicMock()
    fetcher.image_cache.__getitem__.return_value = _jpeg_bytes((50, 50))

    assert fetcher.get_local_qimage(url=MEDIUM_URL).width() == 50
    fetcher.image_cache.__getitem__.assert_called_once()
    fetcher.image_cache.__contains__.assert_not_called()


def test_get_local_qimage__path(fetcher, tmp_path, qapp):
    path = _make_rotated_jpeg(tmp_path / 'image.jpg')
    assert fetcher.get_local_qimage(path=path).width() == 100

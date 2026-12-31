from hashlib import md5
from logging import getLogger
from pathlib import Path
from typing import TYPE_CHECKING, Optional, Sequence

from pyinaturalist import ClientSession, Photo
from pyinaturalist.converters import format_file_size
from requests_cache import SQLiteDict
from requests_ratelimiter import InMemoryBucket

from naturtag.constants import IMAGE_CACHE, PathOrStr

if TYPE_CHECKING:
    from PySide6.QtGui import QImage, QPixmap

logger = getLogger(__name__)

# Rate limits for images requested for display.
# Note: per-minute limits must not exceed per_second * 60; the rate limiter raises an error if a
# longer interval allows a higher average rate than a shorter one.
IMAGE_PER_SECOND = 5
IMAGE_PER_MINUTE = 300
# Rate limits for background precaching, separate from (and in addition to) on-demand image requests
PRECACHE_PER_SECOND = 1
PRECACHE_PER_MINUTE = 60


class ImageFetcher:
    """Fetches and caches remote images (mainly taxon and observation thumbnails)"""

    def __init__(self, cache_path: Path = IMAGE_CACHE):
        self.session = ClientSession(per_second=IMAGE_PER_SECOND, per_minute=IMAGE_PER_MINUTE)
        # Background precaching uses its own in-memory rate limit, so it doesn't delay images
        # requested for display
        self.precache_session = ClientSession(
            per_second=PRECACHE_PER_SECOND,
            per_minute=PRECACHE_PER_MINUTE,
            bucket_class=InMemoryBucket,
        )
        # Use manual image cache instead of HTTP cache
        self.session.settings.disabled = True
        self.precache_session.settings.disabled = True
        self.image_cache = SQLiteDict(cache_path, 'images', serializer=None)

    def get_image(
        self, photo: Photo, url: Optional[str] = None, size: Optional[str] = None
    ) -> bytes:
        """Get an image from the cache, if it exists; otherwise, download and cache a new one"""
        url = resolve_url(photo, url, size)
        if not url:
            raise ValueError('No URL or photo object specified')
        return self._download(photo, url, self.session)

    def precache_image(self, urls: list[str]):
        """Fetch and cache images at the given URLs, suppressing any errors.

        Intended for background preloading where individual failures should not
        interrupt the overall process.
        """
        for url in urls:
            try:
                self._download(Photo(url=url), url, self.precache_session)
            except Exception:
                logger.warning(f'Failed to cache image: {url}')

    def _download(self, photo: Photo, url: str, session: ClientSession) -> bytes:
        """Get an image from the cache, or download and cache it with the given session"""
        image_hash = _cache_key(photo, url)
        try:
            return self.image_cache[image_hash]
        except KeyError:
            pass

        data = session.get(url).content
        self.image_cache[image_hash] = data
        return data

    def get_qimage(
        self,
        path: Optional[PathOrStr] = None,
        photo: Optional[Photo] = None,
        url: Optional[str] = None,
        size: Optional[str] = None,
    ) -> 'QImage':
        """Fetch a QImage from either a local path or remote URL (thread-safe)"""
        from PySide6.QtGui import QImage

        from naturtag.utils.thumbnails import read_qimage

        if path:
            return read_qimage(path)

        if url and not photo:
            photo = Photo(url=url)
        image = QImage()
        image.loadFromData(self.get_image(photo, url, size), format=photo.ext)  # type: ignore
        return image

    def get_local_qimage(
        self,
        path: Optional[PathOrStr] = None,
        photo: Optional[Photo] = None,
        url: Optional[str] = None,
        size: Optional[str] = None,
    ) -> Optional['QImage']:
        """Get an image without downloading it: either from a local path, or a previously cached
        remote image (thread-safe). Takes the same arguments as :py:meth:`get_qimage`.

        Returns:
            The image, or ``None`` if it needs to be downloaded
        """
        url = resolve_url(photo, url, size)
        if path or (url and _cache_key(photo or Photo(url=url), url) in self.image_cache):
            return self.get_qimage(path, photo, url)
        return None

    def get_cached_qimage(
        self, photo: Photo, sizes: Sequence[str] = ('medium', 'small', 'square')
    ) -> Optional['QImage']:
        """Get the first valid image for a photo that's already cached, trying each size in order.
        This never downloads anything.

        Returns:
            A cached image, or ``None`` if no usable size is cached
        """
        from PySide6.QtGui import QImage

        for size in sizes:
            if not (url := photo.url_size(size)):
                continue
            try:
                data = self.image_cache[_cache_key(photo, url)]
            except KeyError:
                continue
            image = QImage()
            if image.loadFromData(data, format=photo.ext) and not image.isNull():  # type: ignore
                return image
            logger.debug(f'Skipping invalid cached image: {url}')
        return None

    def get_pixmap(
        self,
        path: Optional[PathOrStr] = None,
        photo: Optional[Photo] = None,
        url: Optional[str] = None,
        size: Optional[str] = None,
    ) -> 'QPixmap':
        """Fetch a pixmap from either a local path or remote URL.
        Must be called from the GUI thread since QPixmap is a paint device.
        """
        from PySide6.QtGui import QPixmap

        return QPixmap.fromImage(self.get_qimage(path, photo, url, size))

    def cache_size(self) -> str:
        """Get the total cache size in bytes, and the number of cached files"""
        size = format_file_size(self.image_cache.size)
        return f'{size} ({len(self.image_cache)} files)'


def resolve_url(
    photo: Optional[Photo] = None, url: Optional[str] = None, size: Optional[str] = None
) -> Optional[str]:
    """Get the URL for an image request: an explicit URL, or a photo URL at the given size"""
    if url:
        return url
    if photo:
        return photo.url_size(size) if size else photo.url
    return None


def _cache_key(photo: Photo, url: str) -> str:
    """Get the image cache key for a photo at the given URL"""
    return f'{get_url_hash(url)}.{photo.ext}'


def get_url_hash(url: str) -> str:
    """Generate a hash to use as a cache key from an image URL, appended with the file extension

    Args:
        source: File path or URI for image source
    """
    thumbnail_hash = md5(url.encode()).hexdigest()
    ext = Photo(url=url).ext
    return f'{thumbnail_hash}.{ext}'

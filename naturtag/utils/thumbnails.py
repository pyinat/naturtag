"""Utilities for generating image thumbnails"""

from io import BytesIO, IOBase
from logging import getLogger
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image
from PIL.ImageOps import exif_transpose, flip

from naturtag.constants import EXIF_ORIENTATION_ID, SIZE_DEFAULT, Dimensions, PathOrStr
from naturtag.utils.image_glob import is_raw_path

if TYPE_CHECKING:
    from PySide6.QtGui import QImage

logger = getLogger().getChild(__name__)


def generate_thumbnail(
    path: PathOrStr,
    target_size: Dimensions = SIZE_DEFAULT,
    default_flip: bool = True,
) -> 'QImage':
    """Generate a thumbnail from the source image (thread-safe)

    Args:
        path: Image file path
        target_size: Max dimensions for thumbnail

    Returns:
        Thumbnail data as a QImage

    Raises:
        Exception: If the thumbnail cannot be generated
    """
    logger.debug(f'Thumbnails: Generating {target_size} thumbnail for {path}')

    # Resize if necessary, or just copy the image to the cache if it's already thumbnail size
    image = _get_orientated_image(path, default_flip=default_flip)
    image = _crop_square(image)
    if image.size[0] > target_size[0] or image.size[1] > target_size[1]:
        image.thumbnail(target_size)
    else:
        logger.debug(f'Thumbnails: Image is already thumbnail size: ({image.size})')

    from PIL.ImageQt import ImageQt

    # Note: copy() is important; otherwise the QImage can become dangling if the PIL Image is GC'd
    return ImageQt(image).copy()


def generate_preview(path: PathOrStr) -> 'QImage':
    """Load a full-size, orientation-corrected preview image (RAW-aware, uncropped)"""
    from PIL.ImageQt import ImageQt

    image = _get_orientated_image(Path(path))
    return ImageQt(image).copy()


def read_qimage(path: PathOrStr) -> 'QImage':
    """Read a local (non-RAW) image file, with EXIF orientation applied (thread-safe)

    Args:
        path: Image file path

    Returns:
        The decoded image, or a null QImage if it can't be read
    """
    from PySide6.QtGui import QImageReader

    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    image = reader.read()
    if image.isNull():
        logger.warning(f'Failed to read image {path}: {reader.errorString()}')
    return image


def _get_orientated_image(source, default_flip: bool = True) -> Image.Image:
    """Load and rotate/transpose image according to EXIF orientation, if any.
    If missing orientation and the image was fetched from iNat, it will be vertically mirrored.
    """
    if isinstance(source, Path) and is_raw_path(source):
        image = _open_raw_image(source)
    else:
        image = Image.open(source)

    exif = image.getexif()

    if exif.get(EXIF_ORIENTATION_ID):
        image = exif_transpose(image)
    # TODO: In the future there may be more cases than just local images and remote images from iNat
    elif default_flip and isinstance(source, IOBase):
        image = flip(image)

    return image


def _open_raw_image(path: Path) -> Image.Image:
    """Extract embedded thumbnail from a RAW file using rawpy"""
    # Lazy import to avoid loading C extension at module level
    import rawpy

    with rawpy.imread(str(path)) as raw:
        try:
            thumb = raw.extract_thumb()
        except rawpy.LibRawNoThumbnailError as e:
            raise ValueError('No embedded thumbnail found in RAW file') from e

    if thumb.format == rawpy.ThumbFormat.JPEG:
        return Image.open(BytesIO(thumb.data))
    # bitmap data is a numpy array (height, width, 3)
    elif thumb.format == rawpy.ThumbFormat.BITMAP:
        return Image.fromarray(thumb.data)
    else:
        raise ValueError(f'Unsupported thumbnail format: {thumb.format}')


def _crop_square(image: Image.Image) -> Image.Image:
    """Crop an image into a square (retaining dimension of short edge)"""
    width, height = image.size
    short_edge = min(width, height)
    if width == height:
        return image

    return image.crop(
        (
            (width - short_edge) // 2,
            (height - short_edge) // 2,
            (width + short_edge) // 2,
            (height + short_edge) // 2,
        )
    )

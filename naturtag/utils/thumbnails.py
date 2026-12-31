"""Utilities for generating image thumbnails"""

from io import BytesIO, IOBase
from logging import getLogger
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from attr import frozen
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

    # Resize if necessary, or just copy the image to the cache if it's already thumbnail size.
    # Use a square draft size so the short edge (kept by the square crop) stays sharp.
    draft_edge = max(target_size)
    image = _get_orientated_image(
        path, default_flip=default_flip, draft_size=(draft_edge, draft_edge)
    )
    image = _crop_square(image)
    if image.size[0] > target_size[0] or image.size[1] > target_size[1]:
        image.thumbnail(target_size)
    else:
        logger.debug(f'Thumbnails: Image is already thumbnail size: ({image.size})')

    from PIL.ImageQt import ImageQt

    # Note: copy() is important; otherwise the QImage can become dangling if the PIL Image is GC'd
    return ImageQt(image).copy()


def generate_preview(path: PathOrStr, max_size: Optional[Dimensions] = None) -> 'QImage':
    """Load an orientation-corrected preview image (RAW-aware, uncropped)

    Args:
        path: Image file path
        max_size: Fit the preview within these dimensions, preserving aspect ratio. Smaller
            images are not enlarged.
    """
    from PIL.ImageQt import ImageQt

    # The image may be rotated after decoding, so request a square draft size that covers both
    # orientations
    draft_size = (max(max_size), max(max_size)) if max_size else None
    image = _get_orientated_image(Path(path), draft_size=draft_size)
    if max_size:
        image.thumbnail(max_size)
    return ImageQt(image).copy()


def read_qimage(path: PathOrStr, max_size: Optional[Dimensions] = None) -> 'QImage':
    """Read a local (non-RAW) image file, with EXIF orientation applied (thread-safe)

    Args:
        path: Image file path
        max_size: Decode at a reduced size that fits within these dimensions, preserving aspect
            ratio. Smaller images are not enlarged.

    Returns:
        The decoded image, or a null QImage if it can't be read
    """
    from PySide6.QtCore import QSize, Qt
    from PySide6.QtGui import QImageIOHandler, QImageReader

    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    if max_size:
        # The scaled size applies before the EXIF transform, so fit the stored image into a
        # rotated box if the transform will rotate it
        box = QSize(*max_size)
        if reader.transformation() & QImageIOHandler.TransformationRotate90:
            box = box.transposed()
        source_size = reader.size()
        if source_size.isValid() and (
            source_size.width() > box.width() or source_size.height() > box.height()
        ):
            reader.setScaledSize(source_size.scaled(box, Qt.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        logger.warning(f'Failed to read image {path}: {reader.errorString()}')
    return image


def load_local_image(path: Path, max_size: Optional[Dimensions] = None) -> 'QImage':
    """Decode a local image file for display (thread-safe). RAW files use their embedded preview.

    Args:
        path: Image file path
        max_size: Fit the image within these dimensions, without enlarging smaller images

    Raises:
        Exception: If the image can't be decoded
    """
    if is_raw_path(path):
        return generate_preview(path, max_size)
    return read_qimage(path, max_size)


@frozen
class FrameKey:
    """Identifies a decoded fullscreen image: a version of an image file, at a target size in
    physical pixels
    """

    path: Path
    mtime_ns: int
    file_size: int
    target_size: Dimensions


def load_local_frame(
    path: Path, target_size: Dimensions, cached: frozenset[FrameKey] = frozenset()
) -> tuple[FrameKey, Optional['QImage']]:
    """Get the current version of an image file, and decode it to fit within the target size
    (thread-safe).

    Args:
        path: Image file path
        target_size: Maximum image size, in physical pixels
        cached: Frames that are already decoded. If the current version is one of these, it's not
            decoded again.

    Returns:
        The frame key, and the decoded image (or ``None`` if it's already cached)
    """
    stat = path.stat()
    key = FrameKey(path, stat.st_mtime_ns, stat.st_size, target_size)
    if key in cached:
        return key, None
    return key, load_local_image(path, target_size)


def _get_orientated_image(
    source, default_flip: bool = True, draft_size: Optional[Dimensions] = None
) -> Image.Image:
    """Load and rotate/transpose image according to EXIF orientation, if any.
    If missing orientation and the image was fetched from iNat, it will be vertically mirrored.

    Args:
        draft_size: For JPEGs (including JPEG previews embedded in RAW files), decode at a reduced
            scale where each side is still at least this size
    """
    if isinstance(source, Path) and is_raw_path(source):
        image = _open_raw_image(source)
    else:
        image = Image.open(source)

    if draft_size and image.format == 'JPEG':
        # Mode None keeps the original mode, which avoids conversion issues with grayscale and
        # CMYK images
        image.draft(None, draft_size)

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

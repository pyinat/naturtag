"""Tests for thumbnail generation utilities"""

from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image
from PySide6.QtGui import QImage

from naturtag.utils.thumbnails import (
    _open_raw_image,
    generate_preview,
    generate_thumbnail,
    load_local_frame,
    load_local_image,
    read_qimage,
    read_stable,
)
from test.conftest import SAMPLE_DATA_DIR, _qimage

SAMPLE_RAW_FILES = [SAMPLE_DATA_DIR / 'IMG20210310_120958.ORF', SAMPLE_DATA_DIR / 'DSC05627.ARW']


@pytest.fixture
def sample_image(tmp_path):
    """Create a sample image file for testing"""
    img = Image.new('RGB', (300, 200), color='blue')
    img_path = tmp_path / 'test.jpg'
    img.save(img_path)
    return img_path


def _make_jpeg_bytes(size: tuple[int, int] = (100, 100), color: str = 'red') -> bytes:
    buf = BytesIO()
    Image.new('RGB', size, color=color).save(buf, format='JPEG')
    return buf.getvalue()


@pytest.fixture
def mock_rawpy():
    """Mock rawpy module - patched at builtins level since it's lazy-imported"""
    import sys
    from enum import Enum

    mock = MagicMock()

    # Create mock ThumbFormat enum to match rawpy's API
    class MockThumbFormat(Enum):
        JPEG = 0
        BITMAP = 1
        UNKNOWN = 2

    mock.ThumbFormat = MockThumbFormat
    sys.modules['rawpy'] = mock
    yield mock
    # Remove all rawpy submodules so real rawpy can re-import cleanly in later tests
    for key in [k for k in sys.modules if k == 'rawpy' or k.startswith('rawpy.')]:
        del sys.modules[key]


def _setup_rawpy_mock(mock_rawpy, thumb_data, thumb_format_enum):
    """Helper to set up rawpy mock with thumbnail data"""
    mock_raw = MagicMock()
    # MagicMock.__enter__ returns a new mock by default, not self — wire it explicitly
    mock_raw.__enter__ = MagicMock(return_value=mock_raw)
    mock_raw.__exit__ = MagicMock(return_value=False)
    # rawpy returns a Thumbnail namedtuple with .format and .data
    thumb = MagicMock()
    thumb.format = thumb_format_enum
    thumb.data = thumb_data
    mock_raw.extract_thumb.return_value = thumb
    mock_rawpy.imread.return_value = mock_raw
    return mock_raw


@pytest.mark.parametrize(
    'thumb_data, thumb_format, expected_size, expected_mode',
    [
        (
            _make_jpeg_bytes((100, 100)),
            'JPEG',
            (100, 100),
            'RGB',
        ),
        (
            np.full((100, 100, 3), [255, 0, 0], dtype=np.uint8),
            'BITMAP',
            (100, 100),
            'RGB',
        ),
    ],
)
def test_open_raw_image__mock_raw(
    mock_rawpy, thumb_data, thumb_format, expected_size, expected_mode
):
    """Test extracting JPEG and BITMAP thumbnails from a mock raw file"""
    _setup_rawpy_mock(mock_rawpy, thumb_data, mock_rawpy.ThumbFormat[thumb_format])

    result = _open_raw_image(Path('test.ORF'))
    assert isinstance(result, Image.Image)
    assert result.size == expected_size
    assert result.mode == expected_mode
    mock_rawpy.imread.assert_called_once_with('test.ORF')


@pytest.mark.parametrize('raw_path', SAMPLE_RAW_FILES)
def test_open_raw_image__real_raw(raw_path):
    """Integration test with real (but minimized) RAW files"""
    result = _open_raw_image(raw_path)

    assert isinstance(result, Image.Image)
    assert result.mode == 'RGB'
    width, height = result.size
    assert width > 0 and height > 0

    # Verify thumbnail can be saved and reloaded without corruption
    buffer = BytesIO()
    result.save(buffer, format='JPEG')
    buffer.seek(0)
    reloaded = Image.open(buffer)
    assert reloaded.size == result.size


def test_open_raw_image_imread_error(mock_rawpy):
    """Test that exceptions propagate when imread fails"""
    mock_rawpy.imread.side_effect = OSError('No thumbnail found')

    with pytest.raises(OSError, match='No thumbnail found'):
        _open_raw_image(Path('test.ORF'))


def test_open_raw_image_no_thumbnail(mock_rawpy):
    """Test that LibRawNoThumbnailError is converted to a friendly ValueError"""

    # Define a real exception class so it can be raised as a side_effect
    class FakeLibRawNoThumbnailError(Exception):
        pass

    mock_rawpy.LibRawNoThumbnailError = FakeLibRawNoThumbnailError

    mock_raw = MagicMock()
    mock_raw.__enter__ = MagicMock(return_value=mock_raw)
    mock_raw.__exit__ = MagicMock(return_value=False)
    mock_raw.extract_thumb.side_effect = FakeLibRawNoThumbnailError
    mock_rawpy.imread.return_value = mock_raw

    with pytest.raises(ValueError, match='No embedded thumbnail found in RAW file'):
        _open_raw_image(Path('test.ORF'))


def test_open_raw_image_unsupported_format(mock_rawpy):
    """Test that an unsupported ThumbFormat enum value raises ValueError"""
    _setup_rawpy_mock(mock_rawpy, b'', mock_rawpy.ThumbFormat.UNKNOWN)

    with pytest.raises(ValueError, match='Unsupported thumbnail format'):
        _open_raw_image(Path('test.ORF'))


def test_generate_thumbnail_regular_file_unchanged(sample_image):
    """Test that regular (non-RAW) file thumbnail generation still works"""
    result = generate_thumbnail(sample_image)
    assert result is not None
    assert result.width() == 200  # Cropped to square (short edge)
    assert result.height() == 200
    color = result.pixelColor(0, 0)
    assert (
        color.blue() > color.red() and color.blue() > color.green()
    )  # Verify dominant channel is blue


def test_generate_thumbnail__mock_raw(sample_image, mock_rawpy):
    """Test end-to-end thumbnail generation for RAW file"""
    _setup_rawpy_mock(
        mock_rawpy, _make_jpeg_bytes((100, 100), color='green'), mock_rawpy.ThumbFormat.JPEG
    )

    raw_path = sample_image.parent / 'test.ORF'
    sample_image.rename(raw_path)

    result = generate_thumbnail(raw_path)
    assert result is not None
    assert result.width() == 100
    assert result.height() == 100
    mock_rawpy.imread.assert_called_once_with(str(raw_path))


@pytest.mark.parametrize('raw_path', SAMPLE_RAW_FILES)
def test_generate_thumbnail__real_raw(raw_path):
    """RAW file -> rawpy extraction -> PIL -> Qt QImage"""
    result = generate_thumbnail(raw_path)

    assert result is not None
    assert result.width() > 0
    assert result.height() > 0


def test_generate_preview_regular_file_unchanged(sample_image):
    """Unlike generate_thumbnail, generate_preview should not crop to a square"""
    result = generate_preview(sample_image)
    assert result.width() == 300
    assert result.height() == 200


@pytest.mark.parametrize('raw_path', SAMPLE_RAW_FILES)
def test_generate_preview__real_raw(raw_path):
    """generate_preview should return the full (uncropped) embedded RAW preview"""
    result = generate_preview(raw_path)

    assert result is not None
    assert result.width() > 0
    assert result.height() > 0


def test_generate_preview__preserves_aspect_ratio():
    """generate_preview should keep the source aspect ratio, unlike generate_thumbnail
    which crops to a square"""
    raw_path = SAMPLE_DATA_DIR / 'IMG20210310_120958.ORF'

    preview = generate_preview(raw_path)
    thumbnail = generate_thumbnail(raw_path)

    assert preview.width() != preview.height()
    assert thumbnail.width() == thumbnail.height()


@pytest.mark.parametrize(
    'orientation, expected_size',
    [(None, (200, 100)), (1, (200, 100)), (6, (100, 200))],
    ids=['no_exif', 'normal', 'rotate_90'],
)
def test_read_qimage__exif_orientation(tmp_path, qapp, orientation, expected_size):
    """read_qimage() applies EXIF orientation, e.g. swapping dimensions for a 90° rotation"""
    path = tmp_path / 'image.jpg'
    image = Image.new('RGB', (200, 100))
    exif = image.getexif()
    if orientation:
        exif[0x0112] = orientation
    image.save(path, exif=exif)

    qimage = read_qimage(path)
    assert (qimage.width(), qimage.height()) == expected_size


def test_read_qimage__invalid_file(tmp_path, qapp):
    path = tmp_path / 'invalid.jpg'
    path.write_bytes(b'not an image')
    assert read_qimage(path).isNull()


def _save_image(path: Path, size: tuple[int, int], orientation: int | None = None) -> Path:
    image = Image.new('RGB', size)
    exif = image.getexif()
    if orientation:
        exif[0x0112] = orientation
    image.save(path, exif=exif)
    return path


# Each case: stored size, EXIF orientation, max size, expected decoded size
SIZED_DECODE_CASES = [
    ((4000, 3000), 1, (800, 450), (600, 450)),
    ((4000, 3000), 6, (800, 450), (338, 450)),
    ((3000, 4000), 1, (450, 800), (450, 600)),
    ((4000, 3000), 6, (450, 800), (450, 600)),
    ((100, 50), 6, (800, 450), (50, 100)),
]
SIZED_DECODE_IDS = ['landscape', 'rotated', 'portrait', 'rotated_to_fit', 'no_enlargement']


@pytest.mark.parametrize('ext', ['jpg', 'png'])
@pytest.mark.parametrize(
    'stored_size, orientation, max_size, expected_size', SIZED_DECODE_CASES, ids=SIZED_DECODE_IDS
)
def test_read_qimage__max_size(
    tmp_path, qapp, ext, stored_size, orientation, max_size, expected_size
):
    """read_qimage() decodes at a reduced size that fits within max_size after EXIF orientation is
    applied, without enlarging small images
    """
    path = _save_image(tmp_path / f'image.{ext}', stored_size, orientation)
    qimage = read_qimage(path, max_size)
    width, height = qimage.width(), qimage.height()

    assert width <= max_size[0] and height <= max_size[1]
    # PNG doesn't store EXIF orientation in a way Qt applies, so only check bounds for PNG
    if ext == 'jpg':
        assert abs(width - expected_size[0]) <= 1 and abs(height - expected_size[1]) <= 1


@pytest.mark.parametrize(
    'stored_size, orientation, max_size, expected_size', SIZED_DECODE_CASES, ids=SIZED_DECODE_IDS
)
def test_generate_preview__max_size(
    tmp_path, qapp, stored_size, orientation, max_size, expected_size
):
    path = _save_image(tmp_path / 'image.jpg', stored_size, orientation)
    preview = generate_preview(path, max_size)
    assert abs(preview.width() - expected_size[0]) <= 1
    assert abs(preview.height() - expected_size[1]) <= 1


@pytest.mark.parametrize(
    'thumb_data, thumb_format',
    [
        (_make_jpeg_bytes((4000, 3000)), 'JPEG'),
        (np.zeros((3000, 4000, 3), dtype=np.uint8), 'BITMAP'),
    ],
)
def test_generate_preview__max_size__raw(mock_rawpy, qapp, thumb_data, thumb_format):
    """Both embedded RAW preview formats are fit within max_size"""
    _setup_rawpy_mock(mock_rawpy, thumb_data, mock_rawpy.ThumbFormat[thumb_format])
    preview = generate_preview(Path('test.ORF'), (800, 450))
    assert (preview.width(), preview.height()) == (600, 450)


def test_generate_thumbnail__large_jpeg(tmp_path, qapp):
    """A large JPEG is decoded at a reduced scale, but the square thumbnail is still full size"""
    path = _save_image(tmp_path / 'image.jpg', (4000, 3000), orientation=6)
    thumbnail = generate_thumbnail(path, (250, 250))
    assert (thumbnail.width(), thumbnail.height()) == (250, 250)


@pytest.mark.parametrize('raw', [False, True])
def test_load_local_image(raw, tmp_path):
    if raw:
        path = SAMPLE_DATA_DIR / 'IMG20210310_120958.ORF'
    else:
        path = tmp_path / 'test.png'
        Image.new('RGB', (30, 20)).save(path)

    image = load_local_image(path)

    assert isinstance(image, QImage)
    assert not image.isNull()


# --- Reading files that are being modified ---


def _append(path: Path):
    with path.open('ab') as f:
        f.write(b'0')


@pytest.fixture
def mock_sleep():
    with patch('naturtag.utils.thumbnails.sleep') as mock_sleep:
        yield mock_sleep


@pytest.mark.parametrize('failure', [OSError('truncated'), QImage()], ids=['error', 'null_image'])
def test_read_stable__changed_after_failure(sample_image, mock_sleep, failure):
    """A failed read is retried if the file changes, including during the wait after the failure"""
    image = _qimage(10, 10)
    read = MagicMock(side_effect=[failure, image])
    mock_sleep.side_effect = lambda _: _append(sample_image)

    stat, result = read_stable(sample_image, read)

    assert result is image
    assert stat.st_size == sample_image.stat().st_size
    assert read.call_count == 2


def test_read_stable__changed_while_reading(sample_image, mock_sleep):
    """An image is read again if the file changed, since it may only be partly decoded. After the
    last attempt, the latest image is returned.
    """
    images = [_qimage(10, 10) for _ in range(3)]
    remaining = iter(images)

    def read():
        _append(sample_image)
        return next(remaining)

    assert read_stable(sample_image, read)[1] is images[-1]
    mock_sleep.assert_not_called()


def test_read_stable__unchanged(sample_image, mock_sleep):
    """Reads of an unchanged file aren't repeated"""
    read = MagicMock(side_effect=OSError('corrupt'))
    with pytest.raises(OSError, match='corrupt'):
        read_stable(sample_image, read)
    read.assert_called_once()

    read = MagicMock(return_value=QImage())
    assert read_stable(sample_image, read)[1].isNull()
    read.assert_called_once()


def test_read_stable__missing_file(tmp_path, mock_sleep):
    with pytest.raises(FileNotFoundError):
        read_stable(tmp_path / 'missing.jpg', MagicMock())
    mock_sleep.assert_not_called()


def test_load_local_frame__changed_while_reading(sample_image, qapp):
    """The frame key matches the version of the file that was decoded"""
    calls = []

    def load(path, max_size):
        if not calls:
            _append(path)
        calls.append(path)
        return read_qimage(path, max_size)

    with patch('naturtag.utils.thumbnails.load_local_image', load):
        key, image = load_local_frame(sample_image, (100, 100))

    assert len(calls) == 2
    assert key.file_size == sample_image.stat().st_size
    assert image is not None and image.width() == 100

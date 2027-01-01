import shutil
from unittest.mock import MagicMock, patch

import pyexiv2
import pytest

from naturtag.metadata import BaseMetadata
from test.conftest import DEMO_IMAGES_DIR, SAMPLE_DATA_DIR

DEMO_IMAGE = DEMO_IMAGES_DIR / '78513963.jpg'


def test_read_metadata():
    meta = BaseMetadata(DEMO_IMAGE)
    assert meta.exif['Exif.GPSInfo.GPSLatitudeRef'] == 'N'
    assert meta.xmp['Xmp.dwc.institutionCode'] == 'iNaturalist'
    assert 'taxonomy:class=Insecta' in meta.iptc['Iptc.Application2.Subject']


def test_read_metadata__nonexistent_file():
    meta = BaseMetadata('/nonexistent/path/image.jpg')
    assert meta.exif == {}
    assert meta.iptc == {}
    assert meta.xmp == {}


def test_read_metadata__merges_sidecar():
    """XMP sidecar data should be merged into the image's metadata"""
    meta = BaseMetadata(DEMO_IMAGE)
    assert 'Xmp.dwc.taxonID' in meta.xmp
    assert meta.xmp['Xmp.dwc.taxonID'] == '202860'


@pytest.mark.parametrize(
    'image_name, expected_sidecar_name',
    [
        ('78513963.jpg', '78513963.xmp'),
        ('IMG20200521_141401.jpg', 'IMG20200521_141401.jpg.xmp'),  # alternate format: image.ext.xmp
    ],
)
def test_sidecar_path(image_name, expected_sidecar_name):
    meta = BaseMetadata(DEMO_IMAGES_DIR / image_name)
    assert meta.has_sidecar
    assert meta.sidecar_path.name == expected_sidecar_name


def test_is_sidecar():
    xmp_meta = BaseMetadata(DEMO_IMAGES_DIR / 'example_45524803.xmp')
    assert xmp_meta.is_sidecar is True

    jpg_meta = BaseMetadata(DEMO_IMAGE)
    assert jpg_meta.is_sidecar is False


def test_has_sidecar__false_for_xmp_file():
    """An XMP file itself should not report having a sidecar"""
    meta = BaseMetadata(DEMO_IMAGES_DIR / 'example_45524803.xmp')
    assert meta.has_sidecar is False


def test_filtered_exif():
    """filtered_exif should exclude verbose manufacturer tags"""
    meta = BaseMetadata(DEMO_IMAGE)
    meta.exif['Exif.MakerNote.Something'] = 'hidden'
    meta.exif['Exif.Photo.MakerNote'] = 'also hidden'
    meta.exif['Exif.Image.PrintImageMatching'] = 'also hidden'

    filtered = meta.filtered_exif
    assert 'Exif.GPSInfo.GPSLatitudeRef' in filtered
    assert 'Exif.MakerNote.Something' not in filtered
    assert 'Exif.Photo.MakerNote' not in filtered
    assert 'Exif.Image.PrintImageMatching' not in filtered


def test_simple_exif():
    """simple_exif should join list values into comma-separated strings"""
    meta = BaseMetadata(DEMO_IMAGE)
    meta.exif['Exif.Test.ListTag'] = ['a', 'b', 'c']
    meta.exif['Exif.Test.StringTag'] = 'single'

    simple = meta.simple_exif
    assert simple['Exif.Test.ListTag'] == 'a,b,c'
    assert simple['Exif.Test.StringTag'] == 'single'


def test_update():
    meta = BaseMetadata(DEMO_IMAGE)
    meta.update(
        {
            'Exif.Photo.NewTag': 'exif_value',
            'Iptc.Application2.NewTag': 'iptc_value',
            'Xmp.dc.NewTag': 'xmp_value',
        }
    )
    assert meta.exif['Exif.Photo.NewTag'] == 'exif_value'
    assert meta.iptc['Iptc.Application2.NewTag'] == 'iptc_value'
    assert meta.xmp['Xmp.dc.NewTag'] == 'xmp_value'


def test_update__preserves_existing():
    """update() should not remove existing metadata"""
    meta = BaseMetadata(DEMO_IMAGE)
    original_lat_ref = meta.exif['Exif.GPSInfo.GPSLatitudeRef']
    meta.update({'Exif.Photo.NewTag': 'new_value'})
    assert meta.exif['Exif.GPSInfo.GPSLatitudeRef'] == original_lat_ref


def test_metadata_path__raw_returns_sidecar():
    meta = BaseMetadata(SAMPLE_DATA_DIR / 'raw_with_sidecar.ORF')
    assert meta.metadata_path == meta.sidecar_path


def test_metadata_path__jpg_returns_self():
    meta = BaseMetadata(DEMO_IMAGE)
    assert meta.metadata_path == meta.image_path


def test_write__lr_hierarchical_subject_uses_rdf_bag(tmp_path):
    """lr:hierarchicalSubject should be written as rdf:Bag, not rdf:Seq"""
    img_copy = tmp_path / DEMO_IMAGE.name
    shutil.copy(DEMO_IMAGE, img_copy)

    meta = BaseMetadata(img_copy)
    meta.xmp['Xmp.lr.hierarchicalSubject'] = ['Animalia', 'Animalia|Arthropoda']
    meta.write(write_exif=False, write_iptc=False, write_xmp=True, write_sidecar=False)

    img = pyexiv2.Image(str(img_copy))
    try:
        raw = img.read_raw_xmp()
    finally:
        img.close()

    assert '<rdf:Bag>' in raw
    # Ensure no rdf:Seq wraps lr:hierarchicalSubject specifically
    lr_start = raw.index('lr:hierarchicalSubject')
    lr_end = raw.index('/lr:hierarchicalSubject')
    lr_block = raw[lr_start:lr_end]
    assert '<rdf:Bag>' in lr_block
    assert '<rdf:Seq>' not in lr_block


@pytest.mark.parametrize(
    'write_kwargs',
    [
        {'write_sidecar': False},
        {'write_exif': False, 'write_iptc': False, 'write_xmp': False, 'write_sidecar': True},
    ],
    ids=['embedded', 'sidecar'],
)
def test_write__unreadable_file_raises(tmp_path, write_kwargs):
    """A file exiv2 can't open for writing raises instead of silently skipping the write"""
    img_copy = tmp_path / DEMO_IMAGE.name
    shutil.copy(DEMO_IMAGE, img_copy)
    meta = BaseMetadata(img_copy)
    img_copy.write_text('not a valid image')
    meta.sidecar_path.write_text('not valid XMP')

    with pytest.raises(RuntimeError):
        meta.write(**write_kwargs)


def test_write__raw_without_sidecar_creates_sidecar(tmp_path):
    """Writing metadata to a RAW file with no existing sidecar should create one
    (regression test for silent no-op when the sidecar didn't exist yet)"""
    raw_copy = tmp_path / 'raw_without_sidecar.ORF'
    shutil.copy(SAMPLE_DATA_DIR / 'raw_without_sidecar.ORF', raw_copy)

    meta = BaseMetadata(raw_copy)
    meta.update({'Xmp.dc.subject': ['Animalia']})
    meta.write()

    sidecar_path = raw_copy.with_suffix('.xmp')
    assert sidecar_path.is_file()

    img = pyexiv2.Image(str(sidecar_path))
    try:
        xmp = img.read_xmp()
    finally:
        img.close()
    assert 'Xmp.dc.subject' in xmp


def test_write__deletes_removed_xmp(tmp_path):
    """Deleted XMP tags are removed from both the image and its sidecar, unless they're set again"""
    img_copy = tmp_path / DEMO_IMAGE.name
    shutil.copy(DEMO_IMAGE, img_copy)
    shutil.copy(DEMO_IMAGE.with_suffix('.xmp'), img_copy.with_suffix('.xmp'))

    meta = BaseMetadata(img_copy)
    meta.delete_xmp(['Xmp.dwc.institutionCode', 'Xmp.dwc.taxonID'])
    meta.update({'Xmp.dwc.taxonID': '12345'})
    meta.write()

    assert 'Xmp.dwc.institutionCode' not in meta.xmp
    for path in [img_copy, img_copy.with_suffix('.xmp')]:
        img = pyexiv2.Image(str(path))
        try:
            xmp = img.read_xmp()
        finally:
            img.close()
        assert 'Xmp.dwc.institutionCode' not in xmp
        assert xmp['Xmp.dwc.taxonID'] == '12345'


def test_read_metadata__non_utf8(tmp_path):
    """If metadata isn't UTF-8 encoded, it's read again with escaped characters"""
    img_copy = tmp_path / DEMO_IMAGE.name
    shutil.copy(DEMO_IMAGE, img_copy)

    def read_exif(encoding):
        if encoding == 'utf-8':
            raise UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'invalid start byte')
        return {'Exif.Image.Make': 'Camera'}

    mock_image = MagicMock()
    mock_image.read_exif.side_effect = read_exif
    with patch('naturtag.metadata.base.Image', return_value=mock_image):
        meta = BaseMetadata(img_copy)

    assert meta.exif == {'Exif.Image.Make': 'Camera'}
    mock_image.read_xmp.assert_called_with(encoding='unicode_escape')

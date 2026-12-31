import pickle
import shutil
from collections.abc import MutableMapping
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch

import pyexiv2
import pytest
from PIL import Image

from naturtag.metadata import BaseMetadata, base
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
    meta.update(
        {
            'Xmp.lr.hierarchicalSubject': ['Animalia', 'Animalia|Arthropoda'],
            'Exif.Image.Make': 'camera',
            'Iptc.Application2.City': 'Ames',
        }
    )
    meta.write(write_sidecar=False)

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

    assert meta.read_error is None
    assert meta.exif == {'Exif.Image.Make': 'Camera'}
    mock_image.read_xmp.assert_called_with(encoding='unicode_escape')


def test_read_metadata__physical_sources() -> None:
    meta = BaseMetadata(DEMO_IMAGE)
    with closing(pyexiv2.Image(str(DEMO_IMAGE))) as img:
        assert meta.embedded_exif == img.read_exif()
        assert meta.embedded_iptc == img.read_iptc()
        assert meta.embedded_xmp == img.read_xmp()
    with closing(pyexiv2.Image(str(meta.sidecar_path))) as img:
        assert meta.sidecar_xmp == img.read_xmp()
    assert meta.xmp == {**meta.embedded_xmp, **meta.sidecar_xmp}
    for source in (meta.embedded_exif, meta.embedded_iptc, meta.embedded_xmp, meta.sidecar_xmp):
        assert not isinstance(source, MutableMapping)

    sidecar = BaseMetadata(meta.sidecar_path)
    assert sidecar.sidecar_xmp == meta.sidecar_xmp
    assert not (sidecar.embedded_exif or sidecar.embedded_iptc or sidecar.embedded_xmp)


def test_read_metadata__both_decodings_fail(tmp_path: Path) -> None:
    path = tmp_path / 'photo.jpg'
    shutil.copy(DEMO_IMAGE, path)
    img = MagicMock()
    error = UnicodeDecodeError('unicode_escape', b'\\', 0, 1, 'truncated escape')
    img.read_exif.side_effect = error
    with patch('naturtag.metadata.base.Image', return_value=img):
        meta = BaseMetadata(path)
    assert img.read_exif.call_count == 2
    assert isinstance(meta.read_error, base.MetadataReadError)
    assert meta.read_error.path == path
    assert meta.read_error.__cause__ is error


@pytest.mark.parametrize('broken_suffix', ['.jpg', '.xmp'])
def test_read_metadata__unreadable_source(tmp_path: Path, broken_suffix: str) -> None:
    path = tmp_path / 'photo.jpg'
    sidecar = path.with_suffix('.xmp')
    shutil.copy(DEMO_IMAGE, path)
    shutil.copy(DEMO_IMAGE.with_suffix('.xmp'), sidecar)
    broken = path.with_suffix(broken_suffix)
    broken.write_bytes(b'unreadable')
    before = path.read_bytes(), sidecar.read_bytes()

    meta = BaseMetadata(path)
    assert meta.xmp  # The other source is still readable
    assert isinstance(meta.read_error, base.MetadataReadError)
    assert meta.read_error.path == broken
    assert isinstance(meta.read_error.__cause__, RuntimeError)
    meta.update({'Xmp.xmp.Label': 'edited'})
    with pytest.raises(base.MetadataReadError, match=broken.name):
        meta.write()
    assert (path.read_bytes(), sidecar.read_bytes()) == before


def test_read_metadata__empty_image_without_sidecar(tmp_path: Path) -> None:
    path = tmp_path / 'photo.jpg'
    Image.new('RGB', (4, 4)).save(path)
    meta = BaseMetadata(path)
    assert meta.read_error is None
    assert not (meta.exif or meta.iptc or meta.xmp)
    meta.update({'Xmp.xmp.Label': 'edited'})
    meta.write()
    assert BaseMetadata(meta.sidecar_path).xmp['Xmp.xmp.Label'] == 'edited'


@pytest.mark.parametrize('existing', [False, True])
def test_write__only_edited_tags(tmp_path: Path, existing: bool) -> None:
    path = tmp_path / 'photo.jpg'
    Image.new('RGB', (4, 4)).save(path)
    sidecar = path.with_suffix('.xmp')
    title = {'lang="x-default"': 'Title', 'lang="de-DE"': 'Titel'}
    with closing(pyexiv2.Image(str(path))) as img:
        img.modify_xmp({'Xmp.dc.title': title, 'Xmp.xmp.Label': 'embedded'})
    if existing:
        sidecar.write_text(base.NEW_XMP_CONTENTS.strip())
        with closing(pyexiv2.Image(str(sidecar))) as img:
            img.modify_xmp({'Xmp.dc.title': title, 'Xmp.xmp.Label': 'sidecar'})

    meta = BaseMetadata(path)
    meta.update({'Xmp.xmp.Rating': '5'})
    meta.write()
    assert 'Xmp.xmp.Rating' not in meta.embedded_xmp
    assert 'Xmp.xmp.Rating' not in meta.sidecar_xmp
    assert meta.xmp['Xmp.dc.title'] == title
    with closing(pyexiv2.Image(str(path))) as img:
        embedded = img.read_xmp()
    with closing(pyexiv2.Image(str(sidecar))) as img:
        separate = img.read_xmp()
    assert embedded['Xmp.xmp.Rating'] == separate['Xmp.xmp.Rating'] == '5'
    assert embedded['Xmp.dc.title'] == title
    assert embedded['Xmp.xmp.Label'] == 'embedded'
    if existing:
        assert separate['Xmp.dc.title'] == title
        assert separate['Xmp.xmp.Label'] == 'sidecar'
    else:
        assert 'Xmp.xmp.Label' not in separate
        assert 'Xmp.dc.title' not in separate


@pytest.mark.parametrize('suffix', ['.jpg', '.ORF', '.gif', '.xmp'])
@pytest.mark.parametrize('delete', [True, False])
def test_write__sidecar_mapped_fields(tmp_path: Path, suffix: str, delete: bool) -> None:
    path = tmp_path / f'photo{suffix}'
    if suffix == '.ORF':
        shutil.copy(SAMPLE_DATA_DIR / 'raw_without_sidecar.ORF', path)
    elif suffix != '.xmp':
        Image.new('RGB', (4, 4)).save(path)

    sidecar = path.with_suffix('.xmp')
    sidecar.write_text(base.NEW_XMP_CONTENTS.strip())
    unchanged = {
        'Xmp.exif.DateTimeOriginal': '2021-03-10T12:09:58',
        'Xmp.tiff.Model': 'E-M1MarkII',
        'Xmp.exif.GPSAltitude': '250/1',
        'Xmp.photoshop.City': 'Ames',
        'Xmp.dc.title': {'lang="x-default"': 'Title', 'lang="de-DE"': 'Titel'},
        'Xmp.dc.creator': ['Someone'],
    }
    with closing(pyexiv2.Image(str(sidecar))) as img:
        img.modify_xmp(
            {
                **unchanged,
                'Xmp.exif.GPSLatitude': '12,0.0N',
                'Xmp.exif.GPSLongitude': '13,0.0E',
                'Xmp.dc.subject': ['taxon 42'],
            }
        )
    replacements = {
        'Xmp.exif.GPSLatitude': '41,30.0N',
        'Xmp.exif.GPSLongitude': '90,30.0W',
        'Xmp.dc.subject': ['taxon 54'],
    }
    meta = BaseMetadata(path)
    meta.update(dict.fromkeys(replacements) if delete else replacements)
    meta.write()
    with closing(pyexiv2.Image(str(sidecar))) as img:
        xmp = img.read_xmp()
    for key, value in unchanged.items():
        assert xmp[key] == value
    for key, value in replacements.items():
        if delete:
            assert key not in xmp
        else:
            assert xmp[key] == value


def test_write__oversized_xmp(tmp_path: Path) -> None:
    path = tmp_path / 'photo.jpg'
    shutil.copy(DEMO_IMAGE, path)
    meta = BaseMetadata(path)
    meta.update(
        {
            'Xmp.xmp.Label': 'x' * 70_000,
            'Exif.Image.Make': 'changed',
            'Iptc.Application2.City': 'changed',
        }
    )
    with pytest.raises(base.MetadataWriteError, match=path.name) as exc:
        meta.write()
    assert isinstance(exc.value.__cause__, RuntimeError)
    assert not exc.value.saved
    assert path.read_bytes() == DEMO_IMAGE.read_bytes()
    assert not meta.has_sidecar


@pytest.mark.parametrize('failure', ['open', 'exif', 'sidecar'])
def test_write__failure_reports_saved_formats(tmp_path: Path, failure: str) -> None:
    path = tmp_path / 'photo.jpg'
    Image.new('RGB', (4, 4)).save(path)
    meta = BaseMetadata(path)
    meta.update({'Xmp.xmp.Label': 'saved', 'Exif.Image.Make': 'camera'})
    if failure == 'open':
        path.unlink()
    elif failure == 'sidecar':
        meta.sidecar_path.mkdir()

    if failure == 'exif':
        with patch.object(pyexiv2.Image, 'modify_exif', side_effect=RuntimeError('write failed')):
            with pytest.raises(base.MetadataWriteError) as exc:
                meta.write()
    else:
        with pytest.raises(base.MetadataWriteError) as exc:
            meta.write()

    error = exc.value
    assert error.path == (meta.sidecar_path if failure == 'sidecar' else path)
    assert str(error.path) in str(error)
    assert isinstance(error.__cause__, (OSError, RuntimeError))
    if failure == 'open':
        assert not error.saved
    else:
        assert (path, 'XMP') in error.saved
        assert 'XMP' in str(error) and str(path) in str(error)
        assert BaseMetadata(path).xmp['Xmp.xmp.Label'] == 'saved'
        assert ((path, 'EXIF') in error.saved) is (failure == 'sidecar')


def test_write__lang_alt_values(tmp_path: Path) -> None:
    """Tags with values in multiple languages are written with all languages"""
    path = tmp_path / 'photo.jpg'
    Image.new('RGB', (4, 4)).save(path)
    title = {'lang="x-default"': 'Title', 'lang="de-DE"': 'Titel'}
    meta = BaseMetadata(path)
    meta.update({'Xmp.dc.title': title})
    meta.write()
    assert BaseMetadata(path).embedded_xmp['Xmp.dc.title'] == title
    assert BaseMetadata(path).sidecar_xmp['Xmp.dc.title'] == title


@pytest.mark.parametrize('existing', [False, True])
def test_write__sidecar_disabled(tmp_path: Path, existing: bool) -> None:
    """With sidecar writes disabled, a new sidecar isn't created, but an existing one is updated"""
    path = tmp_path / 'photo.jpg'
    Image.new('RGB', (4, 4)).save(path)
    sidecar = path.with_suffix('.xmp')
    if existing:
        sidecar.write_text(base.NEW_XMP_CONTENTS.strip())
        with closing(pyexiv2.Image(str(sidecar))) as img:
            img.modify_xmp({'Xmp.xmp.Label': 'old'})

    meta = BaseMetadata(path)
    meta.update({'Xmp.xmp.Label': 'new'})
    meta.write(write_sidecar=False)

    updated = BaseMetadata(path)
    assert updated.embedded_xmp['Xmp.xmp.Label'] == 'new'
    assert updated.xmp['Xmp.xmp.Label'] == 'new'
    assert sidecar.is_file() is existing


def test_check_read_error__new_exception(tmp_path: Path) -> None:
    """Each check raises a new exception, so the stored error's traceback doesn't grow"""
    path = tmp_path / 'photo.jpg'
    path.write_bytes(b'unreadable')
    meta = BaseMetadata(path)
    errors = []
    for _ in range(2):
        with pytest.raises(base.MetadataReadError) as exc:
            meta.check_read_error()
        errors.append(exc.value)

    assert errors[0] is not errors[1]
    assert all(error.path == path for error in errors)
    assert meta.read_error is not None
    assert meta.read_error.__traceback__ is None


def test_read_metadata__both_sources_unreadable(tmp_path: Path) -> None:
    """If the image and sidecar are both unreadable, the image's error is kept"""
    path = tmp_path / 'photo.jpg'
    path.write_bytes(b'unreadable')
    path.with_suffix('.xmp').write_bytes(b'unreadable')
    read_error = BaseMetadata(path).read_error
    assert read_error is not None
    assert read_error.path == path


@pytest.mark.parametrize(
    'error',
    [
        base.MetadataReadError(Path('photo.jpg'), RuntimeError('read failed')),
        base.MetadataWriteError(
            Path('photo.xmp'), RuntimeError('write failed'), [(Path('photo.jpg'), 'XMP')]
        ),
    ],
    ids=['read', 'write'],
)
def test_metadata_error__pickle(error: base.MetadataReadError | base.MetadataWriteError) -> None:
    assert isinstance(error, base.MetadataError)
    copied = pickle.loads(pickle.dumps(error))
    assert type(copied) is type(error)
    assert copied.path == error.path
    assert str(copied) == str(error)

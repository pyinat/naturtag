import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Optional
from unittest.mock import MagicMock, patch

import pyexiv2
import pytest
from attrs import evolve
from PIL import Image
from pyinaturalist import Coordinates, Observation, Taxon

from naturtag.metadata import DerivedMetadata, KeywordMetadata
from naturtag.metadata.derived import (
    _get_common_keywords,
    _get_hierarchical_keywords,
    _get_id_keywords,
    _get_taxon_hierarchical_keywords,
    _get_taxonomy_keywords,
)
from naturtag.metadata.gps import (
    convert_dwc_coords,
    convert_exif_coords,
    convert_xmp_coords,
    to_exif_coords,
    to_xmp_coords,
)
from naturtag.metadata.tagger import (
    SourceLookup,
    observation_to_metadata,
    refresh_metadata_tags,
    refresh_tags,
    tag_images,
)
from naturtag.storage import Settings
from test.conftest import DEMO_IMAGES_DIR, SAMPLE_DATA_DIR

KINGDOM = Taxon(id=1, name='Animalia', rank='kingdom', preferred_common_name='Animals')
FAMILY = Taxon(id=3, name='Rhagionidae', rank='family', preferred_common_name='Snipe Flies')
SPECIES = Taxon(
    id=202860,
    name='Chrysopilus ornatus',
    rank='species',
    preferred_common_name='Ornate Snipe Fly',
    ancestors=[KINGDOM, FAMILY],
)
CANIDAE = Taxon(
    id=4, name='Canidae', rank='family', preferred_common_name='Dogs, Wolves, and Foxes'
)
CANIS = Taxon(id=5, name='Canis', rank='genus', preferred_common_name='Wolves, Dogs')
CANIS_FAMILIARIS = Taxon(
    id=6, name='Canis familiaris', rank='species', preferred_common_name='Domestic Dog'
)
SUBSPECIES = Taxon(
    id=924041,
    name='Canis familiaris dingo',
    rank='subspecies',
    preferred_common_name='Dingo',
    ancestors=[KINGDOM, CANIDAE, CANIS, CANIS_FAMILIARIS],
)
OBSERVATION = Observation(
    id=49459966,
    taxon=SPECIES,
    location=(41.199, -93.657),
    positional_accuracy=10,
    observed_on=datetime(2020, 6, 6),
)


@pytest.mark.parametrize(
    'keywords, expected',
    [
        ([], []),
        (['A', 'B', 'C'], ['A', 'A|B', 'A|B|C']),
        (['Animals'], ['Animals']),
        (['Animals', 'Insects'], ['Animals', 'Animals|Insects']),
    ],
)
def test_get_hierarchical_keywords(keywords, expected):
    assert _get_hierarchical_keywords(keywords) == expected


@pytest.mark.parametrize(
    'obs_id, taxon_id, expected',
    [
        (
            100,
            200,
            [
                'inat:taxon_id=200',
                'dwc:taxonID=200',
                'inat:observation_id=100',
                'dwc:catalogNumber=100',
            ],
        ),
        (None, 200, ['inat:taxon_id=200', 'dwc:taxonID=200']),
        (100, None, ['inat:observation_id=100', 'dwc:catalogNumber=100']),
        (None, None, []),
    ],
)
def test_get_id_keywords(obs_id, taxon_id, expected):
    assert _get_id_keywords(obs_id, taxon_id) == expected


def test_get_taxonomy_keywords():
    keywords = _get_taxonomy_keywords(SPECIES)
    assert 'taxonomy:kingdom=Animalia' in keywords
    assert 'taxonomy:family=Rhagionidae' in keywords
    assert '"taxonomy:species=Chrysopilus ornatus"' in keywords


def test_get_taxonomy_keywords__no_ancestors():
    taxon = Taxon(id=1, name='Animalia', rank='kingdom', ancestors=[])
    assert _get_taxonomy_keywords(taxon) == ['taxonomy:kingdom=Animalia']


def test_get_common_keywords():
    keywords = _get_common_keywords(SPECIES)
    assert 'Animals' in keywords
    assert '"Snipe Flies"' in keywords
    assert '"Ornate Snipe Fly"' in keywords


def test_get_common_keywords__filters_ignored_terms():
    """Common names containing 'allies', 'relatives', etc. should be excluded"""
    taxon = Taxon(
        id=5,
        name='SomeGroup',
        rank='family',
        preferred_common_name='Flies and allies',
        ancestors=[],
    )
    assert _get_common_keywords(taxon) == []


def test_get_common_keywords__skips_non_common_ranks():
    """Taxa with ranks not in COMMON_RANKS should be excluded"""
    suborder = Taxon(
        id=2, name='Brachycera', rank='suborder', preferred_common_name='Short-horned Flies'
    )
    species = Taxon(
        id=3,
        name='Test species',
        rank='species',
        preferred_common_name='Test Fly',
        ancestors=[suborder],
    )
    keywords = _get_common_keywords(species)
    # suborder is not in COMMON_RANKS, so its common name should be excluded
    assert 'Short-horned Flies' not in keywords
    assert '"Test Fly"' in keywords


def test_observation_to_metadata():
    meta = observation_to_metadata(OBSERVATION)
    assert meta.taxon_id == 202860
    assert meta.observation_id == 49459966
    assert meta.has_coordinates
    lat, lon = meta.coordinates
    assert abs(lat - 41.199) < 0.01
    assert abs(lon - (-93.657)) < 0.01
    assert 'Xmp.dwc.catalogNumber' in meta.xmp


def test_observation_to_metadata__common_names():
    meta = observation_to_metadata(OBSERVATION, common_names=True)
    keywords = meta.keyword_meta.keywords
    assert any('Ornate Snipe Fly' in k for k in keywords)


def test_observation_to_metadata__hierarchical():
    meta = observation_to_metadata(OBSERVATION, hierarchical=True)
    keywords = meta.keyword_meta.keywords
    assert any('|' in k for k in keywords)


def test_observation_to_metadata__hierarchical_and_common_names():
    meta = observation_to_metadata(OBSERVATION, hierarchical=True, common_names=True)
    hier_tags = meta.keyword_meta.hier_keywords
    assert 'Animalia' in hier_tags
    assert 'Animals' in hier_tags


def test_observation_to_metadata__taxon_only():
    obs = Observation(taxon=SPECIES)
    meta = observation_to_metadata(obs)
    assert meta.taxon_id == 202860
    assert meta.observation_id is None


def test_get_taxon_hierarchical_keywords__subspecies():
    keywords = _get_taxon_hierarchical_keywords(SUBSPECIES)
    assert any('Canis familiaris dingo' in k for k in keywords)
    assert keywords[-1] == 'Animalia|Canidae|Canis|Canis familiaris|Canis familiaris dingo'


def test_tag_images__returns_list():
    sentinel = object()
    with patch('naturtag.metadata.tagger._tag_images_iter', return_value=iter([sentinel])):
        result = tag_images([], taxon_id=1)

    assert isinstance(result, list)
    assert result == [sentinel]


def test_source_lookup__concurrent_calls_share_one_lookup():
    """Threads that look up the same IDs at the same time wait for one lookup and share its result"""
    calls: list[tuple] = []
    started, release = threading.Event(), threading.Event()

    def from_id(observation_id, taxon_id):
        calls.append((observation_id, taxon_id))
        started.set()
        release.wait(timeout=5)
        return Observation(id=observation_id)

    lookup = SourceLookup(MagicMock(from_id=from_id))
    with ThreadPoolExecutor(4) as executor:
        futures = [executor.submit(lookup.from_id, 1, None) for _ in range(4)]
        assert started.wait(timeout=2)
        release.set()
        results = [future.result(timeout=5) for future in futures]

    assert calls == [(1, None)]
    assert all(result is results[0] for result in results)


def test_source_lookup__separate_keys():
    client = MagicMock()
    client.from_id.side_effect = lambda observation_id, taxon_id: (observation_id, taxon_id)
    lookup = SourceLookup(client)

    assert lookup.from_id(1, None) == (1, None)
    assert lookup.from_id(None, 2) == (None, 2)
    assert lookup.from_id(1, None) == (1, None)
    assert client.from_id.call_count == 2


def test_source_lookup__cached_error():
    """A failed lookup is raised once, and later lookups for the same IDs fail without retrying"""
    client = MagicMock()
    client.from_id.side_effect = OSError('connection failed')
    lookup = SourceLookup(client)

    with pytest.raises(OSError):
        lookup.from_id(1, None)
    with pytest.raises(LookupError) as exc_info:
        lookup.from_id(1, None)

    assert isinstance(exc_info.value.__cause__, OSError)
    client.from_id.assert_called_once()


def test_refresh_metadata_tags__not_found():
    """If the image's observation or taxon isn't found, nothing is written"""
    metadata = MagicMock(has_observation=True, observation_id=1, taxon_id=None)
    client = MagicMock()
    client.from_id.return_value = None

    assert refresh_metadata_tags(metadata, client, settings=MagicMock()) is None
    metadata.write.assert_not_called()


# -- Tagging and refreshing real image files --

# Demo image previously tagged with a different observation, with a sidecar
DEMO_IMAGE = DEMO_IMAGES_DIR / '48849031626_af2065ab64_k.jpg'
DEMO_RAW = SAMPLE_DATA_DIR / 'raw_without_sidecar.ORF'


@pytest.fixture
def image_path(tmp_path) -> Path:
    """A copy of a demo image, without its sidecar"""
    path = tmp_path / DEMO_IMAGE.name
    shutil.copy(DEMO_IMAGE, path)
    return path


@pytest.fixture
def blank_image(tmp_path: Path) -> Path:
    path = tmp_path / 'photo.jpg'
    Image.new('RGB', (4, 4)).save(path)
    return path


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(path=tmp_path / 'settings.yml')


def _client(observation: Observation) -> MagicMock:
    return MagicMock(from_id=MagicMock(return_value=observation))


def _read_file(path: Path) -> tuple[dict, dict, dict]:
    """Read EXIF, IPTC and XMP from a single file, without merging in a sidecar"""
    img = pyexiv2.Image(str(path))
    try:
        return img.read_exif(), img.read_iptc(), img.read_xmp()
    finally:
        img.close()


def _observation_id(xmp: dict) -> Optional[str]:
    return KeywordMetadata(xmp).kv_keywords.get('inat:observation_id')


def _dwc_keys(xmp: dict) -> set[str]:
    """Get DwC tags with values (tags set to None aren't written)"""
    return {
        k for k, v in xmp.items() if k.startswith(('Xmp.dwc.', 'Xmp.dcterms.')) and v is not None
    }


def test_tag_images__round_trip(image_path, settings):
    """Tags written from an observation can be read back from the image"""
    original_coords = DerivedMetadata(image_path).coordinates
    results = tag_images([image_path], client=_client(OBSERVATION), settings=settings)

    meta = DerivedMetadata(image_path)
    assert [r.image_path for r in results] == [image_path]
    assert meta.observation_id == OBSERVATION.id
    assert meta.taxon_id == SPECIES.id
    assert meta.coordinates == original_coords
    assert meta.to_observation().location == pytest.approx(OBSERVATION.location, abs=1e-4)
    kv_keywords = meta.keyword_meta.kv_keywords
    assert kv_keywords['taxonomy:family'] == 'Rhagionidae'
    assert kv_keywords['taxonomy:species'] == 'Chrysopilus ornatus'
    assert 'Animalia|Rhagionidae|Chrysopilus ornatus' in meta.keyword_meta.hier_keywords
    assert 'Ornate Snipe Fly' in meta.keyword_meta.normal_keywords


@pytest.mark.parametrize(
    'overrides, expected_location, expected_accuracy',
    [
        pytest.param({'private_location': (12, 13)}, (12, 13), 7, id='private'),
        pytest.param(
            {'private_location': (12, 13), 'location': None}, (12, 13), 7, id='private-only'
        ),
        pytest.param(
            {'private_location': (12, 13), 'positional_accuracy': None},
            (12, 13),
            None,
            id='private-unknown',
        ),
        pytest.param({'obscured': True}, (1, 2), 21000, id='obscured'),
        pytest.param(
            {'obscured': True, 'public_positional_accuracy': None},
            (1, 2),
            None,
            id='obscured-unknown',
        ),
        pytest.param(
            {'geoprivacy': 'obscured', 'public_positional_accuracy': None},
            (1, 2),
            None,
            id='obscured-geoprivacy',
        ),
        pytest.param(
            {'taxon_geoprivacy': 'obscured', 'public_positional_accuracy': None},
            (1, 2),
            None,
            id='taxon-obscured',
        ),
        pytest.param({'public_positional_accuracy': None}, (1, 2), 7, id='open'),
        pytest.param({}, (1, 2), 21000, id='open-public-accuracy'),
        pytest.param({'location': None}, None, None, id='no-location'),
    ],
)
def test_tag_images__location(
    blank_image: Path,
    settings: Settings,
    overrides: dict,
    expected_location: Coordinates | None,
    expected_accuracy: int | None,
) -> None:
    path = blank_image
    fields = {
        'location': (1, 2),
        'positional_accuracy': 7,
        'public_positional_accuracy': 21000,
        'place_guess': 'Public',
        'private_place_guess': 'Private',
        **overrides,
    }
    observation = evolve(OBSERVATION, **fields)
    tag_images([path], client=_client(observation), settings=settings)
    for field, value in fields.items():
        assert getattr(observation, field) == value

    exif, _, embedded = _read_file(path)
    _, _, sidecar = _read_file(path.with_suffix('.xmp'))
    error = f'{expected_accuracy}/1' if expected_accuracy is not None else None
    uncertainty = str(expected_accuracy) if expected_accuracy is not None else None
    assert convert_exif_coords(exif) == expected_location
    assert exif.get('Exif.GPSInfo.GPSHPositioningError') == error
    for xmp in (embedded, sidecar):
        assert convert_xmp_coords(xmp) == expected_location
        assert convert_dwc_coords(xmp) == expected_location
        assert xmp.get('Xmp.exif.GPSHPositioningError') == error
        assert xmp.get('Xmp.dwc.coordinateUncertaintyInMeters') == uncertainty
        assert xmp['Xmp.dwc.verbatimLocality'] == 'Private'


def _read_gps(path: Path) -> list[dict]:
    """Read each GPS copy independently, including altitude, refs and accuracy."""
    exif, _, embedded = _read_file(path)
    sidecar_path = path.with_suffix('.xmp')
    sidecar = _read_file(sidecar_path)[2] if sidecar_path.exists() else {}
    return [
        {k: v for k, v in tags.items() if k.startswith(('Exif.GPSInfo.', 'Xmp.exif.GPS'))}
        for tags in (exif, embedded, sidecar)
    ]


def _check_dwc_location(path: Path, location: Coordinates | None, accuracy: int | None) -> None:
    for source in (path, path.with_suffix('.xmp')):
        xmp = _read_file(source)[2]
        if location:
            assert convert_dwc_coords(xmp) == location
        else:
            assert 'Xmp.dwc.decimalLatitude' not in xmp
            assert 'Xmp.dwc.decimalLongitude' not in xmp
        assert xmp.get('Xmp.dwc.coordinateUncertaintyInMeters') == (
            str(accuracy) if accuracy is not None else None
        )


@pytest.mark.parametrize('obscured', [True, False])
def test_refresh_tags__preserve_filled_gps(
    blank_image: Path, settings: Settings, obscured: bool
) -> None:
    original = evolve(
        OBSERVATION,
        location=(1, 2),
        obscured=obscured,
        public_positional_accuracy=21000 if obscured else 10,
    )
    assert tag_images([blank_image], client=_client(original), settings=settings)
    before = _read_gps(blank_image)
    assert convert_exif_coords(before[0]) == (1, 2)
    assert all(convert_xmp_coords(xmp) == (1, 2) for xmp in before[1:])
    _check_dwc_location(blank_image, (1, 2), original.public_positional_accuracy)

    updated = (
        evolve(original, private_location=(3, 4)) if obscured else evolve(original, location=(3, 4))
    )
    assert refresh_tags([blank_image], client=_client(updated), settings=settings)
    assert _read_gps(blank_image) == before
    _check_dwc_location(blank_image, (3, 4), 10)


def test_refresh_tags__preserve_scientific_notation_gps(tmp_path: Path, settings: Settings) -> None:
    path = tmp_path / 'photo.xmp'
    photo = DerivedMetadata(path).from_observation(OBSERVATION)
    photo.update(
        {'Xmp.exif.GPSLatitude': '41,5.999999984851456e-05N', 'Xmp.exif.GPSLongitude': '93,30W'}
    )
    photo.write()

    assert refresh_tags([path], client=_client(OBSERVATION), settings=settings)
    assert DerivedMetadata(path).coordinates == pytest.approx((41.000001, -93.5), abs=1e-12)


def test_tag_images__preserve_camera_gps(blank_image: Path, settings: Settings) -> None:
    """Matching DwC on the initial tag must never make the camera fix replaceable."""
    photo = DerivedMetadata(blank_image)
    photo.update({**to_exif_coords((41, -93), 5), 'Exif.GPSInfo.GPSAltitude': '250/1'})
    photo.write(write_sidecar=False)
    before = _read_gps(blank_image)
    original = evolve(OBSERVATION, location=(41, -93))
    obscured = evolve(original, location=(1, 2), obscured=True, public_positional_accuracy=21000)
    hidden = evolve(original, location=None)
    for refresh, observation, accuracy in [
        (False, original, 10),
        (True, obscured, 21000),
        (True, hidden, None),
        (False, Observation(taxon=SPECIES), None),
    ]:
        operation = refresh_tags if refresh else tag_images
        assert operation([blank_image], client=_client(observation), settings=settings)
        assert _read_gps(blank_image) == before
        _check_dwc_location(blank_image, observation.location, accuracy)


@pytest.mark.parametrize(
    'embedded, sidecar',
    [
        (to_xmp_coords((0, 2), 7), {'Xmp.exif.GPSLatitude': 'invalid'}),
        ({'Xmp.exif.GPSLatitude': 'invalid'}, to_xmp_coords((3, 0), 8)),
        (to_xmp_coords((1, 2), 7), to_xmp_coords((3, 4), 8)),
        (to_exif_coords((1, 2), 7), to_xmp_coords((3, 4), 8)),
    ],
    ids=['embedded-only', 'sidecar-only', 'conflicting-xmp', 'conflicting-exif'],
)
@pytest.mark.parametrize('taxon_only', [False, True])
def test_tag_images__preserve_gps_across_sources(
    blank_image: Path, settings: Settings, embedded: dict, sidecar: dict, taxon_only: bool
) -> None:
    photo = DerivedMetadata(blank_image)
    photo.update({**embedded, 'Xmp.dwc.decimalLatitude': 'invalid'})
    photo.write(write_sidecar=False)
    separate = DerivedMetadata(photo.sidecar_path)
    separate.update(
        {
            **sidecar,
            'Xmp.dwc.decimalLatitude': '11',
            'Xmp.dwc.decimalLongitude': '12',
            'Xmp.dwc.coordinateUncertaintyInMeters': '50',
        }
    )
    separate.write()
    before = _read_gps(blank_image)

    obs = (
        Observation(taxon=SPECIES) if taxon_only else evolve(OBSERVATION, positional_accuracy=None)
    )
    assert tag_images([blank_image], client=_client(obs), settings=settings)
    assert _read_gps(blank_image) == before
    _check_dwc_location(blank_image, obs.location, None)


@pytest.mark.parametrize(
    'invalid',
    [
        {'Exif.GPSInfo.GPSLatitude': '41/1 0/1 0/1'},
        {**to_exif_coords((41, -93)), 'Exif.GPSInfo.GPSLongitude': '0/0 0/1 0/1'},
        {'Xmp.exif.GPSLatitude': 'invalid', 'Xmp.exif.GPSLongitude': '93,0W'},
        {**to_exif_coords((0, 0)), **to_xmp_coords((0, 0))},
        {'Xmp.exif.GPSLatitude': '41,0N'},
    ],
    ids=['incomplete-exif', 'zero-denominator', 'malformed-xmp', 'placeholder', 'split-xmp'],
)
@pytest.mark.parametrize('location', [None, (1, 2)])
def test_tag_images__repair_gps(
    blank_image: Path, settings: Settings, invalid: dict, location: Coordinates | None
) -> None:
    photo = DerivedMetadata(blank_image)
    photo.update(
        {
            **invalid,
            'Exif.GPSInfo.GPSHPositioningError': '55/1',
            'Exif.GPSInfo.GPSAltitude': '250/1',
            'Xmp.exif.GPSHPositioningError': '55/1',
            'Xmp.dwc.decimalLatitude': '11',
            'Xmp.dwc.decimalLongitude': '12',
        }
    )
    photo.write(write_sidecar=False)
    separate = DerivedMetadata(photo.sidecar_path)
    separate.update({'Xmp.exif.GPSLongitude': '93,0W', 'Xmp.exif.GPSHPositioningError': '55/1'})
    separate.write()
    before = _read_gps(blank_image)
    obs = evolve(OBSERVATION, location=location, positional_accuracy=None)
    assert tag_images([blank_image], client=_client(obs), settings=settings)
    _check_dwc_location(blank_image, location, None)
    if not location:
        assert _read_gps(blank_image) == before
        return

    exif, embedded, sidecar = _read_gps(blank_image)
    assert convert_exif_coords(exif) == location
    assert exif['Exif.GPSInfo.GPSAltitude'] == '250/1'
    assert 'Exif.GPSInfo.GPSHPositioningError' not in exif
    for xmp in (embedded, sidecar):
        assert convert_xmp_coords(xmp) == location
        assert 'Xmp.exif.GPSHPositioningError' not in xmp


@pytest.mark.parametrize(
    'overrides, sidecar_written, xmp_written, exif_written',
    [
        ({}, True, True, True),
        ({'sidecar': False}, False, True, True),
        ({'exif': False}, True, True, False),
        ({'exif': False, 'iptc': False, 'xmp': False}, True, False, False),
    ],
    ids=['all', 'no-sidecar', 'no-exif', 'sidecar-only'],
)
def test_tag_images__write_settings(
    image_path, settings, overrides, sidecar_written, xmp_written, exif_written
):
    """Only the metadata formats enabled in settings are written"""
    for key, value in overrides.items():
        setattr(settings, key, value)
    original_exif, original_iptc, _ = _read_file(image_path)

    tag_images([image_path], client=_client(OBSERVATION), settings=settings)

    sidecar_path = image_path.with_suffix('.xmp')
    assert sidecar_path.is_file() is sidecar_written
    if sidecar_written:
        assert _observation_id(_read_file(sidecar_path)[2]) == str(OBSERVATION.id)
    exif, iptc, xmp = _read_file(image_path)
    assert (_observation_id(xmp) == str(OBSERVATION.id)) is xmp_written
    assert (exif != original_exif) is exif_written
    assert (iptc != original_iptc) is settings.iptc
    if not any([xmp_written, exif_written]):
        assert image_path.read_bytes() == DEMO_IMAGE.read_bytes()


def test_tag_images__raw(tmp_path, settings):
    """For RAW images, tags are written to a sidecar only"""
    raw_path = tmp_path / DEMO_RAW.name
    shutil.copy(DEMO_RAW, raw_path)

    tag_images([raw_path], client=_client(OBSERVATION), settings=settings)

    assert raw_path.read_bytes() == DEMO_RAW.read_bytes()
    assert _observation_id(_read_file(raw_path.with_suffix('.xmp'))[2]) == str(OBSERVATION.id)
    assert DerivedMetadata(raw_path).observation_id == OBSERVATION.id


def test_tag_images__retag_removes_stale_dwc(image_path, settings):
    """Re-tagging an image with a taxon only removes DwC tags from the previous observation, from
    both the image and its sidecar
    """
    sidecar = image_path.with_suffix('.xmp')
    shutil.copy(DEMO_IMAGE.with_suffix('.xmp'), sidecar)
    foreign = {'Xmp.dcterms.rights': 'Copyright photographer', 'Xmp.dwc.fieldNotes': 'Meadow'}
    meta = DerivedMetadata(image_path)
    meta.update(foreign)
    meta.write()
    tag_images([image_path], client=_client(OBSERVATION), settings=settings)

    taxon_only = Observation(taxon=SUBSPECIES)
    tag_images([image_path], client=_client(taxon_only), settings=settings)

    expected = DerivedMetadata().from_observation(taxon_only, common_names=True, hierarchical=True)
    expected_keys = _dwc_keys(expected.xmp)
    meta = DerivedMetadata(image_path)
    assert meta.observation_id is None
    assert meta.taxon_id == SUBSPECIES.id
    for path in (image_path, sidecar):
        xmp = _read_file(path)[2]
        for key, value in foreign.items():
            assert xmp[key] == value
        # The demo files also contain legacy terms outside the converter's current output.
        legacy = {'Xmp.dwc.captive', 'Xmp.dwc.inaturalistLogin', 'Xmp.dwc.occurrenceDetails'}
        assert _dwc_keys(xmp) - legacy - foreign.keys() == expected_keys
    assert meta.xmp['Xmp.dwc.scientificName'] == 'Canis familiaris dingo'


def test_refresh_tags(image_path, settings):
    """Previously tagged images are updated with the latest observation data"""
    tag_images([image_path], client=_client(OBSERVATION), settings=settings)
    updated = Observation(id=OBSERVATION.id, taxon=SUBSPECIES)
    client = _client(updated)

    results = refresh_tags([image_path], client=client, settings=settings)

    client.from_id.assert_called_once_with(OBSERVATION.id, SPECIES.id)
    assert [r.image_path for r in results] == [image_path]
    meta = DerivedMetadata(image_path)
    assert meta.observation_id == OBSERVATION.id
    assert meta.taxon_id == SUBSPECIES.id


def test_refresh_tags__untagged(tmp_path, settings):
    """Images without any observation or taxon IDs are skipped"""
    raw_path = tmp_path / DEMO_RAW.name
    shutil.copy(DEMO_RAW, raw_path)
    client = _client(OBSERVATION)

    assert refresh_tags([raw_path], client=client, settings=settings) == []
    client.from_id.assert_not_called()
    assert not raw_path.with_suffix('.xmp').exists()


@pytest.mark.parametrize('refresh', [False, True])
def test_unreadable_sidecar(image_path: Path, settings: Settings, refresh: bool) -> None:
    sidecar = image_path.with_suffix('.xmp')
    sidecar.write_bytes(b'unreadable')
    client = _client(OBSERVATION)
    operation = refresh_tags if refresh else tag_images
    assert operation([image_path], client=client, settings=settings) == []
    if refresh:
        client.from_id.assert_not_called()
    assert image_path.read_bytes() == DEMO_IMAGE.read_bytes()
    assert sidecar.read_bytes() == b'unreadable'


@pytest.mark.parametrize('suffix', ['.ORF', '.gif', '.XMP'])
@pytest.mark.parametrize('embedded, xmp', [(True, True), (True, False), (False, False)])
def test_sidecar_only_destinations(
    tmp_path: Path, settings: Settings, suffix: str, embedded: bool, xmp: bool
) -> None:
    path = tmp_path / f'photo{suffix}'
    sidecar = path.with_suffix('.xmp')
    if suffix == '.ORF':
        shutil.copy(DEMO_RAW, path)
    elif suffix == '.gif':
        Image.new('RGB', (4, 4)).save(path)
    else:
        sidecar = path
        shutil.copy(DEMO_IMAGE.with_suffix('.xmp'), path)
    before = path.read_bytes()
    settings.sidecar = False
    settings.exif = settings.iptc = embedded
    settings.xmp = xmp
    for refresh, taxon in [(False, SPECIES), (True, SUBSPECIES)]:
        operation = refresh_tags if refresh else tag_images
        client = _client(Observation(id=OBSERVATION.id, taxon=taxon))
        results = operation([path], client=client, settings=settings)
        assert [meta.image_path for meta in results] == [path]
        if path != sidecar:
            assert path.read_bytes() == before
        written = _read_file(sidecar)[2]
        assert _observation_id(written) == str(OBSERVATION.id)
        assert written['Xmp.dwc.scientificName'] == taxon.name
        meta = DerivedMetadata(path)
        assert not (meta.embedded_xmp or meta.embedded_exif or meta.embedded_iptc)
        assert meta.sidecar_xmp == written


@pytest.mark.parametrize('suffix', ['.png', '.WEBP'])
def test_tag_images__embedded_formats(tmp_path: Path, settings: Settings, suffix: str) -> None:
    path = tmp_path / f'photo{suffix}'
    Image.new('RGB', (4, 4)).save(path)
    assert tag_images([path], client=_client(OBSERVATION), settings=settings)
    exif, iptc, xmp = _read_file(path)
    assert exif['Exif.GPSInfo.GPSLatitudeRef'] == 'N'
    assert bool(iptc) is (suffix == '.png')
    assert _observation_id(xmp) == str(OBSERVATION.id)
    assert _observation_id(_read_file(path.with_suffix('.xmp'))[2]) == str(OBSERVATION.id)


@pytest.mark.parametrize('refresh', [False, True])
def test_iptc_only_mixed_batch(image_path: Path, settings: Settings, refresh: bool) -> None:
    webp = image_path.with_suffix('.webp')
    Image.new('RGB', (4, 4)).save(webp)
    with closing(pyexiv2.Image(str(webp))) as img:
        img.modify_xmp({'Xmp.dc.subject': ['inat:taxon_id=42']})
    before = webp.read_bytes()
    settings.xmp = settings.exif = settings.sidecar = False
    settings.iptc = True
    operation = refresh_tags if refresh else tag_images
    results = operation([webp, image_path], client=_client(OBSERVATION), settings=settings)
    assert [meta.image_path for meta in results] == [image_path]
    assert webp.read_bytes() == before
    assert not webp.with_suffix('.xmp').exists()
    assert _observation_id(_read_file(image_path)[1]) == str(OBSERVATION.id)


def test_tag_images__no_destination(image_path: Path, settings: Settings) -> None:
    settings.exif = settings.iptc = settings.xmp = settings.sidecar = False
    assert not tag_images([image_path], client=_client(OBSERVATION), settings=settings)
    assert image_path.read_bytes() == DEMO_IMAGE.read_bytes()
    assert not image_path.with_suffix('.xmp').exists()
    assert tag_images([], client=_client(OBSERVATION), settings=settings)[0].summary

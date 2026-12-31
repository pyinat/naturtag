import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Optional
from unittest.mock import MagicMock, patch

import pyexiv2
import pytest
from pyinaturalist import Observation, Taxon

from naturtag.metadata import DerivedMetadata, KeywordMetadata
from naturtag.metadata.derived import (
    _get_common_keywords,
    _get_hierarchical_keywords,
    _get_id_keywords,
    _get_taxon_hierarchical_keywords,
    _get_taxonomy_keywords,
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
def settings(tmp_path) -> Settings:
    return Settings(path=tmp_path / 'settings.yml')


def _client(observation: Observation) -> MagicMock:
    return MagicMock(from_id=MagicMock(return_value=observation))


def _read_file(path: Path) -> tuple[dict, dict]:
    """Read EXIF and XMP from a single file, without merging in a sidecar"""
    img = pyexiv2.Image(str(path))
    try:
        return img.read_exif(), img.read_xmp()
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
    results = tag_images([image_path], client=_client(OBSERVATION), settings=settings)

    meta = DerivedMetadata(image_path)
    assert [r.image_path for r in results] == [image_path]
    assert meta.observation_id == OBSERVATION.id
    assert meta.taxon_id == SPECIES.id
    assert meta.coordinates == pytest.approx(OBSERVATION.location, abs=1e-4)
    kv_keywords = meta.keyword_meta.kv_keywords
    assert kv_keywords['taxonomy:family'] == 'Rhagionidae'
    assert kv_keywords['taxonomy:species'] == 'Chrysopilus ornatus'
    assert 'Animalia|Rhagionidae|Chrysopilus ornatus' in meta.keyword_meta.hier_keywords
    assert 'Ornate Snipe Fly' in meta.keyword_meta.normal_keywords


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
    original_exif, _ = _read_file(image_path)

    tag_images([image_path], client=_client(OBSERVATION), settings=settings)

    sidecar_path = image_path.with_suffix('.xmp')
    assert sidecar_path.is_file() is sidecar_written
    if sidecar_written:
        assert _observation_id(_read_file(sidecar_path)[1]) == str(OBSERVATION.id)
    exif, xmp = _read_file(image_path)
    assert (_observation_id(xmp) == str(OBSERVATION.id)) is xmp_written
    assert (exif != original_exif) is exif_written
    if not any([xmp_written, exif_written]):
        assert image_path.read_bytes() == DEMO_IMAGE.read_bytes()


def test_tag_images__raw(tmp_path, settings):
    """For RAW images, tags are written to a sidecar only"""
    raw_path = tmp_path / DEMO_RAW.name
    shutil.copy(DEMO_RAW, raw_path)

    tag_images([raw_path], client=_client(OBSERVATION), settings=settings)

    assert raw_path.read_bytes() == DEMO_RAW.read_bytes()
    assert _observation_id(_read_file(raw_path.with_suffix('.xmp'))[1]) == str(OBSERVATION.id)
    assert DerivedMetadata(raw_path).observation_id == OBSERVATION.id


def test_tag_images__retag_removes_stale_dwc(image_path, settings):
    """Re-tagging an image with a taxon only removes DwC tags from the previous observation, from
    both the image and its sidecar
    """
    shutil.copy(DEMO_IMAGE.with_suffix('.xmp'), image_path.with_suffix('.xmp'))
    tag_images([image_path], client=_client(OBSERVATION), settings=settings)

    taxon_only = Observation(taxon=SUBSPECIES)
    tag_images([image_path], client=_client(taxon_only), settings=settings)

    expected = DerivedMetadata().from_observation(taxon_only, common_names=True, hierarchical=True)
    expected_keys = _dwc_keys(expected.xmp)
    meta = DerivedMetadata(image_path)
    assert meta.observation_id is None
    assert meta.taxon_id == SUBSPECIES.id
    assert _dwc_keys(meta.xmp) == expected_keys
    assert _dwc_keys(_read_file(image_path)[1]) == expected_keys
    assert _dwc_keys(_read_file(image_path.with_suffix('.xmp'))[1]) == expected_keys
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

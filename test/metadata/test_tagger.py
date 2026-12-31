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

from naturtag.metadata import KeywordMetadata
from naturtag.metadata.base import BaseMetadata, _create_sidecar_stub
from naturtag.metadata.derived import (
    DerivedMetadata,
    _get_common_keywords,
    _get_hierarchical_keywords,
    _get_id_keywords,
    _get_taxon_hierarchical_keywords,
    _get_taxonomy_keywords,
)
from naturtag.metadata.tagger import (
    SourceLookup,
    _refresh_tags_iter,
    observation_to_metadata,
    refresh_metadata_tags,
    refresh_tags,
    tag_images,
)
from naturtag.storage import Settings
from test.conftest import DEMO_IMAGES_DIR, SAMPLE_DATA_DIR

DEMO_IMAGE = DEMO_IMAGES_DIR / '78513963.jpg'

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


@pytest.fixture
def mock_client():
    """A client mock that returns a fixed OBSERVATION for any from_id() lookup."""
    client = MagicMock()
    client.from_id.return_value = OBSERVATION
    return client


def _tag_raw_jpg_pair(tmp_path, mock_client, settings):
    """Copy a RAW+JPG pair sharing a basename into tmp_path and tag both."""
    jpg = tmp_path / 'photo1.jpg'
    jpg.write_bytes(DEMO_IMAGE.read_bytes())
    raw = tmp_path / 'photo1.ORF'
    raw.write_bytes((SAMPLE_DATA_DIR / 'raw_without_sidecar.ORF').read_bytes())

    results = tag_images([jpg, raw], taxon_id=SPECIES.id, client=mock_client, settings=settings)
    return jpg, raw, results


def test_tag_images__raw_and_jpg_pair_share_sidecar(tmp_path, mock_client, settings):
    """Tagging a RAW+JPG pair (same stem, same dir) writes to a single shared XMP sidecar."""
    jpg, raw, results = _tag_raw_jpg_pair(tmp_path, mock_client, settings)

    shared_sidecar = tmp_path / 'photo1.xmp'
    assert shared_sidecar.is_file()
    assert {m.image_path for m in results} == {jpg, raw}
    assert all(m.sidecar_path == shared_sidecar for m in results)


def test_tag_images__raw_pre_existing_alt_sidecar_not_shared_with_jpg(
    tmp_path, mock_client, settings
):
    """Documents a known limitation: if the RAW file already has a sidecar under the alternate
    ``{ext}.xmp`` naming (used to disambiguate multiple raw formats sharing a stem), a
    newly-paired jpg doesn't discover it and writes its own separate default-named sidecar
    instead of sharing it.
    """
    alt_sidecar = tmp_path / 'photo1.ORF.xmp'
    _create_sidecar_stub(alt_sidecar)

    jpg, raw, results = _tag_raw_jpg_pair(tmp_path, mock_client, settings)

    default_sidecar = tmp_path / 'photo1.xmp'
    assert alt_sidecar.is_file()
    assert default_sidecar.is_file()
    by_path = {m.image_path: m for m in results}
    assert by_path[raw].sidecar_path == alt_sidecar
    assert by_path[jpg].sidecar_path == default_sidecar


def test_tag_images__raw_and_jpg_pair_writes_sidecar_once(tmp_path, mock_client, settings):
    """Tagging a RAW+JPG pair only writes their shared sidecar"""
    with patch.object(BaseMetadata, '_write_sidecar') as mock_write_sidecar:
        _tag_raw_jpg_pair(tmp_path, mock_client, settings)

    mock_write_sidecar.assert_not_called()


def test_tag_images__raw_and_jpg_pair_retag_removes_stale_dwc(tmp_path, settings):
    """Re-tagging a RAW+JPG pair with a taxon only removes DwC tags from the previous observation,
    from both files and their shared sidecar
    """
    jpg = tmp_path / 'photo1.jpg'
    jpg.write_bytes(DEMO_IMAGE.read_bytes())
    raw = tmp_path / 'photo1.ORF'
    raw.write_bytes((SAMPLE_DATA_DIR / 'raw_without_sidecar.ORF').read_bytes())
    tag_images([jpg, raw], client=_client(OBSERVATION), settings=settings)

    taxon_only = Observation(taxon=SUBSPECIES)
    tag_images([jpg, raw], client=_client(taxon_only), settings=settings)

    expected = DerivedMetadata().from_observation(taxon_only, common_names=True, hierarchical=True)
    expected_keys = _dwc_keys(expected.xmp)
    for path in (jpg, raw):
        meta = DerivedMetadata(path)
        assert meta.observation_id is None
        assert meta.taxon_id == SUBSPECIES.id
        assert _dwc_keys(meta.xmp) == expected_keys
    assert _dwc_keys(_read_file(jpg)[1]) == expected_keys
    assert _dwc_keys(_read_file(tmp_path / 'photo1.xmp')[1]) == expected_keys


def test_refresh_metadata_tags__pair_not_found(tmp_path, mock_client, settings):
    """If no records are found for a pair's IDs, neither file is written"""
    jpg, raw, _ = _tag_raw_jpg_pair(tmp_path, mock_client, settings)
    sidecar = tmp_path / 'photo1.xmp'
    before = {p: p.read_bytes() for p in (jpg, raw, sidecar)}
    mock_client.from_id.return_value = None

    result = refresh_metadata_tags(DerivedMetadata(jpg), mock_client, settings, raw_path=raw)

    assert result is None
    mock_client.from_id.assert_called_with(OBSERVATION.id, SPECIES.id)
    assert {p: p.read_bytes() for p in before} == before


@pytest.mark.parametrize('pass_failed_paths', [False, True], ids=['no_out_param', 'with_out_param'])
def test_tag_images__one_path_failure_does_not_drop_other_results(
    tmp_path, mock_client, settings, pass_failed_paths
):
    """A write failure on one path (e.g. a locked/corrupted file) doesn't discard results already
    produced for other paths in the same batch. When the optional failed_paths out-param is
    provided, it also collects the failed path."""
    jpg = tmp_path / 'a.jpg'
    jpg.write_bytes(DEMO_IMAGE.read_bytes())
    other = tmp_path / 'b.jpg'
    other.write_bytes(DEMO_IMAGE.read_bytes())

    original_write = BaseMetadata.write

    def flaky_write(self, *args, **kwargs):
        if self.image_path == jpg:
            raise RuntimeError('simulated corrupt file')
        return original_write(self, *args, **kwargs)

    failed_paths = [] if pass_failed_paths else None
    with patch.object(DerivedMetadata, 'write', flaky_write):
        results = tag_images(
            [jpg, other],
            taxon_id=SPECIES.id,
            client=mock_client,
            settings=settings,
            failed_paths=failed_paths,
        )

    assert {m.image_path for m in results} == {other}
    if pass_failed_paths:
        assert failed_paths == [jpg]


def test_tag_images__raw_write_failure_excludes_raw_from_results_and_failed_paths(
    tmp_path, mock_client, settings
):
    """A write failure on the paired RAW file doesn't discard the companion's already-successful
    tag result, but the RAW file itself isn't reported as tagged and is recorded in
    failed_paths."""
    jpg = tmp_path / 'photo1.jpg'
    jpg.write_bytes(DEMO_IMAGE.read_bytes())
    raw = tmp_path / 'photo1.ORF'
    raw.write_bytes((SAMPLE_DATA_DIR / 'raw_without_sidecar.ORF').read_bytes())

    original_write = BaseMetadata.write

    def flaky_write(self, *args, **kwargs):
        if self.image_path == raw:
            raise RuntimeError('simulated corrupt RAW file')
        return original_write(self, *args, **kwargs)

    failed_paths: list[Path] = []
    with patch.object(DerivedMetadata, 'write', flaky_write):
        results = tag_images(
            [jpg, raw],
            taxon_id=SPECIES.id,
            client=mock_client,
            settings=settings,
            failed_paths=failed_paths,
        )

    assert {m.image_path for m in results} == {jpg}
    assert failed_paths == [raw]


def test_tag_images__corrupt_shared_sidecar_reports_raw_failure(tmp_path, mock_client, settings):
    """If the shared sidecar of a RAW+JPG pair can't be opened for writing, the RAW file is
    reported as failed instead of tagged, while the companion's embedded write still succeeds."""
    (tmp_path / 'photo1.xmp').write_text('not valid XMP')

    failed_paths: list[Path] = []
    jpg = tmp_path / 'photo1.jpg'
    jpg.write_bytes(DEMO_IMAGE.read_bytes())
    raw = tmp_path / 'photo1.ORF'
    raw.write_bytes((SAMPLE_DATA_DIR / 'raw_without_sidecar.ORF').read_bytes())
    results = tag_images(
        [jpg, raw],
        taxon_id=SPECIES.id,
        client=mock_client,
        settings=settings,
        failed_paths=failed_paths,
    )

    assert {m.image_path for m in results} == {jpg}
    assert failed_paths == [raw]


def test_tag_images__raw_and_jpg_pair_sidecar_only_writes_shared_sidecar(tmp_path, mock_client):
    """With only sidecar writes enabled, the RAW file's write doesn't include XMP, so the
    companion still writes the new tags to the shared sidecar."""
    settings = Settings(
        path=tmp_path / 'settings.yml', sidecar=True, exif=False, iptc=False, xmp=False
    )
    _tag_raw_jpg_pair(tmp_path, mock_client, settings)

    sidecar_meta = DerivedMetadata(tmp_path / 'photo1.xmp')
    assert sidecar_meta.taxon_id == SPECIES.id


def test_tag_images__jpg_embedded_only_xmp_not_copied_to_shared_sidecar(
    tmp_path, mock_client, settings
):
    """Documents a known limitation: if a jpg has XMP tags embedded directly in the file
    that were never copied into any sidecar, tagging it together with a paired RAW file no
    longer propagates those jpg-embedded-only tags into the shared sidecar, since the jpg's
    own sidecar write (which used to copy them there) is now skipped as redundant.
    """
    jpg = tmp_path / 'photo1.jpg'
    jpg.write_bytes(DEMO_IMAGE.read_bytes())
    raw = tmp_path / 'photo1.ORF'
    raw.write_bytes((SAMPLE_DATA_DIR / 'raw_without_sidecar.ORF').read_bytes())

    pre_existing = DerivedMetadata(jpg)
    pre_existing.update({'Xmp.dc.identifier': 'pre-existing embedded tag'})
    pre_existing.write(write_exif=False, write_iptc=False, write_xmp=True, write_sidecar=False)

    tag_images([jpg, raw], taxon_id=SPECIES.id, client=mock_client, settings=settings)

    shared_sidecar = tmp_path / 'photo1.xmp'
    sidecar_meta = DerivedMetadata(shared_sidecar)
    assert 'Xmp.dc.identifier' not in sidecar_meta.xmp

    jpg_meta = DerivedMetadata(jpg)
    assert jpg_meta.xmp.get('Xmp.dc.identifier') == 'pre-existing embedded tag'


@pytest.mark.parametrize('case_insensitive_fs', [True, False])
def test_tag_images__pair_with_mixed_case_basenames(
    tmp_path, mock_client, settings, case_insensitive_fs
):
    """A pair whose basenames differ only in case shares one sidecar on a case-insensitive
    filesystem, so jpg-embedded-only XMP must not reach the RAW's sidecar. On a case-sensitive
    filesystem, each file gets its own sidecar.
    """
    jpg = tmp_path / 'IMG_0001.JPG'
    jpg.write_bytes(DEMO_IMAGE.read_bytes())
    raw = tmp_path / 'img_0001.ORF'
    raw.write_bytes((SAMPLE_DATA_DIR / 'raw_without_sidecar.ORF').read_bytes())

    pre_existing = DerivedMetadata(jpg)
    pre_existing.update({'Xmp.dc.identifier': 'pre-existing embedded tag'})
    pre_existing.write(write_exif=False, write_iptc=False, write_xmp=True, write_sidecar=False)

    with patch(
        'naturtag.metadata.tagger._is_case_insensitive_fs', return_value=case_insensitive_fs
    ):
        tag_images([jpg, raw], taxon_id=SPECIES.id, client=mock_client, settings=settings)

    raw_sidecar_meta = DerivedMetadata(tmp_path / 'img_0001.xmp')
    assert 'Xmp.dc.identifier' not in raw_sidecar_meta.xmp
    assert DerivedMetadata(raw).taxon_id == SPECIES.id
    # The companion only writes its own sidecar when it isn't shared with the RAW file
    assert (tmp_path / 'IMG_0001.xmp').is_file() is not case_insensitive_fs


def test_refresh_tags__no_raw_path_refreshes_only_companion(tmp_path, mock_client, settings):
    """Without a raw_path, refresh behaves as it did before RAW+JPG pairing existed."""
    jpg = tmp_path / 'photo1.jpg'
    jpg.write_bytes(DEMO_IMAGE.read_bytes())
    tag_images([jpg], taxon_id=SPECIES.id, client=mock_client, settings=settings)

    result = refresh_metadata_tags(DerivedMetadata(jpg), mock_client, settings)

    assert result.image_path == jpg
    assert (tmp_path / 'photo1.xmp').is_file()


def test_refresh_tags__refreshes_paired_raw_file(tmp_path, mock_client, settings):
    """Refreshing a card's companion path also refreshes its paired RAW file's metadata, via
    their shared sidecar."""
    jpg, raw, _ = _tag_raw_jpg_pair(tmp_path, mock_client, settings)

    result = refresh_metadata_tags(DerivedMetadata(jpg), mock_client, settings, raw_path=raw)

    assert result.image_path == jpg
    raw_metadata = DerivedMetadata(raw)
    assert raw_metadata.taxon_id == SPECIES.id
    assert raw_metadata.sidecar_path == result.sidecar_path


def test_refresh_tags__paired_raw_shares_single_observation_fetch(tmp_path, mock_client, settings):
    """Refreshing a paired RAW+JPG card fetches the observation once, not once per path."""
    jpg, raw, _ = _tag_raw_jpg_pair(tmp_path, mock_client, settings)
    mock_client.from_id.reset_mock()

    refresh_metadata_tags(DerivedMetadata(jpg), mock_client, settings, raw_path=raw)

    mock_client.from_id.assert_called_once()


def test_refresh_tags__paired_raw_dedupes_sidecar_write(tmp_path, mock_client, settings):
    """Refreshing a RAW+JPG pair only writes their shared sidecar once, not twice."""
    jpg, raw, _ = _tag_raw_jpg_pair(tmp_path, mock_client, settings)

    with patch.object(BaseMetadata, '_write_sidecar') as mock_write_sidecar:
        refresh_metadata_tags(DerivedMetadata(jpg), mock_client, settings, raw_path=raw)

    mock_write_sidecar.assert_not_called()


def test_refresh_tags__does_not_leak_companion_only_metadata_to_raw(
    tmp_path, mock_client, settings
):
    """Refreshing a paired RAW+JPG card only propagates the observation-derived data to the RAW
    file, not any of the companion's own pre-existing, unrelated metadata."""
    jpg, raw, _ = _tag_raw_jpg_pair(tmp_path, mock_client, settings)

    # Add metadata to the JPG's own file that has nothing to do with the observation
    jpg_only = DerivedMetadata(jpg)
    jpg_only.update({'Xmp.dc.identifier': 'jpg-only tag'})
    jpg_only.write(write_exif=False, write_iptc=False, write_xmp=True, write_sidecar=False)

    refresh_metadata_tags(DerivedMetadata(jpg), mock_client, settings, raw_path=raw)

    raw_metadata = DerivedMetadata(raw)
    assert 'Xmp.dc.identifier' not in raw_metadata.xmp


def test_refresh_tags__companion_write_failure_returns_none(tmp_path, mock_client, settings):
    """A write failure on the companion path aborts the refresh and returns None."""
    jpg = tmp_path / 'photo1.jpg'
    jpg.write_bytes(DEMO_IMAGE.read_bytes())
    tag_images([jpg], taxon_id=SPECIES.id, client=mock_client, settings=settings)

    with patch.object(DerivedMetadata, 'write', side_effect=RuntimeError('simulated corrupt file')):
        result = refresh_metadata_tags(DerivedMetadata(jpg), mock_client, settings)

    assert result is None


def test_refresh_tags__raw_write_failure_does_not_discard_companion_result(
    tmp_path, mock_client, settings
):
    """A write failure on the paired RAW file doesn't discard the companion's already-successful
    refresh result."""
    jpg, raw, _ = _tag_raw_jpg_pair(tmp_path, mock_client, settings)

    original_write = BaseMetadata.write

    def flaky_write(self, *args, **kwargs):
        if self.image_path == raw:
            raise RuntimeError('simulated corrupt RAW file')
        return original_write(self, *args, **kwargs)

    with patch.object(DerivedMetadata, 'write', flaky_write):
        result = refresh_metadata_tags(DerivedMetadata(jpg), mock_client, settings, raw_path=raw)

    assert result is not None
    assert result.image_path == jpg


def test_refresh_tags_iter__yields_both_companion_and_raw_for_pair(tmp_path, mock_client, settings):
    """_refresh_tags_iter yields a result for each file in a RAW+JPG pair, not just the
    companion, so callers (e.g. the CLI's refresh command) count both refreshed files."""
    jpg, raw, _ = _tag_raw_jpg_pair(tmp_path, mock_client, settings)

    results = list(_refresh_tags_iter([jpg, raw], client=mock_client, settings=settings))

    assert {m.image_path for m in results if m} == {jpg, raw}


def test_refresh_tags_iter__raw_write_failure_excludes_raw_from_results(
    tmp_path, mock_client, settings
):
    """_refresh_tags_iter doesn't yield a result for a paired RAW file whose write fails, even
    though the companion's refresh still succeeds."""
    jpg, raw, _ = _tag_raw_jpg_pair(tmp_path, mock_client, settings)

    original_write = BaseMetadata.write

    def flaky_write(self, *args, **kwargs):
        if self.image_path == raw:
            raise RuntimeError('simulated corrupt RAW file')
        return original_write(self, *args, **kwargs)

    with patch.object(DerivedMetadata, 'write', flaky_write):
        results = list(_refresh_tags_iter([jpg, raw], client=mock_client, settings=settings))

    assert {m.image_path for m in results if m} == {jpg}


def _copy_raw_jpg_pair(tmp_path) -> tuple[Path, Path]:
    """Copy a RAW+JPG pair sharing a basename into tmp_path, without tagging either."""
    jpg = tmp_path / 'photo1.jpg'
    jpg.write_bytes(DEMO_IMAGE.read_bytes())
    raw = tmp_path / 'photo1.ORF'
    raw.write_bytes((SAMPLE_DATA_DIR / 'raw_without_sidecar.ORF').read_bytes())
    return jpg, raw


def _fail_on(method_name: str, bad_path: Path):
    """Patch a metadata method to raise a RuntimeError (like exiv2 does on a corrupted or locked
    file) for a single path only"""
    cls = BaseMetadata if method_name == 'read_metadata' else DerivedMetadata
    original = getattr(cls, method_name)

    def flaky(self, *args, **kwargs):
        if self.image_path == bad_path:
            raise RuntimeError('simulated corrupt file')
        return original(self, *args, **kwargs)

    return patch.object(cls, method_name, flaky)


@pytest.mark.parametrize('failing_file', ['jpg', 'raw'])
@pytest.mark.parametrize('failing_method', ['read_metadata', 'write'], ids=['read', 'write'])
def test_tag_images__pair_failure_does_not_block_other_file(
    tmp_path, mock_client, settings, failing_file, failing_method
):
    """When one file in a RAW+JPG pair can't be read or written, the other file is still tagged
    (including the shared sidecar), and only the failed file is reported in failed_paths."""
    jpg, raw = _copy_raw_jpg_pair(tmp_path)
    bad, good = (jpg, raw) if failing_file == 'jpg' else (raw, jpg)

    failed_paths: list[Path] = []
    with _fail_on(failing_method, bad):
        results = tag_images(
            [jpg, raw],
            taxon_id=SPECIES.id,
            client=mock_client,
            settings=settings,
            failed_paths=failed_paths,
        )

    assert [m.image_path for m in results] == [good]
    assert failed_paths == [bad]
    assert DerivedMetadata(tmp_path / 'photo1.xmp').taxon_id == SPECIES.id


OTHER_OBSERVATION = Observation(id=12345, taxon=SUBSPECIES)


def _clear_metadata(path: Path):
    with pyexiv2.Image(str(path)) as img:
        img.clear_exif()
        img.clear_iptc()
        img.clear_xmp()


@pytest.mark.parametrize(
    'jpg_observation, expected_jpg_observation',
    [(None, OBSERVATION), (OTHER_OBSERVATION, OTHER_OBSERVATION)],
    ids=['untagged_jpg_uses_raw_ids', 'tagged_jpg_keeps_own_ids'],
)
def test_refresh_tags_iter__pair_refreshes_each_file_from_own_ids(
    tmp_path, settings, jpg_observation, expected_jpg_observation
):
    """Each file in a RAW+JPG pair is refreshed from its own existing IDs; a file with no IDs
    falls back to its partner's. The RAW file's IDs are never overwritten with the JPG's."""
    jpg, raw = _copy_raw_jpg_pair(tmp_path)
    client = MagicMock()
    client.from_id.side_effect = lambda obs_id, taxon_id: {
        OBSERVATION.id: OBSERVATION,
        OTHER_OBSERVATION.id: OTHER_OBSERVATION,
    }[obs_id]

    # Tag each file separately, with separate sidecars, so they can hold different IDs
    _create_sidecar_stub(tmp_path / 'photo1.ORF.xmp')
    tag_images([raw], observation_id=OBSERVATION.id, client=client, settings=settings)
    _clear_metadata(jpg)
    if jpg_observation:
        tag_images([jpg], observation_id=jpg_observation.id, client=client, settings=settings)

    results = list(_refresh_tags_iter([jpg, raw], client=client, settings=settings))

    assert {m.image_path for m in results if m} == {jpg, raw}
    assert DerivedMetadata(jpg).observation_id == expected_jpg_observation.id
    assert DerivedMetadata(raw).observation_id == OBSERVATION.id


@pytest.mark.parametrize('failing_file', ['jpg', 'raw'])
@pytest.mark.parametrize('failing_method', ['read_metadata', 'write'], ids=['read', 'write'])
def test_refresh_tags_iter__pair_failure_does_not_block_other_file(
    tmp_path, mock_client, settings, failing_file, failing_method
):
    """When one file in a RAW+JPG pair can't be read or written, the other file is still
    refreshed."""
    jpg, raw, _ = _tag_raw_jpg_pair(tmp_path, mock_client, settings)
    bad, good = (jpg, raw) if failing_file == 'jpg' else (raw, jpg)

    with _fail_on(failing_method, bad):
        results = list(_refresh_tags_iter([jpg, raw], client=mock_client, settings=settings))

    assert [m.image_path for m in results if m] == [good]


def test_refresh_tags__raw_read_failure_still_refreshes_companion(tmp_path, mock_client, settings):
    """A paired RAW file whose metadata can't be read doesn't prevent refreshing the companion
    (displayed) image."""
    jpg, raw, _ = _tag_raw_jpg_pair(tmp_path, mock_client, settings)

    with _fail_on('read_metadata', raw):
        result = refresh_metadata_tags(DerivedMetadata(jpg), mock_client, settings, raw_path=raw)

    assert result is not None
    assert result.image_path == jpg

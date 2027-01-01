from pathlib import Path

import pytest
from PIL import Image
from pyinaturalist import Coordinates, Observation

from naturtag.metadata.derived import (
    DWC_XMP_KEYS,
    DerivedMetadata,
    get_inaturalist_ids,
    simplify_keys,
)
from naturtag.metadata.gps import to_exif_coords, to_xmp_coords
from test.conftest import DEMO_IMAGES_DIR, _make_obs, _make_taxon

DEMO_IMAGE = DEMO_IMAGES_DIR / '78513963.jpg'


@pytest.mark.parametrize(
    'input_dict, expected',
    [
        ({'my_namespace:Sub_Family': 'Panorpinae'}, {'subfamily': 'Panorpinae'}),
        ({'Xmp.dwc.taxonID': '12345'}, {'xmp.dwc.taxonid': '12345'}),
        ({'UPPER_CASE': 'val'}, {'uppercase': 'val'}),
        ({'a:b:c': 'val'}, {'c': 'val'}),
        ({}, {}),
    ],
)
def test_simplify_keys(input_dict, expected):
    assert simplify_keys(input_dict) == expected


@pytest.mark.parametrize(
    'metadata, expected_taxon, expected_obs',
    [
        ({'taxonid': '202860', 'catalognumber': '49459966'}, 202860, 49459966),
        ({'taxonid': '12345'}, 12345, None),
        ({'catalognumber': '67890'}, None, 67890),
        ({'dwc:taxonid': '100', 'dwc:catalognumber': '200'}, 100, 200),
        ({'observationid': '111'}, None, 111),
        ({}, None, None),
    ],
)
def test_get_inaturalist_ids(metadata, expected_taxon, expected_obs):
    taxon_id, observation_id = get_inaturalist_ids(metadata)
    assert taxon_id == expected_taxon
    assert observation_id == expected_obs


def test_attrs():
    meta = DerivedMetadata(DEMO_IMAGE)

    assert meta.taxon_id == 202860
    assert meta.observation_id == 49459966
    assert meta.has_taxon is True
    assert meta.has_observation is True
    assert meta.has_coordinates is True
    assert meta.has_any_tags is True
    lat, lon = meta.coordinates
    assert abs(lat - 41.199) < 0.01
    assert abs(lon - (-93.657)) < 0.01
    assert '2020-06-06' in meta.date
    assert meta.taxon_url == 'https://www.inaturalist.org/taxa/202860'
    assert meta.observation_url == 'https://www.inaturalist.org/observations/49459966'
    combined = meta.combined
    assert any(k.startswith('Exif.') for k in combined)
    assert any(k.startswith('Xmp.') for k in combined)
    simplified = meta.simplified
    assert simplified['taxonid'] == '202860'
    assert simplified['catalognumber'] == '49459966'
    assert simplified['kingdom'] == 'Animalia'
    summary = meta.summary
    assert 'Chrysopilus ornatus' in summary
    assert '78513963' in summary


def test_to_observation():
    meta = DerivedMetadata(DEMO_IMAGE)
    obs = meta.to_observation()
    assert obs.taxon.id == 202860
    assert obs.id == 49459966


def test_empty_metadata():
    meta = DerivedMetadata()
    assert meta.taxon_id is None
    assert meta.observation_id is None
    assert meta.has_taxon is False
    assert meta.has_observation is False
    assert meta.has_coordinates is False


def test_update__refreshes_derived_properties():
    meta = DerivedMetadata(DEMO_IMAGE)
    assert meta.taxon_id == 202860
    meta.update({'Xmp.dwc.taxonID': '999999'})
    assert meta.combined['Xmp.dwc.taxonID'] == '999999'


def test_update__empty_is_noop():
    meta = DerivedMetadata(DEMO_IMAGE)
    original_taxon_id = meta.taxon_id
    meta.update({})
    assert meta.taxon_id == original_taxon_id


@pytest.mark.parametrize(
    'exif, sidecar, embedded, expected',
    [
        ((41, -93), (3, 4), (5, 6), (41, -93)),
        ((0, 0), (3, 4), (5, 6), (3, 4)),
        ((0, -93), (3, 4), (5, 6), (0, -93)),
        (None, (0, 0), (5, 0), (5, 0)),
        (None, None, (0, 0), (1, 2)),
    ],
)
def test_coordinates__prefer_gps(
    tmp_path: Path,
    exif: Coordinates | None,
    sidecar: Coordinates | None,
    embedded: Coordinates,
    expected: Coordinates,
) -> None:
    path = tmp_path / 'photo.jpg'
    Image.new('RGB', (4, 4)).save(path)
    photo = DerivedMetadata(path)
    if exif:
        photo.update(to_exif_coords(exif))
    photo.update(to_xmp_coords(embedded))
    photo.write(write_sidecar=False)
    separate = DerivedMetadata(path.with_suffix('.xmp'))
    separate.update({'Xmp.dwc.decimalLatitude': '1', 'Xmp.dwc.decimalLongitude': '2'})
    if sidecar:
        separate.update(to_xmp_coords(sidecar))
    separate.write()

    reopened = DerivedMetadata(path)
    assert reopened.coordinates == expected
    assert reopened.to_observation().location == (1, 2)


def test_coordinates__edited_xmp_survives_tagging(tmp_path: Path) -> None:
    path = tmp_path / 'photo.xmp'
    photo = DerivedMetadata(path)
    photo.update(to_xmp_coords((41, -93)))
    photo.write()
    photo.from_observation(_make_obs(location=(1, 2)))
    photo.write()
    assert DerivedMetadata(path).coordinates == (41, -93)


def test_update_coordinates():
    meta = DerivedMetadata(DEMO_IMAGE)
    new_coords = (51.5074, -0.1278)
    meta.update_coordinates(new_coords)
    assert meta.coordinates == new_coords

    meta.update_coordinates(None)
    assert meta.has_coordinates is False


def test_summary():
    """Test summary contains all expected fields and formats them correctly."""
    meta = DerivedMetadata(DEMO_IMAGE)

    assert meta.has_taxon
    lines = meta.summary.split('\n')
    assert len(lines) == 5
    summary_dict = {}
    for line in lines:
        if ': ' in line:
            field, value = line.split(': ', 1)
            summary_dict[field] = value

    assert str(DEMO_IMAGE) in summary_dict['Path']
    assert '2020-06-06' in summary_dict['Date']

    # Taxon
    assert 'Chrysopilus ornatus' in summary_dict['Taxon']
    assert 'Ornate Snipe Fly' in summary_dict['Taxon']
    assert 'unknown taxon' not in summary_dict['Taxon']

    # Location
    assert 'Rolling Thunder Prairie' in summary_dict['Location']
    assert 'Iowa' in summary_dict['Location']
    assert '41.199' in summary_dict['Location']
    assert '-93.657' in summary_dict['Location']

    # Metadata types
    metadata_types = summary_dict['Metadata types'].split(', ')
    assert 'EXIF' in metadata_types
    assert 'IPTC' in metadata_types
    assert 'XMP' in metadata_types
    assert 'Sidecar' in metadata_types


def test_summary__no_taxon():
    meta = DerivedMetadata(DEMO_IMAGE)
    meta._observation = Observation(id=999, taxon=None)
    meta._summary = None
    assert 'unknown taxon' in meta.summary
    assert 'Chrysopilus ornatus' not in meta.summary


def test_update__keyword_edits(tmp_path: Path) -> None:
    path = tmp_path / 'photo.jpg'
    Image.new('RGB', (4, 4)).save(path)
    meta = DerivedMetadata(path)
    for taxon_id in (42, 54, None, 42):
        expected = [f'inat:taxon_id={taxon_id}'] if taxon_id else []
        if taxon_id:
            meta.update({'Xmp.dc.subject': expected})
        else:
            meta.delete_xmp(['Xmp.dc.subject'])
            assert 'Xmp.dc.subject' not in meta.xmp
        assert meta.taxon_id == taxon_id
        assert meta.keyword_meta.keywords == expected
    meta.write(write_sidecar=False)
    reopened = DerivedMetadata(path)
    assert reopened.taxon_id == 42
    assert reopened.keyword_meta.keywords == ['inat:taxon_id=42']


def test_merge_and_update_coordinates(tmp_path: Path) -> None:
    path = tmp_path / 'photo.jpg'
    Image.new('RGB', (4, 4)).save(path)
    meta = DerivedMetadata(path)
    other = DerivedMetadata()
    title = {'lang="x-default"': 'Title', 'lang="de-DE"': 'Titel'}
    other.update(
        {'Xmp.xmp.Label': 'merged', 'Xmp.dc.title': title, 'Iptc.Application2.City': 'Ames'}
    )
    meta.merge(other)
    meta.update_coordinates((41.5, -93.5))
    meta.write()
    reopened = DerivedMetadata(path)
    assert reopened.iptc['Iptc.Application2.City'] == 'Ames'
    assert reopened.embedded_xmp['Xmp.xmp.Label'] == 'merged'
    assert reopened.sidecar_xmp['Xmp.xmp.Label'] == 'merged'
    assert reopened.xmp['Xmp.dc.title'] == title
    assert reopened.coordinates == (41.5, -93.5)
    assert DerivedMetadata(meta.sidecar_path).coordinates == (41.5, -93.5)


def test_summary__pathless_preview() -> None:
    meta = DerivedMetadata().from_observation(DerivedMetadata(DEMO_IMAGE).to_observation())
    assert 'Chrysopilus ornatus' in meta.summary
    assert not meta.has_sidecar


@pytest.mark.parametrize('observation_id', [100, None], ids=['observation', 'taxon'])
def test_from_observation__dwc_tags_tracked(observation_id: int | None) -> None:
    """Every DwC tag generated from an observation or taxon is one that re-tagging removes, so
    DWC_TERMS stays in sync with to_dwc()
    """
    taxon = _make_taxon(
        parent_id=199,
        rank_level=10,
        ancestors=[_make_taxon(id=47118, name='Animalia', rank='kingdom')],
    )
    observation = _make_obs(
        id=observation_id,
        taxon=taxon,
        description='Notes',
        license_code='cc-by',
        uri='https://www.inaturalist.org/observations/100',
        uuid='6448d03a-7f9a-4099-86d7-a3a4cbeac2ba',
    )
    meta = DerivedMetadata().from_observation(observation)
    generated = {k for k in meta.xmp if k.startswith(('Xmp.dwc.', 'Xmp.dcterms.'))}
    assert generated
    assert generated - DWC_XMP_KEYS == set()

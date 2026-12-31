"""Tests for naturtag/storage/client.py"""

import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from threading import Barrier
from unittest.mock import MagicMock, patch

import pytest
from pyinaturalist import Identification, Observation, Photo, Taxon, User, WrapperPaginator
from pyinaturalist.controllers import ObservationController, TaxonController
from pyinaturalist_convert import create_tables
from pyinaturalist_convert.db import get_db_taxa, save_observations
from pyinaturalist_convert.fts import create_observation_fts_table

from naturtag.constants import ROOT_TAXON_ID
from naturtag.storage.client import ObservationDbController, iNatDbClient

THUMB_URL = 'https://static.inaturalist.org/photos/10/square.jpg'


@pytest.fixture
def obs_controller() -> ObservationDbController:
    mock_client = MagicMock()
    mock_taxon_controller = MagicMock()
    controller = ObservationDbController(mock_client, taxon_controller=mock_taxon_controller)
    return controller


def _make_obs_page(ids: list[int]) -> list[Observation]:
    return [Observation(id=i, photos=[Photo(id=i, url=THUMB_URL)]) for i in ids]


def test_count_db_by_user(obs_controller: ObservationDbController, tmp_path: Path) -> None:
    db_path = tmp_path / 'observations.db'
    create_tables(db_path)
    obs_controller.client.db_path = db_path
    observations = [
        Observation(id=i, user=User(id=i, login=name))
        for i, name in enumerate(['one', 'two'], start=1)
    ]
    save_observations(observations, db_path)

    assert obs_controller.count_db() == 2
    assert obs_controller.count_db('one') == len(obs_controller.search_user_db('one')) == 1
    assert obs_controller.count_db('missing') == 0


def test_search_user_db_paginated__yields_pages(obs_controller):
    """Yields each non-empty page in order."""
    page1 = _make_obs_page([1, 2, 3])
    page2 = _make_obs_page([4, 5, 6])
    obs_controller.search_user_db = MagicMock(side_effect=[page1, page2, []])

    pages = list(obs_controller.search_user_db_paginated(username='testuser'))

    assert pages == [page1, page2]


def test_search_user_db_paginated__empty_db(obs_controller):
    """Yields nothing when the DB is empty."""
    obs_controller.search_user_db = MagicMock(return_value=[])

    pages = list(obs_controller.search_user_db_paginated(username='testuser'))

    assert pages == []


def test_search_user_db_paginated__calls_each_page(obs_controller):
    """Calls search_user_db with incrementing page numbers."""
    obs_controller.search_user_db = MagicMock(side_effect=[_make_obs_page([1]), []])

    list(obs_controller.search_user_db_paginated(username='testuser'))

    calls = obs_controller.search_user_db.call_args_list
    assert calls[0].kwargs['page'] == 1
    assert calls[1].kwargs['page'] == 2


def test_save__concurrent(tmp_path: Path) -> None:
    """The same new records can be saved from multiple threads at once"""
    db_path = tmp_path / 'observations.db'
    create_tables(db_path)
    create_observation_fts_table(db_path)
    client = iNatDbClient(db_path, session=MagicMock())
    n_rounds, n_records = 5, 30

    def save(barrier: Barrier, func: Callable, records: list) -> None:
        barrier.wait(timeout=10)
        func(records)

    with ThreadPoolExecutor(max_workers=3) as executor:
        for i in range(n_rounds):
            ids = range(i * 100 + 1, i * 100 + 1 + n_records)
            taxa = [Taxon(id=id, name=f'taxon {id}', rank='species') for id in ids]
            user = User(id=1, login='user')
            observations = [Observation(id=t.id, taxon=t, user=user) for t in taxa]
            barrier = Barrier(3)
            futures = [
                executor.submit(save, barrier, client.observations.save, observations),
                executor.submit(save, barrier, client.observations.save, observations[:1]),
                executor.submit(save, barrier, client.taxa.save, taxa),
            ]
            for future in futures:
                future.result()

    assert client.observations.count_db() == n_rounds * n_records


# -- Database-first lookups, with the API mocked at the pyinaturalist controller level --

SPECIES_ID = 202860
NEW_SPECIES_ID = 47219


def _species(partial_lineage: bool = True, **kwargs) -> Taxon:
    """A species with ancestors and children, like an API taxon record"""
    lineage = {'partial': True} if partial_lineage else {}
    return Taxon(
        id=SPECIES_ID,
        name='Chrysopilus ornatus',
        rank='species',
        ancestors=[
            Taxon(id=ROOT_TAXON_ID, name='Life', rank='stateofmatter', **lineage),
            Taxon(id=1, name='Animalia', rank='kingdom', **lineage),
            Taxon(id=3, name='Rhagionidae', rank='family', **lineage),
        ],
        children=[Taxon(id=999, name='Chrysopilus ornatus ssp', rank='subspecies', **lineage)],
        **kwargs,
    )


def _api_results(*records):
    """Mock API lookup by ID that returns copies of any matching records"""
    by_id = {record.id: record for record in records}
    return lambda ids, **params: WrapperPaginator(
        [deepcopy(by_id[id]) for id in ids if id in by_id]
    )


def _api_ids(mock_api: MagicMock) -> list[set[int]]:
    """Get the IDs requested in each API call"""
    return [set(c.args[0]) for c in mock_api.call_args_list]


class _FakeQuery:
    """Stand-in for an API search paginator that returns a single page of results"""

    def __init__(self, results: list[Observation]):
        self.results = results
        self.exhausted = False
        self.last_id = None

    def next_page(self) -> list[Observation]:
        self.exhausted = True
        return self.results


@pytest.fixture
def db_client(tmp_path) -> iNatDbClient:
    db_path = tmp_path / 'naturtag.db'
    create_tables(db_path)
    create_observation_fts_table(db_path)
    return iNatDbClient(db_path, session=MagicMock())


@pytest.fixture
def taxa_api():
    with patch.object(TaxonController, 'from_ids', side_effect=_api_results()) as mock_api:
        yield mock_api


@pytest.fixture
def obs_api():
    with patch.object(ObservationController, 'from_ids', side_effect=_api_results()) as mock_api:
        yield mock_api


@pytest.fixture
def obs_search_api():
    with patch.object(ObservationController, 'search') as mock_api:
        yield mock_api


def _user_obs(id: int, created_at: datetime, **kwargs) -> Observation:
    return Observation(
        id=id, created_at=created_at, user=User(id=1, login='user'), taxon=_species(), **kwargs
    )


@pytest.mark.parametrize(
    'refresh, expected_api_ids',
    [(False, [{NEW_SPECIES_ID}]), (True, [{SPECIES_ID, NEW_SPECIES_ID}])],
    ids=['db-first', 'refresh'],
)
def test_taxa_from_ids(db_client, taxa_api, refresh, expected_api_ids):
    """Taxa are read from the database if possible, and any others are fetched and saved"""
    db_client.taxa.save([_species()])
    new_taxon = Taxon(id=NEW_SPECIES_ID, name='Apis mellifera', rank='species')
    taxa_api.side_effect = _api_results(_species(), new_taxon)

    taxa = db_client.taxa.from_ids([SPECIES_ID, NEW_SPECIES_ID], refresh=refresh).all()

    assert {t.id for t in taxa} == {SPECIES_ID, NEW_SPECIES_ID}
    assert _api_ids(taxa_api) == expected_api_ids
    saved = get_db_taxa(db_client.db_path, ids=[NEW_SPECIES_ID])
    assert [t.name for t in saved] == ['Apis mellifera']


def test_taxa_from_ids__adds_taxonomy_from_db(db_client, taxa_api):
    """Taxa from the database get ancestor and child records, excluding the root taxon and the taxon
    itself
    """
    taxon = _species()
    taxon.ancestors.append(Taxon(id=SPECIES_ID, name='Chrysopilus ornatus', rank='species'))
    db_client.taxa.save([taxon])

    result = db_client.taxa(SPECIES_ID)

    assert [(t.id, t.name) for t in result.ancestors] == [(1, 'Animalia'), (3, 'Rhagionidae')]
    assert [(t.id, t.name) for t in result.children] == [(999, 'Chrysopilus ornatus ssp')]
    taxa_api.assert_not_called()


def test_taxa_from_ids__api_results_use_db_ancestors(db_client, taxa_api):
    """For taxa fetched from the API, partial ancestors are replaced with fuller local records"""
    family = Taxon(id=3, name='Rhagionidae', rank='family', preferred_common_name='Snipe Flies')
    db_client.taxa.save([family])
    taxa_api.side_effect = _api_results(_species())

    result = db_client.taxa(SPECIES_ID)

    assert result.family.preferred_common_name == 'Snipe Flies'


@pytest.mark.xfail(raises=KeyError, strict=True, reason='Missing ancestors are not handled yet')
def test_taxa_from_ids__missing_ancestor(db_client, taxa_api):
    """A local taxon whose ancestor can't be found locally or from the API is still returned"""
    db_client.taxa.save([_species()])
    with sqlite3.connect(db_client.db_path) as conn:
        conn.execute('DELETE FROM taxon WHERE id = 3')

    result = db_client.taxa(SPECIES_ID)

    assert [t.id for t in result.ancestors] == [1]


def test_taxa_search__saves_results(db_client):
    taxon = Taxon(id=NEW_SPECIES_ID, name='Apis mellifera', rank='species')
    with patch.object(TaxonController, 'search', return_value=WrapperPaginator([taxon])):
        results = db_client.taxa.search(q='apis').all()

    assert [t.id for t in results] == [NEW_SPECIES_ID]
    assert [t.name for t in get_db_taxa(db_client.db_path)] == ['Apis mellifera']


@pytest.mark.parametrize(
    'refresh, expected_api_ids',
    [(False, [{2}]), (True, [{1, 2}])],
    ids=['db-first', 'refresh'],
)
def test_observations_from_ids(db_client, obs_api, refresh, expected_api_ids):
    """Observations are read from the database if possible, and any others are fetched and saved"""
    db_client.observations.save([Observation(id=1, user=User(id=1, login='user'))])
    obs_api.side_effect = _api_results(
        Observation(id=1, user=User(id=1, login='user')),
        Observation(id=2, user=User(id=1, login='user')),
    )

    observations = db_client.observations.from_ids([1, 2], refresh=refresh).all()

    assert {obs.id for obs in observations} == {1, 2}
    assert _api_ids(obs_api) == expected_api_ids
    assert db_client.observations.count_db() == 2


def test_observations_from_ids__taxonomy(db_client, obs_api, taxa_api):
    db_client.observations.save([_user_obs(1, datetime(2024, 1, 1))])

    obs = db_client.observations.from_ids([1], taxonomy=True).one()

    assert [t.name for t in obs.taxon.ancestors] == ['Animalia', 'Rhagionidae']
    obs_api.assert_not_called()
    taxa_api.assert_not_called()


def test_observations_from_ids__ident_taxa(db_client, obs_api, taxa_api):
    """Identification taxa (IDs only) are replaced with full taxon records"""
    db_client.taxa.save([_species(partial_lineage=False)])
    obs = Observation(id=1, identifications=[Identification(id=1, taxon=Taxon(id=3))])
    obs_api.side_effect = _api_results(obs)

    obs = db_client.observations.from_ids([1], ident_taxa=True).one()

    assert obs.identifications[0].taxon.name == 'Rhagionidae'
    taxa_api.assert_not_called()


def test_from_id__observation(db_client, obs_api, taxa_api):
    """An observation's taxon is replaced with a full record, including ancestors"""
    db_client.taxa.save([_species()])
    taxon = Taxon(id=SPECIES_ID, name='Chrysopilus ornatus', rank='species')
    obs_api.side_effect = _api_results(Observation(id=1, taxon=taxon))

    obs = db_client.from_id(observation_id=1)

    assert obs.id == 1
    assert [t.name for t in obs.taxon.ancestors] == ['Animalia', 'Rhagionidae']


@pytest.mark.parametrize(
    'observation_id, expected_taxon_id',
    [(None, 11), (1, 10)],
    ids=['taxon-only', 'observation'],
)
def test_from_id__inactive_taxon(db_client, obs_api, taxa_api, observation_id, expected_taxon_id):
    """When tagging from a taxon only, an inactive taxon with a single synonym is replaced by its
    synonym. An observation's taxon is kept as-is.
    """
    inactive = Taxon(id=10, name='Old name', is_active=False, current_synonymous_taxon_ids=[11])
    taxa_api.side_effect = _api_results(inactive, Taxon(id=11, name='New name', is_active=True))
    obs_api.side_effect = _api_results(Observation(id=1, taxon=Taxon(id=10)))

    obs = db_client.from_id(observation_id=observation_id, taxon_id=10)

    assert obs.taxon.id == expected_taxon_id


@pytest.mark.parametrize(
    'observation_id, taxon_id',
    [(1, None), (None, 10)],
    ids=['observation', 'taxon'],
)
def test_from_id__not_found(db_client, obs_api, taxa_api, observation_id, taxon_id):
    assert db_client.from_id(observation_id=observation_id, taxon_id=taxon_id) is None


def test_search_user__enough_new_results(db_client, obs_search_api):
    """If new results fill the first page, the newest ones are returned"""
    db_client.observations.save([_user_obs(1, datetime(2020, 1, 1))])
    new_observations = [_user_obs(i, datetime(2024, 1, i)) for i in [2, 4, 3]]
    obs_search_api.return_value = _FakeQuery(new_observations)

    results = db_client.observations.search_user('user', limit=2)

    assert [obs.id for obs in results] == [4, 3]
    assert db_client.observations.count_db() == 4


def test_search_user__fewer_new_results(db_client, obs_search_api):
    """If new results don't fill the first page, the most recent saved observations are returned"""
    db_client.observations.save([_user_obs(i, datetime(2020, 1, i)) for i in [1, 2]])
    obs_search_api.return_value = _FakeQuery([_user_obs(3, datetime(2024, 1, 1))])

    results = db_client.observations.search_user('user', limit=10)

    assert [obs.id for obs in results] == [3, 2, 1]


def test_search_user__later_page(db_client, obs_search_api):
    """Later pages are read from the database only"""
    db_client.observations.save([_user_obs(i, datetime(2020, 1, i)) for i in [1, 2, 3]])

    results = db_client.observations.search_user('user', limit=2, page=2)

    assert [obs.id for obs in results] == [1]
    obs_search_api.assert_not_called()


def test_search_user__no_limit(db_client, obs_search_api):
    obs_search_api.return_value = _FakeQuery([_user_obs(1, datetime(2024, 1, 1))])
    assert db_client.observations.search_user('user', limit=0) == []

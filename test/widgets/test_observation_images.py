from datetime import datetime
from unittest.mock import MagicMock

import pytest
from pyinaturalist import Observation, Photo, Taxon
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImage, QPixmap

from naturtag.widgets.item_views import DetailRowsRole, IdRole, ObjectRole
from naturtag.widgets.observation_images import (
    ObservationImageWindow,
    ObservationList,
    ObservationPhoto,
)

THUMB_URL = 'https://static.inaturalist.org/photos/10/square.jpg'


def _make_obs(**kwargs) -> Observation:
    """Build a minimal Observation with sensible defaults, overridable via kwargs"""
    defaults = {
        'id': 100,
        'taxon': Taxon(
            id=1,
            name='Danaus plexippus',
            rank='species',
            preferred_common_name='Monarch Butterfly',
        ),
        'photos': [Photo(id=10, url=THUMB_URL)],
        'observed_on': datetime(2024, 6, 15),
        'created_at': datetime(2024, 6, 16),
        'place_guess': 'Portland, OR',
        'location': (45.5, -122.6),
        'quality_grade': 'research',
        'identifications_count': 3,
        'num_identification_agreements': 2,
        'positional_accuracy': 10,
        'sounds': [],
    }
    defaults.update(kwargs)
    return Observation(**defaults)


@pytest.fixture
def observation():
    return _make_obs()


# --- ObservationList ---


@pytest.fixture
def obs_list(qtbot):
    lst = ObservationList()
    qtbot.addWidget(lst)
    return lst


def _row_data(obs_list: ObservationList, row: int = 0, role=Qt.DisplayRole):
    model = obs_list.model()
    return model.data(model.index(row), role)


def test_obs_list__card_data(obs_list, observation):
    obs_list.set_items([observation])
    assert _row_data(obs_list) == 'Species: Danaus plexippus (Monarch Butterfly)'
    assert _row_data(obs_list, role=IdRole) == 100
    assert _row_data(obs_list, role=ObjectRole) is observation
    assert obs_list.model().card_height == 100

    counts_row, location_row = _row_data(obs_list, role=DetailRowsRole)
    assert ('fa5.calendar-alt', '2024-06-15') in counts_row
    assert ('mdi.chevron-triple-up', 'Research') in counts_row
    assert location_row == [('fa5s.map-marker', 'Portland, OR')]

    tooltip = _row_data(obs_list, role=Qt.ToolTipRole)
    assert 'Portland, OR' in tooltip
    assert 'Danaus plexippus' in tooltip
    assert '2024-06-15' in tooltip


@pytest.mark.parametrize(
    'kwargs, expected_title',
    [
        (
            {'taxon': Taxon(id=2, name='Fungus sp.', rank='genus', preferred_common_name=None)},
            'Genus: Fungus sp.',
        ),
        ({'taxon': None}, 'Unknown Taxon'),
    ],
    ids=['no_common_name', 'no_taxon'],
)
def test_obs_list__title(obs_list, kwargs, expected_title):
    obs_list.set_items([_make_obs(**kwargs)])
    assert _row_data(obs_list) == expected_title


@pytest.mark.parametrize(
    'kwargs, expected_icon',
    [
        ({'quality_grade': 'casual'}, 'mdi.chevron-up'),
        ({'quality_grade': 'needs_id'}, 'mdi.chevron-double-up'),
        ({'sounds': [{'id': 1}]}, 'ri.volume-up-fill'),
    ],
)
def test_obs_list__detail_icons(obs_list, kwargs, expected_icon):
    obs_list.set_items([_make_obs(**kwargs)])
    counts_row, _ = _row_data(obs_list, role=DetailRowsRole)
    assert expected_icon in [icon for icon, _ in counts_row]


def test_obs_list__add_or_move(obs_list):
    obs_list.set_items([_make_obs(id=5), _make_obs(id=6)])
    assert obs_list.add_or_move(_make_obs(id=7)) is True
    assert obs_list.add_or_move(_make_obs(id=6), idx=0) is False
    assert obs_list.model().ids == [6, 7, 5]
    assert obs_list.contains(7)


def test_obs_list__set_items__skips_none(obs_list):
    obs_list.set_items([_make_obs(id=1), None, _make_obs(id=2)])
    assert obs_list.model().ids == [1, 2]


def test_obs_list__on_select(qtbot, obs_list, observation):
    obs_list.resize(400, 300)
    obs_list.show()
    obs_list.set_items([observation])
    on_select = MagicMock()
    obs_list.on_select.connect(on_select)
    rect = obs_list.visualRect(obs_list.model().index(0))
    qtbot.mouseClick(obs_list.viewport(), Qt.LeftButton, pos=rect.center())
    on_select.assert_called_once_with(100)


# --- ObservationImageWindow ---


def test_obs_window__first_open_and_original(qtbot, mock_app):
    """Opening an observation photo shows a placeholder, and then the original once it's loaded"""
    photos = [
        Photo(id=i, url=f'https://static.inaturalist.org/photos/{i}/square.jpg') for i in (1, 2)
    ]
    obs = _make_obs(photos=photos)
    window = ObservationImageWindow()
    qtbot.addWidget(window)
    old_pixmap = QPixmap(30, 20)
    window.show_image(old_pixmap, Photo(id=99), 'old caption')

    window.display_observation_fullscreen(ObservationPhoto(observation=obs, idx=1))
    assert window.displayed_item is None
    assert window.image._pixmap is not old_pixmap

    original = QImage(40, 40, QImage.Format_RGB32)
    original.fill(0)
    mock_app._futures[-1].on_result.emit(original)
    assert window.displayed_item is photos[1]
    assert window.image._pixmap.size() == QSize(40, 40)

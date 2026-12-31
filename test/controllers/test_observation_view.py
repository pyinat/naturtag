"""Tests for ObservationInfoSection, ActivityCard, and related helpers."""

from datetime import datetime
from unittest.mock import patch

import pytest
from pyinaturalist import Comment, Identification, Photo, Taxon, User
from PySide6.QtCore import Qt

from naturtag.controllers.observation_view import (
    CommentCard,
    IdentificationCard,
    ObservationInfoSection,
    _format_location,
    _sort_id_comments,
    open_web_link,
)
from test.conftest import _make_obs

_USER = User(id=1, login='testuser')
_TAXON = Taxon(id=200, name='Danaus plexippus', rank='species')


def _make_identification(**kwargs) -> Identification:
    defaults = {
        'id': 10,
        'user': _USER,
        'taxon': _TAXON,
        'created_at': datetime(2024, 1, 1, 12, 0),
        'current': True,
    }
    defaults.update(kwargs)
    return Identification(**defaults)


def _make_comment(**kwargs) -> Comment:
    defaults = {
        'id': 20,
        'user': _USER,
        'body': 'Nice find!',
        'created_at': datetime(2024, 1, 2, 12, 0),
    }
    defaults.update(kwargs)
    return Comment(**defaults)


@pytest.fixture
def obs_info(qtbot, mock_app):
    with patch('naturtag.controllers.observation_view.set_pixmap_async'):
        widget = ObservationInfoSection()
        qtbot.addWidget(widget)
        yield widget


@pytest.mark.parametrize(
    'obs_kwargs, expected',
    [
        ({'location': (45.1234, -122.5678)}, '(45.1234, -122.5678)'),
        (
            {'location': (45.1234, -122.5678), 'geoprivacy': 'obscured'},
            '(45.1234, -122.5678) (obscured)',
        ),
        ({'location': None}, 'N/A'),
    ],
)
def test_format_location(obs_kwargs, expected):
    assert _format_location(_make_obs(**obs_kwargs)) == expected


def test_sort_id_comments__chronological():
    """Items are sorted by created_at regardless of type."""
    id1 = _make_identification(id=10, created_at=datetime(2024, 1, 1))
    comment = _make_comment(id=20, created_at=datetime(2024, 1, 3))
    id2 = _make_identification(id=11, created_at=datetime(2024, 1, 2))
    obs = _make_obs(identifications=[id1, id2], comments=[comment])

    result = _sort_id_comments(obs)

    assert result == [id1, id2, comment]


def test_sort_id_comments__empty():
    obs = _make_obs(identifications=[], comments=[])
    assert _sort_id_comments(obs) == []


def test_identification_card__content(qtbot, mock_app):
    """Header contains username, second label contains taxon link."""
    item = _make_identification(body='Agreed!')
    card = IdentificationCard(item)
    qtbot.addWidget(card)
    labels = [w.text() for w in card.content.widgets]

    assert any('testuser' in t for t in labels)
    assert any('Danaus plexippus' in t for t in labels)
    assert any('Agreed!' in t for t in labels)


def test_identification_card__no_body(qtbot, mock_app):
    """An identification with no body shows header and taxon label only."""
    item = _make_identification(body='')
    card = IdentificationCard(item)
    qtbot.addWidget(card)
    assert len(list(card.content.widgets)) == 2  # header + taxon


def test_identification_card__no_taxon(qtbot, mock_app):
    """An identification without a taxon shows header and body only."""
    item = _make_identification(taxon=None, body='test body')
    card = IdentificationCard(item)
    qtbot.addWidget(card)
    labels = [w.text() for w in card.content.widgets]
    assert len(labels) == 2  # header + body, no taxon label
    assert any('test body' in t for t in labels)


def test_identification_card__emits_taxon_id(qtbot, mock_app):
    """Activating the taxon link emits on_view_taxon_by_id with the taxon's id."""
    item = _make_identification()
    card = IdentificationCard(item)
    qtbot.addWidget(card)

    labels = list(card.content.widgets)
    taxon_label = labels[1]  # header is [0], taxon link is [1]

    with qtbot.waitSignal(card.on_view_taxon_by_id) as blocker:
        taxon_label.linkActivated.emit('#')

    assert blocker.args == [200]


def test_comment_card__content(qtbot, mock_app):
    """Header contains username, body label contains comment text."""
    item = _make_comment(body='Nice find!')
    card = CommentCard(item)
    qtbot.addWidget(card)
    labels = [w.text() for w in card.content.widgets]

    assert any('testuser' in t for t in labels)
    assert any('Nice find!' in t for t in labels)


def test_obs_info_load__same_id_is_noop(obs_info):
    """Calling load() with the same observation ID does not re-render."""
    obs = _make_obs(id=42)
    obs_info.load(obs)
    obs_info.group_box.setTitle('init')

    obs_info.load(obs)
    assert obs_info.group_box.title() == 'init'


def test_obs_info_load__populates_activity(obs_info):
    """load() creates one card per identification/comment in chronological order."""
    id1 = _make_identification()
    comment = _make_comment()
    obs = _make_obs(identifications=[id1], comments=[comment])

    obs_info.load(obs)
    cards = list(obs_info.id_comments_container.widgets)
    assert len(cards) == 2
    assert isinstance(cards[0], IdentificationCard)
    assert isinstance(cards[1], CommentCard)


def test_obs_info_load__clears_previous_activity(obs_info):
    """Loading a new observation replaces, not appends to, the activity cards."""
    obs_info.load(_make_obs(id=1, identifications=[_make_identification()], comments=[]))
    obs_info.load(_make_obs(id=2, identifications=[], comments=[_make_comment()]))

    cards = list(obs_info.id_comments_container.widgets)
    assert len(cards) == 1
    assert isinstance(cards[0], CommentCard)


def test_obs_info_on_view_taxon_by_id(qtbot, obs_info):
    """Activating an identification taxon link propagates on_view_taxon_by_id."""
    id1 = _make_identification()
    obs = _make_obs(identifications=[id1], comments=[])
    obs_info.load(obs)

    card = list(obs_info.id_comments_container.widgets)[0]
    taxon_label = list(card.content.widgets)[1]

    with qtbot.waitSignal(obs_info.on_view_taxon_by_id) as blocker:
        taxon_label.linkActivated.emit('#')

    assert blocker.args == [200]


def test_obs_info_load__title(obs_info):
    """Test that observations with taxon show the taxon's full name in title."""
    taxon = Taxon(id=200, name='Danaus plexippus', rank='species')
    obs = _make_obs(taxon=taxon)
    obs_info.load(obs)
    assert obs_info.group_box.title() == 'Danaus plexippus'
    assert obs_info.view_taxon_button.isEnabled() is True
    assert taxon.name in obs_info.view_taxon_button.toolTip()


def test_obs_info_load__no_taxon(obs_info):
    obs = _make_obs(taxon=None)
    obs_info.load(obs)
    assert obs_info.group_box.title() == 'unknown taxon'
    assert obs_info.view_taxon_button.isEnabled() is False


def test_obs_info_load__resets_history_observation(obs_info):
    """load() resets history_observation (not the nonexistent history_taxon)."""
    obs1 = _make_obs(id=1)
    obs2 = _make_obs(id=2)
    obs_info.load(obs1)
    obs_info.load(obs2)

    assert obs_info.history_observation is None
    assert not hasattr(obs_info, 'history_taxon')


def test_obs_info_load__thumbnail_group(obs_info, mock_app):
    """Loading a new observation drops queued thumbnail requests for the previous one, and
    requests new thumbnails in this section's own group
    """
    photos = [
        Photo(id=i, url=f'https://static.inaturalist.org/photos/{i}/square.jpg') for i in range(3)
    ]
    with patch('naturtag.controllers.observation_view.set_pixmap_async') as mock_set_pixmap:
        obs_info.load(_make_obs(id=1, photos=photos))

    mock_app.threadpool.cancel.assert_called_once_with(obs_info.thumbnail_group)
    thumbnail_groups = [
        c.kwargs.get('group')
        for c in mock_set_pixmap.call_args_list
        if c.kwargs.get('size') == 'thumbnail'
    ]
    assert thumbnail_groups == [obs_info.thumbnail_group] * 2


def test_activity_card__username_escaped(qtbot, mock_app):
    item = _make_comment(user=User(id=2, login='<b>user</b>'))
    card = CommentCard(item)
    qtbot.addWidget(card)
    header = list(card.content.widgets)[0]
    assert '&lt;b&gt;user&lt;/b&gt;' in header.text()


def test_activity_card__plain_text_body(qtbot, mock_app):
    """A plain text comment keeps its newlines"""
    card = CommentCard(_make_comment(body='Line 1\nLine 2'))
    qtbot.addWidget(card)
    body = list(card.content.widgets)[-1]
    assert body.text() == 'Line 1\nLine 2'
    assert body.textFormat() == Qt.AutoText
    assert not body.openExternalLinks()


@pytest.mark.parametrize(
    'url, expect_opened',
    [
        ('https://www.inaturalist.org/observations/1', True),
        ('http://example.com/page?q=1', True),
        (' HTTPS://example.com ', True),
        ('https://', False),
        ('http:///path', False),
        ('http://[invalid', False),
        ('/observations/1', False),
        ('page.html', False),
        ('#', False),
        ('file:///etc/passwd', False),
        ('javascript:alert(1)', False),
        ('naturtag://taxa/1', False),
    ],
)
def test_open_web_link(url, expect_opened):
    with patch('naturtag.controllers.observation_view.webbrowser.open') as mock_open:
        assert open_web_link(url) is expect_opened
    assert mock_open.call_count == int(expect_opened)


@pytest.mark.parametrize(
    'url, expect_opened',
    [('https://example.com', True), ('file:///etc/passwd', False)],
)
def test_comment_card__body_links(qtbot, mock_app, url, expect_opened):
    card = CommentCard(_make_comment(body=f'<a href="{url}">link</a>'))
    qtbot.addWidget(card)
    body = list(card.content.widgets)[-1]

    with patch('naturtag.controllers.observation_view.webbrowser.open') as mock_open:
        body.linkActivated.emit(url)

    assert mock_open.call_count == int(expect_opened)


def test_identification_card__taxon_link_is_internal(qtbot, mock_app):
    """The taxon link navigates within the app, and doesn't open a browser"""
    card = IdentificationCard(_make_identification())
    qtbot.addWidget(card)
    taxon_label = list(card.content.widgets)[1]

    with (
        patch('naturtag.controllers.observation_view.webbrowser.open') as mock_open,
        qtbot.waitSignal(card.on_view_taxon_by_id),
    ):
        taxon_label.linkActivated.emit('#')
    mock_open.assert_not_called()


def test_load__details_escaped(obs_info):
    obs = _make_obs(place_guess='<i>Somewhere</i>', tags=['<tag>'])
    obs_info.load(obs)
    labels = [*obs_info.details.grid.widgets, *obs_info.details_right.grid.widgets]
    texts = [label.text() for label in labels]
    assert any('&lt;i&gt;Somewhere&lt;/i&gt;' in t for t in texts)
    assert any('&lt;tag&gt;' in t for t in texts)

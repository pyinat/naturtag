"""Tests for InfoCardModel, InfoCardDelegate, and InfoCardList"""

from unittest.mock import MagicMock, patch

import pytest
import shiboken6
from attr import define
from pyinaturalist import Observation, Taxon
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import QStyleOptionViewItem
from pytestqt.qtbot import QtBot

from naturtag.widgets.images import _cache_pixmap
from naturtag.widgets.item_views import (
    DetailRowsRole,
    IdRole,
    InfoCardList,
    InfoCardModel,
    ObjectRole,
    SubtitleRole,
    TitleRole,
)
from naturtag.widgets.observation_images import ObservationList
from naturtag.widgets.taxon_images import TaxonList
from test.conftest import _make_obs, _make_taxon


@define
class Item:
    id: int
    name: str = 'item'

    @property
    def url(self) -> str:
        return f'https://example.com/{self.id}.jpg'


class ItemModel(InfoCardModel):
    card_height = 80

    def title(self, item: Item) -> str:
        return f'<b>{item.name}</b> &amp; {item.id}'

    def subtitle(self, item: Item) -> str:
        return 'subtitle'

    def detail_rows(self, item: Item):
        return [[('fa5s.user', str(item.id))]]

    def tooltip(self, item: Item) -> str:
        return f'tooltip {item.id}'

    def thumbnail_url(self, item: Item) -> str:
        return item.url


@pytest.fixture
def mock_fetch():
    with patch('naturtag.widgets.item_views.fetch_image_async') as mock:
        yield mock


@pytest.fixture
def card_list(qtbot, mock_app):
    view = InfoCardList(ItemModel())
    view.resize(400, 300)
    qtbot.addWidget(view)
    view.show()
    return view


def _image() -> QImage:
    image = QImage(40, 40, QImage.Format_RGB32)
    image.fill(Qt.darkGreen)
    return image


def _decoration(model: InfoCardModel, row: int = 0):
    return model.data(model.index(row), Qt.DecorationRole)


def test_model__consistency(qtmodeltester, mock_app, mock_fetch):
    model = ItemModel()
    model.set_items([Item(1), Item(2), Item(3)])
    qtmodeltester.check(model)
    model.add_or_move(Item(4), 1)
    model.add_or_move(Item(1), 3)
    model.add_or_move(Item(3), 0)
    qtmodeltester.check(model)
    model.clear()
    qtmodeltester.check(model)


def test_model__data(mock_app, mock_fetch):
    model = ItemModel()
    item = Item(1, 'name')
    model.set_items([item])
    index = model.index(0)

    assert index.data(Qt.DisplayRole) == 'name & 1'
    assert index.data(TitleRole).text() == '<b>name</b> &amp; 1'
    assert index.data(SubtitleRole) == 'subtitle'
    assert index.data(DetailRowsRole) == [[('fa5s.user', '1')]]
    assert index.data(Qt.ToolTipRole) == 'tooltip 1'
    assert index.data(IdRole) == 1
    assert index.data(ObjectRole) is item


def test_model__set_items__skips_none_and_duplicates(mock_app, mock_fetch):
    model = ItemModel()
    model.set_items([Item(1), None, Item(2), Item(1)])
    assert model.ids == [1, 2]


@pytest.mark.parametrize(
    'item_id, idx, expected_added, expected_ids',
    [
        (4, 0, True, [4, 1, 2, 3]),
        (4, 10, True, [1, 2, 3, 4]),
        (3, 0, False, [3, 1, 2]),
        (1, 2, False, [2, 3, 1]),
        (1, 10, False, [2, 3, 1]),
        (2, 1, False, [1, 2, 3]),
    ],
    ids=['add_first', 'add_last', 'move_first', 'move_last', 'move_past_end', 'same_position'],
)
def test_model__add_or_move(mock_app, mock_fetch, item_id, idx, expected_added, expected_ids):
    model = ItemModel()
    model.set_items([Item(1), Item(2), Item(3)])
    assert model.add_or_move(Item(item_id), idx) is expected_added
    assert model.ids == expected_ids
    assert model.contains(item_id)
    assert not model.contains(99)


def test_thumbnail__requested_once_per_row(mock_app, mock_fetch):
    """A thumbnail is requested when a row is first painted, and not again while it's loading"""
    model = ItemModel()
    model.set_items([Item(1), Item(2)])

    assert _decoration(model, 0) is None
    assert _decoration(model, 0) is None
    assert _decoration(model, 1) is None

    assert [c.kwargs['url'] for c in mock_fetch.call_args_list] == [Item(1).url, Item(2).url]
    assert {c.kwargs['group'] for c in mock_fetch.call_args_list} == {model.group}


def test_thumbnail__result(qtbot, mock_app, mock_fetch):
    model = ItemModel()
    model.set_items([Item(1)])
    _decoration(model)
    on_image = mock_fetch.call_args.args[0]

    with qtbot.waitSignal(model.dataChanged) as blocker:
        on_image(_image())

    assert blocker.args[0].row() == 0
    assert blocker.args[2] == [Qt.DecorationRole]
    assert isinstance(_decoration(model), QPixmap)
    assert mock_fetch.call_count == 1


def test_thumbnail__cache_hit(mock_app, mock_fetch):
    """A cached thumbnail is returned immediately, without a request or a reentrant
    dataChanged signal
    """
    _cache_pixmap(QPixmap.fromImage(_image()), url=Item(1).url)
    model = ItemModel()
    model.set_items([Item(1)])
    on_data_changed = MagicMock()
    model.dataChanged.connect(on_data_changed)

    assert isinstance(_decoration(model), QPixmap)
    mock_fetch.assert_not_called()
    on_data_changed.assert_not_called()


def test_thumbnail__result_after_move(mock_app, mock_fetch):
    """A thumbnail result is applied to its item's current row, if it has moved"""
    model = ItemModel()
    model.set_items([Item(1), Item(2)])
    _decoration(model, 0)
    on_image = mock_fetch.call_args.args[0]
    model.add_or_move(Item(1), 1)
    on_data_changed = MagicMock()
    model.dataChanged.connect(on_data_changed)

    on_image(_image())

    assert on_data_changed.call_args.args[0].row() == 1
    assert isinstance(_decoration(model, 1), QPixmap)


def test_thumbnail__stale_after_set_items(mock_app, mock_fetch):
    """Results requested before the rows were replaced don't notify views, but are still added
    to the shared image cache
    """
    model = ItemModel()
    model.set_items([Item(1)])
    _decoration(model)
    stale_on_image = mock_fetch.call_args.args[0]
    is_current = mock_fetch.call_args.kwargs['is_current']
    assert is_current()
    model.set_items([Item(1)])
    assert not is_current()
    mock_app.threadpool.cancel.assert_called_with(model.group)
    on_data_changed = MagicMock()
    model.dataChanged.connect(on_data_changed)

    stale_on_image(_image())

    on_data_changed.assert_not_called()
    assert isinstance(_decoration(model), QPixmap)
    assert mock_fetch.call_count == 1


def test_thumbnail__result_after_view_deleted(qtbot, mock_app, mock_fetch):
    """A result that arrives after its list (and model) was deleted is ignored"""
    view = InfoCardList(ItemModel())
    view.set_items([Item(1)])
    _decoration(view.model())
    on_image = mock_fetch.call_args.args[0]
    model = view.model()

    shiboken6.delete(view)
    assert not shiboken6.isValid(model)
    on_image(_image())


def test_paint(card_list, mock_fetch):
    """Cards paint with and without thumbnails"""
    card_list.set_items([Item(1, 'first'), Item(2, 'second')])
    assert not card_list.grab().isNull()
    mock_fetch.call_args_list[0].args[0](_image())
    assert not card_list.grab().isNull()
    assert card_list.sizeHintForRow(0) == 80


@pytest.mark.parametrize(
    'item, width, expected',
    [
        (_make_taxon(), 240, ['50K']),
        (_make_taxon(name='A very long scientific name that needs multiple lines'), 240, ['50K']),
        (_make_obs(), 380, ['Research', 'Portland, OR']),
    ],
    ids=['taxon', 'long-taxon', 'observation'],
)
def test_narrow_card_details_fit(
    qtbot: QtBot, item: Taxon | Observation, width: int, expected: list[str]
) -> None:
    """Wrapped titles and long rows must leave the full detail labels inside the card."""
    bounds: dict[str, QRectF] = {}

    class TextPainter(QPainter):
        def drawText(self, point: QPointF, text: str) -> None:
            bounds[text] = QRectF(self.fontMetrics().boundingRect(text)).translated(point)
            super().drawText(point, text)

    view = TaxonList(MagicMock(observed={})) if isinstance(item, Taxon) else ObservationList()
    qtbot.addWidget(view)
    view.set_items([item])
    image = QImage(width, view.model().card_height, QImage.Format_RGB32)
    option = QStyleOptionViewItem()
    option.initFrom(view)
    option.font.setPixelSize(12)
    option.rect = image.rect()
    with TextPainter(image) as painter:
        view.itemDelegate().paint(painter, option, view.model().index(0))

    for text in expected:
        assert QRectF(option.rect).contains(bounds[text])


def test_on_select__click(qtbot, card_list):
    card_list.set_items([Item(1), Item(2)])
    on_select = MagicMock()
    card_list.on_select.connect(on_select)

    rect = card_list.visualRect(card_list.model().index(1))
    qtbot.mouseClick(card_list.viewport(), Qt.LeftButton, pos=rect.center())

    on_select.assert_called_once_with(2)


@pytest.mark.parametrize('key', [Qt.Key_Return, Qt.Key_Enter])
def test_on_select__enter(qtbot, card_list, key):
    card_list.set_items([Item(1), Item(2)])
    card_list.setCurrentIndex(card_list.model().index(1))
    on_select = MagicMock()
    card_list.on_select.connect(on_select)

    qtbot.keyClick(card_list, key)

    on_select.assert_called_once_with(2)

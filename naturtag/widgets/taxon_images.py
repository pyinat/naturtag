"""Image widgets specifically for taxon photos"""

import html
import re
from logging import getLogger
from string import capwords
from typing import TYPE_CHECKING, Optional

from pyinaturalist import Photo, Taxon
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QWidget

from naturtag.widgets.images import HoverPhoto, RemoteImageWindow, format_int
from naturtag.widgets.item_views import DetailRow, InfoCardList, InfoCardModel

if TYPE_CHECKING:
    from naturtag.storage import AppState

ATTRIBUTION_STRIP_PATTERN = re.compile(r',?\s+uploaded by.*')

logger = getLogger(__name__)


class TaxonPhoto(HoverPhoto):
    """A photo with a taxon reference and hover effect"""

    def __init__(self, taxon: Optional[Taxon] = None, **kwargs):
        super().__init__(**kwargs)
        self.taxon = taxon


class TaxonListModel(InfoCardModel):
    """List model for taxon cards: name, common name, rank, and observation counts"""

    card_height = 90

    def __init__(self, user_taxa: 'AppState', parent: Optional[QObject] = None):
        super().__init__(parent)
        self.user_taxa = user_taxa

    def item_id(self, item: Taxon) -> int:
        return item.id

    def title(self, item: Taxon) -> str:
        return f'{html.escape(item.rank.title())}: <i>{html.escape(item.name)}</i>'

    def subtitle(self, item: Taxon) -> str:
        return capwords(str(item.preferred_common_name)) if item.preferred_common_name else ''

    def detail_rows(self, item: Taxon) -> list[DetailRow]:
        row = [('fa6s.binoculars', format_int(item.observations_count or 0))]
        if item.complete_species_count:
            row.append(('mdi.leaf', format_int(item.complete_species_count)))
        if user_observations_count := self.user_taxa.observed.get(item.id, 0):
            row.append(('fa5s.user', format_int(user_observations_count)))
        return [row]

    def thumbnail_url(self, item: Taxon) -> Optional[str]:
        return item.default_photo.thumbnail_url if item.default_photo else None


class TaxonList(InfoCardList):
    """A scrollable list of taxon cards"""

    def __init__(self, user_taxa: 'AppState', parent: Optional[QWidget] = None):
        super().__init__(TaxonListModel(user_taxa), parent)


class TaxonImageWindow(RemoteImageWindow):
    """Display taxon images in fullscreen as a separate window.
    Uses URLs instead of local file paths.
    """

    def __init__(self):
        super().__init__()
        self.taxon: Taxon = None

    def display_taxon_fullscreen(self, taxon_photo: TaxonPhoto):
        """Open window to a selected taxon image, and save other image URLs for navigation"""
        idx = taxon_photo.idx
        taxon = taxon_photo.taxon
        if not taxon:
            return

        self.taxon = taxon
        self.photos = taxon.taxon_photos
        self.image_paths = [photo.original_url for photo in self.photos]
        self.open_photo(taxon.taxon_photos[idx] if taxon.taxon_photos else taxon.default_photo)

    def photo_caption(self, photo: Photo) -> str:
        attribution = (
            ATTRIBUTION_STRIP_PATTERN.sub('', photo.attribution or '')
            .replace('(c)', '©')
            .replace('CC ', 'CC-')
        )
        return f'{self.taxon.full_name}\n{attribution}'

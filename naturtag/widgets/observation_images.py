"""Image widgets specifically for observation photos"""

import html
from logging import getLogger
from string import capwords
from typing import Optional

from pyinaturalist import Observation, Photo
from PySide6.QtWidgets import QWidget

from naturtag.widgets.images import HoverPhoto, RemoteImageWindow, format_int
from naturtag.widgets.item_views import DetailRow, InfoCardList, InfoCardModel

logger = getLogger(__name__)

GEOPRIVACY_ICONS = {
    'open': 'mdi.map-marker-check',
    'obscured': 'mdi.map-marker-question',
    'private': 'mdi.map-marker-remove-variant',
}
QUALITY_GRADE_ICONS = {
    'casual': 'mdi.chevron-up',
    'needs_id': 'mdi.chevron-double-up',
    'research': 'mdi.chevron-triple-up',
}


class ObservationPhoto(HoverPhoto):
    """A photo with an observation reference and hover effect"""

    def __init__(self, observation: Optional[Observation] = None, **kwargs):
        super().__init__(**kwargs)
        self.observation = observation


class ObservationListModel(InfoCardModel):
    """List model for observation cards: taxon, date, location, IDs, photos, and quality grade"""

    card_height = 100

    def item_id(self, item: Observation) -> int:
        return item.id

    def title(self, item: Observation) -> str:
        if not (taxon := item.taxon):
            return 'Unknown Taxon'
        common_name = (
            f' ({html.escape(capwords(str(taxon.preferred_common_name)))})'
            if taxon.preferred_common_name
            else ''
        )
        return f'{html.escape(taxon.rank.title())}: <i>{html.escape(taxon.name)}</i>{common_name}'

    def detail_rows(self, item: Observation) -> list[DetailRow]:
        date_str = item.observed_on.strftime('%Y-%m-%d') if item.observed_on else 'unknown date'
        num_photos = len(item.photos)
        counts_row = [
            ('fa5.calendar-alt', date_str),
            ('mdi.marker-check', format_int(item.identifications_count or 0)),
            ('fa5s.comment', format_int(len(item.comments or []))),
            ('fa5.images' if num_photos > 1 else 'fa5.image', format_int(num_photos)),
        ]
        if item.sounds:
            counts_row.append(('ri.volume-up-fill', format_int(len(item.sounds))))
        counts_row.append(
            (
                QUALITY_GRADE_ICONS.get(item.quality_grade, 'mdi.chevron-up'),
                item.quality_grade.replace('_', ' ').title(),
            )
        )
        location_str = item.place_guess or (
            str(item.location) if item.location else 'Unknown Location'
        )
        return [counts_row, [('fa5s.map-marker', location_str)]]

    def tooltip(self, item: Observation) -> str:
        """More verbose details"""
        tooltip_lines = [
            f'Observed on: {item.observed_on}',
            f'Submitted on: {item.created_at}',
            f'Taxon: {item.taxon.full_name if item.taxon else "unknown taxon"}',
            f'Location: {item.place_guess}',
            f'Coordinates: {item.location if item.location else "None"}',
            f'Positional accuracy: {item.positional_accuracy or 0}m',
            f'Identifications: {item.identifications_count or 0} '
            f'({item.num_identification_agreements or 0} agree)',
            f'Photos: {len(item.photos)}',
            f'Sounds: {len(item.sounds)}',
            f'Quality grade: {item.quality_grade}',
        ]
        return '\n'.join(tooltip_lines)

    def thumbnail_url(self, item: Observation) -> Optional[str]:
        return item.default_photo.thumbnail_url if item.default_photo else None


class ObservationList(InfoCardList):
    """A scrollable list of observation cards"""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(ObservationListModel(), parent)


class ObservationImageWindow(RemoteImageWindow):
    """Display observation images in fullscreen as a separate window.
    Uses URLs instead of local file paths.
    """

    def __init__(self):
        super().__init__()
        self.observation: Observation = None

    def display_observation_fullscreen(self, observation_photo: ObservationPhoto):
        """Open window to a selected observation image, and save other image URLs for navigation"""
        idx = observation_photo.idx
        obs = observation_photo.observation
        if not obs:
            return

        self.observation = obs
        self.photos = obs.photos
        self.image_paths = [photo.original_url for photo in self.photos]
        self.open_photo(obs.photos[idx] if obs.photos else Photo())  # TODO

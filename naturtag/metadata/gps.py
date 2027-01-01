"""Utilities for converting GPS coordinates to/from EXIF and XMP image metadata"""

import re
from collections.abc import Mapping
from decimal import Decimal
from typing import Optional

from pyinaturalist.constants import Coordinates


def convert_exif_coords(metadata: dict) -> Optional[Coordinates]:
    """Translate Exif.GPSInfo into decimal degrees, if available"""
    try:
        return _validate_coords(
            _get_exif_coord(
                metadata['Exif.GPSInfo.GPSLatitude'],
                metadata.get('Exif.GPSInfo.GPSLatitudeRef', 'N'),
            ),
            _get_exif_coord(
                metadata['Exif.GPSInfo.GPSLongitude'],
                metadata.get('Exif.GPSInfo.GPSLongitudeRef', 'E'),
            ),
        )
    except IndexError, KeyError, TypeError, ValueError, ZeroDivisionError:
        return None


def convert_xmp_coords(metadata: Mapping) -> Optional[Coordinates]:
    """Translate Xmp.exif.GPS into decimal degrees, if available"""
    try:
        return _validate_coords(
            _get_xmp_coord(metadata['Xmp.exif.GPSLatitude']),
            _get_xmp_coord(metadata['Xmp.exif.GPSLongitude']),
        )
    except KeyError, TypeError, ValueError:
        return None


def convert_dwc_coords(metadata: dict) -> Optional[Coordinates]:
    """Get coordinates from XMP-formatted DwC, if available"""
    try:
        return _validate_coords(
            float(metadata['Xmp.dwc.decimalLatitude']),
            float(metadata['Xmp.dwc.decimalLongitude']),
        )
    except KeyError, TypeError, ValueError:
        return None


def _validate_coords(latitude: float, longitude: float) -> Coordinates | None:
    if -90 <= latitude <= 90 and -180 <= longitude <= 180:
        return latitude, longitude
    return None


def to_exif_coords(coords: Coordinates, accuracy: Optional[int] = None) -> dict[str, str]:
    """Convert decimal degrees to Exif.GPSInfo coordinates (DMS)"""
    metadata = {}

    degrees, minutes, seconds = _decimal_to_dms(coords[0])
    seconds = int(seconds * 10000)
    metadata['Exif.GPSInfo.GPSLatitudeRef'] = 'S' if coords[0] < 0 else 'N'
    metadata['Exif.GPSInfo.GPSLatitude'] = f'{degrees}/1 {minutes}/1 {seconds}/10000'

    degrees, minutes, seconds = _decimal_to_dms(coords[1])
    seconds = int(seconds * 10000)
    metadata['Exif.GPSInfo.GPSLongitudeRef'] = 'W' if coords[1] < 0 else 'E'
    metadata['Exif.GPSInfo.GPSLongitude'] = f'{degrees}/1 {minutes}/1 {seconds}/10000'

    if accuracy is not None:
        metadata['Exif.GPSInfo.GPSHPositioningError'] = f'{accuracy}/1'
    return metadata


def to_xmp_coords(coords: Coordinates, accuracy: Optional[int] = None) -> dict[str, str]:
    """Convert decimal degrees to XMP-formatted GPS coordinates (DDM)"""
    latitude, longitude = coords
    metadata = {
        'Xmp.exif.GPSLatitude': _format_xmp_coord(latitude, 'S' if latitude < 0 else 'N'),
        'Xmp.exif.GPSLongitude': _format_xmp_coord(longitude, 'W' if longitude < 0 else 'E'),
    }

    if accuracy is not None:
        metadata['Xmp.exif.GPSHPositioningError'] = f'{accuracy}/1'
    return metadata


def _format_xmp_coord(dd: float, direction: str) -> str:
    """Write decimal minutes in fixed-point notation without rounding small values to zero."""
    degrees, minutes = divmod(abs(dd) * 60, 60)
    return f'{int(degrees)},{Decimal(str(minutes)):f}{direction}'


def _decimal_to_dms(dd: float) -> tuple[int, int, float]:
    """Convert decimal degrees to (degrees, minutes, seconds)"""
    degrees, minutes = divmod(abs(dd) * 60, 60)
    minutes, seconds = divmod(minutes * 60, 60)
    return int(degrees), int(minutes), seconds


def _dms_to_decimal(degrees: float, minutes: float, seconds: float, direction: str) -> float:
    """Convert (degrees, minutes, seconds) to decimal degrees"""
    dd = degrees + (minutes / 60) + (seconds / 3600)
    return dd * (-1 if direction in ['S', 'W'] else 1)


def _ddm_to_decimal(degrees: float, minutes: float, direction: str) -> float:
    """Convert (degrees, decimal minutes) to decimal degrees"""
    dd = degrees + (minutes / 60)
    return dd * (-1 if direction in ['S', 'W'] else 1)


def _get_exif_coord(value: str, direction: str) -> float:
    """Translate a value from Exif.GPSInfo into decimal degrees.
    Example: '41/1 32/1 251889/10000'
    """
    tokens = [int(n) for n in re.split(r'[/\s]', value)]
    dms = (tokens[0] / tokens[1], tokens[2] / tokens[3], tokens[4] / tokens[5])
    return _dms_to_decimal(*dms, direction)


def _get_xmp_coord(value: str) -> float:
    """Translate a value from XMP-formatted EXIF GPSInfo into decimal degrees.
    Examples: '41,37.10N' (DDM) or '41,37,6N' (DMS)
    """
    # Existing XMP may contain small decimal minutes in scientific notation.
    if match := re.fullmatch(r'(\d+),(\d+(?:\.\d+)?(?:[eE]-\d+)?)([NSEW])', value):
        degrees, minutes, direction = match.groups()
        return _ddm_to_decimal(float(degrees), float(minutes), direction)
    if match := re.fullmatch(r'(\d+),(\d+),(\d+(?:\.\d+)?)([NSEW])', value):
        degrees, minutes, seconds, direction = match.groups()
        return _dms_to_decimal(float(degrees), float(minutes), float(seconds), direction)
    raise ValueError(f'Invalid XMP GPS coordinate: {value}')

import pytest

from naturtag.metadata.gps import (
    convert_dwc_coords,
    convert_exif_coords,
    convert_xmp_coords,
    to_exif_coords,
    to_xmp_coords,
)

DECIMAL_DEGREES = (37.76939, -122.48619)


def test_convert_dwc_coords():
    metadata = {
        'Xmp.dwc.decimalLatitude': '37.76939',
        'Xmp.dwc.decimalLongitude': '-122.48619',
    }
    assert convert_dwc_coords(metadata) == DECIMAL_DEGREES


def test_convert_exif_coords():
    metadata = {
        'Exif.GPSInfo.GPSLatitude': '37/1 46/1 98399/10000',
        'Exif.GPSInfo.GPSLatitudeRef': 'N',
        'Exif.GPSInfo.GPSLongitude': '122/1 29/1 103199/10000',
        'Exif.GPSInfo.GPSLongitudeRef': 'W',
    }
    assert _approx_equals(convert_exif_coords(metadata), DECIMAL_DEGREES)


def _approx_equals(coords_1, coords_2, epsilon=0.00001):
    return abs(coords_1[0] - coords_2[0]) < epsilon and abs(coords_1[1] - coords_2[1]) < epsilon


@pytest.mark.parametrize(
    'convert_func, metadata, expected',
    [
        (
            convert_exif_coords,
            {
                'Exif.GPSInfo.GPSLatitude': '37/1 46/1 98399/10000',
                'Exif.GPSInfo.GPSLatitudeRef': 'S',
                'Exif.GPSInfo.GPSLongitude': '122/1 29/1 103199/10000',
                'Exif.GPSInfo.GPSLongitudeRef': 'E',
            },
            (-37.76939, 122.48619),
        ),
        (
            convert_xmp_coords,
            {
                'Xmp.exif.GPSLatitude': '37,46.1639999N',
                'Xmp.exif.GPSLongitude': '122,29.1719999W',
            },
            DECIMAL_DEGREES,
        ),
        (
            convert_xmp_coords,
            {
                'Xmp.exif.GPSLatitude': '37,46.1639999S',
                'Xmp.exif.GPSLongitude': '122,29.1719999E',
            },
            (-37.76939, 122.48619),
        ),
    ],
)
def test_convert_coords__directions(convert_func, metadata, expected):
    assert _approx_equals(convert_func(metadata), expected)


def test_convert_coords__invalid():
    assert convert_dwc_coords({'Xmp.dwc.decimalLatitude': 'asdf'}) is None
    assert convert_exif_coords({'Exif.GPSInfo.GPSLatitude': 'asdf'}) is None
    assert convert_xmp_coords({'Xmp.exif.GPSLatitude': 'asdf'}) is None


@pytest.mark.parametrize(
    'latitude, longitude, expected',
    [
        ('41,32,15N', '93,39,25W', (41.5375, -93.65694444)),
        ('41,32,15.5S', '93,39,25.5E', (-41.53763889, 93.65708333)),
        ('41,32.25S', '93,39.5E', (-41.5375, 93.65833333)),
        ('90,0N', '180,0W', (90, -180)),
        ('90,0,1N', '93,0W', None),
        ('41,0N', '180,0.1W', None),
        ('41,32,15Nextra', '93,39,25W', None),
        ('41,32.25N', '93,39.5', None),
        ('invalid', '93,39.5E', None),
    ],
)
def test_convert_xmp_coords(
    latitude: str, longitude: str, expected: tuple[float, float] | None
) -> None:
    coords = convert_xmp_coords(
        {'Xmp.exif.GPSLatitude': latitude, 'Xmp.exif.GPSLongitude': longitude}
    )
    if expected is None:
        assert coords is None
    else:
        assert coords == pytest.approx(expected)


@pytest.mark.parametrize(
    'latitude, longitude, expected',
    [
        ('90/1 0/1 0/1', '180/1 0/1 0/1', (90, 180)),
        ('90/1 0/1 1/1', '93/1 0/1 0/1', None),
        ('41/1 0/1 0/1', '181/1 0/1 0/1', None),
        ('41/1 0/0 0/1', '93/1 0/1 0/1', None),
        ('41/1 0/1 0/1', '93/1 0/1 0/0', None),
    ],
)
def test_convert_exif_coords__missing_refs(
    latitude: str, longitude: str, expected: tuple[float, float] | None
) -> None:
    metadata = {'Exif.GPSInfo.GPSLatitude': latitude, 'Exif.GPSInfo.GPSLongitude': longitude}
    assert convert_exif_coords(metadata) == expected


@pytest.mark.parametrize('latitude, longitude', [('-90.01', '0'), ('0', '180.01')])
def test_convert_dwc_coords__out_of_range(latitude: str, longitude: str) -> None:
    metadata = {'Xmp.dwc.decimalLatitude': latitude, 'Xmp.dwc.decimalLongitude': longitude}
    assert convert_dwc_coords(metadata) is None


def test_to_exif_coords():
    assert to_exif_coords(DECIMAL_DEGREES, 50) == {
        'Exif.GPSInfo.GPSLatitude': '37/1 46/1 98039/10000',
        'Exif.GPSInfo.GPSLatitudeRef': 'N',
        'Exif.GPSInfo.GPSLongitude': '122/1 29/1 102839/10000',
        'Exif.GPSInfo.GPSLongitudeRef': 'W',  # negative longitude = West
        'Exif.GPSInfo.GPSHPositioningError': '50/1',
    }


def test_to_xmp_coords():
    assert to_xmp_coords(DECIMAL_DEGREES, 50) == {
        'Xmp.exif.GPSLatitude': '37,46.16339999999991N',
        'Xmp.exif.GPSLongitude': '122,29.171399999999267W',  # negative longitude = West
        'Xmp.exif.GPSHPositioningError': '50/1',
    }


def test_to_xmp_coords__near_whole_degrees() -> None:
    coords = (41.000001, -93.000001)
    xmp = to_xmp_coords(coords)
    assert 'e' not in xmp['Xmp.exif.GPSLatitude'].lower()
    assert 'e' not in xmp['Xmp.exif.GPSLongitude'].lower()
    assert convert_xmp_coords(xmp) == pytest.approx(coords, abs=1e-12)

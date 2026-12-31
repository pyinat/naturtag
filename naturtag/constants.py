# ruff: noqa: F401
from enum import IntEnum
from pathlib import Path
from typing import Literal, Optional, Union

from platformdirs import user_data_dir
from pyinaturalist.constants import ICONIC_TAXA, RANKS, Dimensions, IntOrStr

# Packaged asset directories
PKG_DIR = Path(__file__).parent
ROOT_DIR = PKG_DIR.parent
ASSETS_DIR = PKG_DIR / 'assets'
if not ASSETS_DIR.exists():
    ASSETS_DIR = ROOT_DIR / 'assets'
DATA_DIR = ASSETS_DIR / 'data'
ICONS_DIR = ASSETS_DIR / 'icons'

# Packaged asset files
CLI_COMPLETE_DIR = ASSETS_DIR / 'autocomplete'
PACKAGED_TAXON_DB = DATA_DIR / 'taxonomy.tar.gz'
LOCALES_PATH = DATA_DIR / 'locales.json'
APP_ICON = ICONS_DIR / 'logo.ico'
APP_LOGO = ICONS_DIR / 'logo.png'
SPINNER = ICONS_DIR / 'spinner_250px.svg'

# Local settings & data paths
APP_DIR = Path(user_data_dir()) / 'Naturtag'
DB_PATH = APP_DIR / 'naturtag.db'
IMAGE_CACHE = APP_DIR / 'images.db'
CONFIG_PATH = APP_DIR / 'settings.yml'


class Priority(IntEnum):
    """Queue priority for thread pool tasks. Tasks with a higher priority are started first."""

    LOW = 0
    NORMAL = 1
    HIGH = 2


#: Thread pool to run a task on; see :py:class:`.ThreadPool`
PoolName = Literal['main', 'network', 'background']


# Project info
DOCS_URL = 'https://naturtag.readthedocs.io/en/stable/app.html'
REPO_URL = 'https://github.com/pyinat/naturtag'
RELEASES_API_URL = 'https://api.github.com/repos/pyinat/naturtag/releases/latest'
TAXON_DB_URL = f'{REPO_URL}/raw/main/assets/data/taxonomy.tar.gz'
BUG_REPORT_URL = f'{REPO_URL}/issues/new?template=bug_report.md'

# Thumnbnail settings
IMAGE_FILETYPES = ['*.jpg', '*.jpeg', '*.png', '*.gif', '*.webp']
RAW_FILETYPES = [
    '*.orf',
    '*.cr2',
    '*.nrw',
    '*.nef',
    '*.dng',
    '*.raw',
    '*.srf',
    '*.sr2',
    '*.arw',
    '*.cr3',
    '*.raf',
    '*.rw2',
    '*.pef',
    '*.erf',
    '*.x3f',
]
ALL_IMAGE_FILETYPES = IMAGE_FILETYPES + RAW_FILETYPES
PHOTO_SIZES = ['square', 'small', 'medium', 'large', 'original']
SIZE_ICON_SM = (22, 22)
SIZE_ICON = (32, 32)
SIZE_SM = (75, 75)
SIZE_DEFAULT = (250, 250)
SIZE_LG = (500, 500)
N_DISPLAY_TAXON_THUMBNAILS = 10

DEFAULT_DISPLAY_PAGE_SIZE = 50
PAGE_CACHE_MAX = 20

# Relevant groups of image metadata tags
EXIF_HIDE_PREFIXES = [
    'Exif.Image.PrintImageMatching',
    'Exif.MakerNote',
    'Exif.Olympus2.CameraID',
    'Exif.OlympusCs.0x',
    'Exif.OlympusCs.AFAreas',
    'Exif.OlympusFi.0x',
    'Exif.OlympusFi.ImageStabilization',
    'Exif.OlympusFi.SceneDetectData',
    'Exif.OlympusIp.0x',
    'Exif.OlympusIp.FaceDetectArea',
    'Exif.Photo.MakerNote',
]
EXIF_ORIENTATION_ID = 0x0112

DATE_TAGS = [
    'Exif.Photo.DateTimeOriginal',
    'Xmp.exif.DateTimeOriginal',
    'Exif.Photo.DateTimeDigitized',
    'Xmp.exif.DateTimeDigitized',
    'Xmp.dwc.eventDate',
]
KEYWORD_TAGS = [
    'Exif.Image.XPSubject',
    'Iptc.Application2.Subject',
    'Xmp.dc.subject',
]
HIER_KEYWORD_TAGS = [
    'Exif.Image.XPKeywords',
    'Iptc.Application2.Keywords',
    'Xmp.lr.hierarchicalSubject',
]
DIGIKAM_LIST_TAG = 'Xmp.digiKam.TagsList'

# Theme/window/display settings
DEFAULT_WINDOW_SIZE = (1500, 1024)
MAX_LABEL_CHARS = 80
QSS_PATH = DATA_DIR / 'style.qss'
MAX_DISPLAY_HISTORY = 50  # Max number of history items to display at a time
MAX_DISPLAY_OBSERVED = 100  # Max number of observed taxa to display at a time
MAX_DIR_HISTORY = 10

# Simplified tags without formatting variations
TAXON_KEYS = ['taxonid', 'dwc:taxonid']
OBSERVATION_KEYS = ['observationid', 'catalognumber', 'dwc:catalognumber']

COMMON_NAME_IGNORE_TERMS = [',', ' and ', 'allies', 'relatives', 'typical']
SELECTABLE_ICONIC_TAXA = {k: v for k, v in ICONIC_TAXA.items() if v not in ['Animalia', 'Unknown']}

# Simplified subset of ranks that are useful for display
COMMON_RANKS = [
    'form',
    'variety',
    'subspecies',
    'species',
    'genus',
    'tribe',
    'family',
    'order',
    'class',
    'phylum',
    'kingdom',
]
ROOT_TAXON_ID = 48460

# Type aliases
IntTuple = tuple[Optional[int], Optional[int]]
StrTuple = tuple[str, str]
PathOrStr = Union[Path, str]
IconDimensions = Union[int, tuple[int, int]]

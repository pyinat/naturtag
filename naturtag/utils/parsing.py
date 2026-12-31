"""Misc URL and string parsing utilities"""

import webbrowser
from logging import getLogger
from typing import Optional
from urllib.parse import urlparse, urlsplit

from naturtag.constants import IntTuple

logger = getLogger(__name__)


def get_ids_from_url(url: str) -> IntTuple:
    """If a URL is provided containing an ID, return the taxon or observation ID.

    Returns:
        ``(observation_id, taxon_id)``
    """
    observation_id, taxon_id = None, None
    id = strip_url(url)

    if 'observation' in url:
        observation_id = id
    elif 'taxa' in url:
        taxon_id = id

    return observation_id, taxon_id


def strip_url(value: str) -> Optional[int]:
    """If a URL is provided containing an ID, return just the ID"""
    try:
        path = urlparse(value).path
        return int(path.split('/')[-1].split('-')[0])
    except (TypeError, ValueError):
        return None


def quote(s: str) -> str:
    """Surround keyword in quotes if it contains whitespace"""
    return f'"{s}"' if ' ' in s else s


def open_web_link(url: str) -> bool:
    """Open a link from user-provided text in a browser, if it's an absolute HTTP(S) URL.
    Relative, local file, and other links are ignored.

    Returns:
        ``True`` if the link was opened
    """
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        parts = None
    if not parts or parts.scheme.lower() not in ('http', 'https') or not parts.hostname:
        logger.warning(f'Ignoring link: {url!r}')
        return False
    webbrowser.open(url.strip())
    return True

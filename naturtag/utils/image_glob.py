"""Utilities for finding and resolving image paths from directories, URIs, and/or glob patterns"""

from fnmatch import fnmatch
from glob import glob
from itertools import chain, product
from logging import getLogger
from pathlib import Path, PosixPath, PureWindowsPath
from typing import Iterator
from urllib.parse import unquote, urlparse

from pyinaturalist import Iterable

from naturtag.constants import ALL_IMAGE_FILETYPES, IMAGE_FILETYPES, RAW_FILETYPES, PathOrStr

logger = getLogger().getChild(__name__)
XMP_SUFFIXES = tuple('.' + ''.join(chars) for chars in product('xX', 'mM', 'pP'))


def get_valid_image_paths(
    paths_or_uris: Iterable[PathOrStr],
    recursive: bool = False,
    include_sidecars: bool = False,
    include_raw: bool = False,
) -> set[Path]:
    """
    Get all images of supported filetypes from one or more dirs and/or image paths, including URIs.

    Args:
        paths: Paths or file URIs to images and/or image directories
        recursive: Recursively get images from subdirectories
        include_sidecars: Allow loading a sidecar file without an associated image
        include_raw: Include RAW image files

    Returns:
         Combined list of image file paths
    """
    if not paths_or_uris:
        return set()

    image_paths = []
    logger.debug(f'Getting images from paths: {paths_or_uris}')

    for path in _expand_globs(paths_or_uris):
        if not path:
            continue

        path = uri_to_path(path)
        if path.is_dir():
            image_paths.extend(
                get_images_from_dir(path, recursive=recursive, include_raw=include_raw)
            )
        elif is_image_path(path, include_sidecars=include_sidecars, include_raw=include_raw):
            image_paths.append(path)
        elif include_sidecars and is_raw_path(path) and path.is_file():
            sidecar = get_sidecar_path(path)
            if sidecar.is_file():
                image_paths.append(sidecar)
            else:
                logger.warning(f'RAW images are not enabled, and no sidecar was found for: {path}')
        else:
            logger.warning(f'Not a valid path: {path}')

    logger.info(f'{len(image_paths)} total images found in paths')
    return set(image_paths)


def get_images_from_dir(
    path: Path, recursive: bool = False, include_raw: bool = False
) -> list[Path]:
    """
    Get all images of supported filetypes from the selected directory.

    Args:
        dir: Path to image directory
        recursive: Recursively get images from subdirectories
        include_raw: Include RAW image files

    Returns:
        Paths of supported image files in the directory
    """
    filetypes = ALL_IMAGE_FILETYPES if include_raw else IMAGE_FILETYPES
    suffixes = {ext.removeprefix('*') for ext in filetypes}
    # Walk the directory once, rather than once per file type
    candidates = path.rglob('*') if recursive else path.glob('*')
    paths = [p for p in candidates if p.suffix.lower() in suffixes and p.is_file()]
    logger.debug(f'{len(paths)} images found in directory: {path}')
    return paths


def _expand_globs(paths: Iterable[PathOrStr]) -> Iterator[PathOrStr]:
    """Expand any glob patterns in a list of paths"""
    for path in paths:
        if '*' in str(path):
            yield from glob_paths([path])
        else:
            yield path


def glob_paths(path_patterns: Iterable[PathOrStr]) -> list[Path]:
    """
    Given one to many glob patterns, expand all into a list of matching files

    Args:
        path_patterns: Glob patterns

    Returns:
        Expanded list of file paths
    """
    return [
        Path(path).expanduser()
        for path in chain.from_iterable(
            glob(str(pattern), recursive=True) for pattern in path_patterns
        )
    ]


def get_sidecar_path(path: Path) -> Path:
    """Prefer image.ext.xmp over image.xmp, allowing any case for the XMP suffix."""
    if not path.name or path.suffix.lower() == '.xmp':
        return path
    # Check a fixed number of names instead of scanning a whole directory per image.
    for stem in (path.name, path.stem):
        for suffix in XMP_SUFFIXES:
            candidate = path.with_name(stem + suffix)
            if candidate.is_file():
                return candidate
    return path.with_suffix('.xmp')


def is_image_path(path: Path, include_sidecars: bool = False, include_raw: bool = False) -> bool:
    """Determine if a path points to a valid image of a supported type"""
    valid_exts = list(ALL_IMAGE_FILETYPES if include_raw else IMAGE_FILETYPES)
    if include_sidecars:
        valid_exts.append('*.xmp')
    return path.is_file() and any(fnmatch(path.suffix.lower(), ext) for ext in valid_exts)


def is_raw_path(path: Path) -> bool:
    """Determine if a path points to a RAW image file"""
    return any(fnmatch(path.suffix.lower(), ext) for ext in RAW_FILETYPES)


def uri_to_path(path_or_uri) -> Path:
    """Translate a Path, string, or file URI to a Path. Handles urlencoded and Windows paths"""
    if isinstance(path_or_uri, Path):
        path = path_or_uri
    elif str(path_or_uri).startswith('file://'):
        parsed = urlparse(str(path_or_uri))
        path = Path(unquote(parsed.path or parsed.netloc))
    else:
        path = Path(path_or_uri)

    if isinstance(path, PureWindowsPath):
        path = Path(str(path).lstrip('\\'))
    elif isinstance(path, PosixPath):
        path = path.expanduser().absolute()

    return path

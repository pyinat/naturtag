import re
from contextlib import closing
from copy import deepcopy
from functools import cached_property
from logging import getLogger
from pathlib import Path
from types import MappingProxyType
from typing import Any, Iterable

import pyexiv2
from pyexiv2 import Image

from naturtag.constants import EXIF_HIDE_PREFIXES, PathOrStr
from naturtag.utils.image_glob import get_sidecar_path, is_raw_path

# Suppress exiv2 thumbnail warnings (log level 3 = error)
pyexiv2.set_log_level(3)

# Minimal XML content needed to create a new XMP file; exiv2 can handle the rest
NEW_XMP_CONTENTS = """
<?xpacket?>
<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="">
</x:xmpmeta>
<?xpacket?>
"""
ARRAY_IDX_PATTERN = re.compile(r'\[\d+\]')

logger = getLogger().getChild(__name__)


class MetadataError(Exception):
    """Base class for metadata read and write errors"""


class MetadataReadError(MetadataError):
    """An existing source could not be read safely."""

    def __init__(self, path: Path, cause: Exception) -> None:
        # Pass all arguments to the base class, so the error can be pickled
        super().__init__(path, cause)
        self.path = path
        self.cause = cause
        self.__cause__ = cause

    def __str__(self) -> str:
        return f'Failed to read metadata from {self.path}: {self.cause}'


class MetadataWriteError(MetadataError):
    """A metadata write failed, possibly after other formats were saved."""

    def __init__(
        self, path: Path, cause: Exception, saved: Iterable[tuple[Path, str]] = ()
    ) -> None:
        self.path = path
        self.cause = cause
        self.saved = tuple(saved)
        super().__init__(path, cause, self.saved)

    def __str__(self) -> str:
        message = f'Failed to write metadata to {self.path}: {self.cause}'
        if self.saved:
            message += '. Already saved ' + ', '.join(f'{fmt} in {p}' for p, fmt in self.saved)
        return message


class BaseMetadata:
    """Wrapper class for reading & writing basic image metadata with exiv2"""

    def __init__(self, image_path: PathOrStr = '') -> None:
        self.image_path = Path(image_path)
        self.exif, self.iptc, self.xmp = self.read_metadata()
        self._edits: dict[str, Any] = {}

    def read_metadata(self) -> tuple[dict, dict, dict]:
        """Keep the original sources separate from the editable, sidecar-first view."""
        self.read_error: MetadataReadError | None = None
        self._embedded_exif: dict = {}
        self._embedded_iptc: dict = {}
        self._embedded_xmp: dict = {}
        self._sidecar_xmp: dict = {}
        if self.image_path.is_file():
            if not self.sidecar_only:
                self._embedded_exif, self._embedded_iptc, self._embedded_xmp = (
                    self._safe_read_metadata(self.image_path)
                )
            if self.is_sidecar or self.has_sidecar:
                _, _, self._sidecar_xmp = self._safe_read_metadata(self.sidecar_path, sidecar=True)

        return deepcopy(
            (self._embedded_exif, self._embedded_iptc, {**self._embedded_xmp, **self._sidecar_xmp})
        )

    @property
    def embedded_exif(self) -> MappingProxyType:
        return MappingProxyType(self._embedded_exif)

    @property
    def embedded_iptc(self) -> MappingProxyType:
        return MappingProxyType(self._embedded_iptc)

    @property
    def embedded_xmp(self) -> MappingProxyType:
        return MappingProxyType(self._embedded_xmp)

    @property
    def sidecar_xmp(self) -> MappingProxyType:
        return MappingProxyType(self._sidecar_xmp)

    def _safe_read_metadata(self, path: Path, *, sidecar: bool = False) -> tuple[dict, dict, dict]:
        """Retry non-UTF-8 metadata once and keep read failures visible to writers."""
        for encoding in ('utf-8', 'unicode_escape'):
            logger.debug(f'Reading metadata from: {path} ({encoding})')
            try:
                with closing(Image(str(path))) as img:
                    # EXIF and IPTC on XMP sidecars are synthesized by exiv2.
                    exif = {} if sidecar else img.read_exif(encoding=encoding)
                    iptc = {} if sidecar else img.read_iptc(encoding=encoding)
                    return exif, iptc, img.read_xmp(encoding=encoding)
            except (OSError, RuntimeError, ValueError) as error:
                if isinstance(error, UnicodeDecodeError) and encoding == 'utf-8':
                    logger.warning(f'Non-UTF-encoded metadata in {path}')
                    continue
                read_error = MetadataReadError(path, error)
                logger.warning(read_error)
                # Keep the first error; the image is read before its sidecar
                self.read_error = self.read_error or read_error
                break
        return {}, {}, {}

    def check_read_error(self) -> None:
        """Block edits based on an incomplete read, even when one source was readable."""
        if error := self.read_error:
            # Raise a new exception, so repeated checks don't add to the stored traceback
            raise MetadataReadError(error.path, error.cause)

    @cached_property
    def sidecar_path(self) -> Path:
        """Get the path to a sidecar file for this image. May be in the format:
        * ``{basename}.xmp`` (default)
        * ``{basename}.{ext}.{xmp}`` (used only if it already exists)
        """
        return get_sidecar_path(self.image_path)

    @property
    def metadata_path(self) -> Path:
        """Primary path used for reading and writing metadata."""
        return self.sidecar_path if self.sidecar_only else self.image_path

    @property
    def sidecar_only(self) -> bool:
        return self.is_raw or self.is_sidecar or self.image_path.suffix.lower() == '.gif'

    @property
    def has_sidecar(self) -> bool:
        return bool(self.image_path.name) and not self.is_sidecar and self.sidecar_path.is_file()

    @property
    def is_sidecar(self) -> bool:
        return self.image_path.suffix.lower() == '.xmp'

    @property
    def is_raw(self) -> bool:
        return is_raw_path(self.image_path)

    @property
    def filtered_exif(self) -> dict[str, Any]:
        """Get EXIF tags, excluding some verbose manufacturer tags that aren't useful to display"""
        return {
            k: v
            for k, v in self.exif.items()
            if not any(k.startswith(prefix) for prefix in EXIF_HIDE_PREFIXES)
        }

    @property
    def simple_exif(self) -> dict[str, str]:
        """Convert all EXIF tags with list values into strings"""
        return _simple_exif(self.exif)

    def update(self, new_metadata: dict[str, Any]) -> None:
        """Stage qualified EXIF, IPTC and XMP tags for writing. None deletes a tag."""
        formats = {'Exif': self.exif, 'Iptc': self.iptc, 'Xmp': self.xmp}
        for key, value in new_metadata.items():
            prefix, _, name = key.partition('.')
            if not name or prefix not in formats:
                continue
            self._edits[key] = value
            if value is None:
                formats[prefix].pop(key, None)
            else:
                formats[prefix][key] = value

    def delete_xmp(self, keys: Iterable[str]) -> None:
        """Remove XMP tags on the next write, unless they are set again first."""
        self.update(dict.fromkeys(key for key in keys if key.startswith('Xmp.')))

    def _changes(self, prefix: str) -> dict[str, Any]:
        return {k: v for k, v in self._edits.items() if k.startswith(prefix)}

    def _destinations(
        self, write_exif: bool, write_iptc: bool, write_xmp: bool, write_sidecar: bool
    ) -> dict[Path, list[str]]:
        """Resolve enabled and supported formats in write order for this file."""
        if self.sidecar_only:
            return {self.metadata_path: ['XMP']}

        if write_iptc and self.image_path.suffix.lower() == '.webp':
            logger.debug(f'Skipping unsupported IPTC for {self.image_path}')
            write_iptc = False
        enabled = {'XMP': write_xmp, 'EXIF': write_exif, 'IPTC': write_iptc}
        destinations = {}
        if any(enabled.values()):
            destinations[self.image_path] = [fmt for fmt, selected in enabled.items() if selected]
        # write_sidecar controls creating new sidecars. An existing one is always updated,
        # since its values take precedence over embedded XMP when reading.
        if write_sidecar or self.has_sidecar:
            destinations[self.sidecar_path] = ['XMP']
        return destinations

    def write(
        self,
        write_exif: bool = True,
        write_iptc: bool = True,
        write_xmp: bool = True,
        write_sidecar: bool = True,
    ) -> None:
        """Write only edits staged with update() or delete_xmp(). An existing sidecar is always
        updated; ``write_sidecar`` controls whether a new one is created.
        """
        self.check_read_error()
        destinations = self._destinations(write_exif, write_iptc, write_xmp, write_sidecar)
        saved: list[tuple[Path, str]] = []
        if not destinations:
            cause = ValueError('No supported metadata destination enabled')
            raise MetadataWriteError(self.image_path, cause, saved) from cause

        changes = {
            'XMP': self._fix_xmp(self._changes('Xmp.')),
            'EXIF': self._changes('Exif.'),
            'IPTC': self._changes('Iptc.'),
        }
        for path, formats in destinations.items():
            edits = {fmt: changes[fmt] for fmt in formats if changes[fmt]}
            if not edits:
                continue
            logger.info(f'Writing metadata to {path}')
            try:
                if path.suffix.lower() == '.xmp':
                    self._write_sidecar(path, edits['XMP'], saved)
                else:
                    self._write_embedded(path, edits, saved)
            except (OSError, RuntimeError, ValueError, TypeError) as error:
                raise MetadataWriteError(path, error, saved) from error
        self._edits.clear()

    @staticmethod
    def _write_embedded(path: Path, edits: dict[str, dict], saved: list[tuple[Path, str]]) -> None:
        # Exiv2 RuntimeError on open usually means corrupted metadata.
        # See https://dev.exiv2.org/issues/637#note-1
        with closing(Image(str(path))) as img:
            # Oversized JPEG XMP packets can fail. Try XMP before changing other formats.
            if 'XMP' in edits:
                _write_xmp(img, path, edits['XMP'], saved)
            if 'EXIF' in edits:
                img.modify_exif(_simple_exif(edits['EXIF']))
                saved.append((path, 'EXIF'))
            if 'IPTC' in edits:
                img.modify_iptc(edits['IPTC'])
                saved.append((path, 'IPTC'))

    @staticmethod
    def _write_sidecar(path: Path, changes: dict, saved: list[tuple[Path, str]]) -> None:
        _create_sidecar_stub(path)
        with closing(Image(str(path))) as img:
            # Otherwise exiv2 copies the old converted values back over XMP edits.
            img.clear_exif()
            img.clear_iptc()
            _write_xmp(img, path, changes, saved)

    @staticmethod
    def _fix_xmp(changes: dict) -> dict:
        """Fix some invalid/incompatible XMP tags"""
        for k, v in list(changes.items()):
            # exiv2 can't modify XMP Media Management History (or even write existing values??)
            if k.startswith('Xmp.xmpMM.History') and v is not None:
                del changes[k]

            # XMP won't accept both a single value and an array with the same key
            # TODO: This fixes some edge cases, with errors like:
            #   "XMP Toolkit error 102: Composite nodes can't have values"
            # But in other cases, it causes a different error:
            #   "XMP Toolkit error 102: Indexing applied to non-array"
            # elif k.endswith(']') and (nonarray_key := ARRAY_IDX_PATTERN.sub('', k)) in changes:
            #     changes[nonarray_key] = None

        return changes


def _simple_exif(tags: dict) -> dict:
    return {k: ','.join(v) if isinstance(v, list) else v for k, v in tags.items()}


def _write_xmp(img: Image, path: Path, changes: dict, saved: list[tuple[Path, str]]) -> None:
    img.modify_xmp(changes)
    saved.append((path, 'XMP'))
    if 'Xmp.lr.hierarchicalSubject' in changes:
        _fix_xmp_bag_types(img)


def _create_sidecar_stub(path: Path) -> None:
    """Create new sidecar file stub, if needed"""
    if not path.is_file():
        path.write_text(NEW_XMP_CONTENTS.strip(), encoding='utf-8')


def _fix_xmp_bag_types(img: Image) -> None:
    """Fix lr:hierarchicalSubject to use rdf:Bag instead of rdf:Seq.

    pyexiv2 writes all XMP arrays as rdf:Seq, but lr:hierarchicalSubject is defined
    as an unordered bag in the LR namespace spec and expected as rdf:Bag by Digikam.
    """
    raw = img.read_raw_xmp()
    if not raw or 'lr:hierarchicalSubject' not in raw:
        return
    fixed = re.sub(
        r'(<lr:hierarchicalSubject>\s*)<rdf:Seq>(.*?)</rdf:Seq>(\s*</lr:hierarchicalSubject>)',
        r'\1<rdf:Bag>\2</rdf:Bag>\3',
        raw,
        flags=re.DOTALL,
    )
    if fixed != raw:
        img.modify_raw_xmp(fixed)

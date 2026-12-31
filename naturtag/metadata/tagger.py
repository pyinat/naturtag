"""Tools to translate + write iNaturalist observation and taxonomy data into image metadata"""

# TODO: Get separate keywords for species, binomial, and trinomial
# TODO: Get common names for specified locale (requires using different endpoints)
# TODO: Handle observation with no taxon ID?
# TODO: Include eol:dataObject info (metadata for an individual observation photo)
from collections.abc import Iterator
from logging import getLogger
from pathlib import Path
from threading import Lock
from typing import Iterable, Optional, Protocol

from attr import define, field
from pyinaturalist import Observation

from naturtag.constants import PathOrStr
from naturtag.metadata import DerivedMetadata
from naturtag.storage import Settings, iNatDbClient
from naturtag.utils import ImagePair, get_image_pairs, get_valid_image_paths

logger = getLogger().getChild(__name__)

#: Observation and taxon IDs to look up
LookupKey = tuple[Optional[int], Optional[int]]


class ObservationSource(Protocol):
    """Looks up an observation and/or taxon by ID, like :py:meth:`.iNatDbClient.from_id`"""

    def from_id(
        self, observation_id: Optional[int] = None, taxon_id: Optional[int] = None
    ) -> Optional[Observation]: ...


class SourceLookup:
    """Looks up each observation and/or taxon only once, for a batch of images that are tagged or
    refreshed from multiple threads (thread-safe). Lookups for different IDs can run at the same
    time, and a lookup for IDs that are already being looked up waits for that result.

    Results are shared between threads, so they must be treated as read-only. Errors are cached
    too, so a failed lookup isn't repeated for each image.

    Args:
        client: Client to use for lookups
    """

    def __init__(self, client: ObservationSource):
        self.client = client
        self._lock = Lock()
        self._key_locks: dict[LookupKey, Lock] = {}
        self._results: dict[LookupKey, Optional[Observation] | Exception] = {}

    def from_id(
        self, observation_id: Optional[int] = None, taxon_id: Optional[int] = None
    ) -> Optional[Observation]:
        """Get an observation and/or taxon by ID, from an earlier lookup if possible

        Raises:
            LookupError: If an earlier lookup for the same IDs failed
        """
        key = (observation_id, taxon_id)
        with self._lock:
            key_lock = self._key_locks.setdefault(key, Lock())
        with key_lock:
            if key not in self._results:
                try:
                    self._results[key] = self.client.from_id(observation_id, taxon_id)
                # Any client error is cached and re-raised, so it isn't suppressed
                except Exception as e:
                    self._results[key] = e
                    raise
            result = self._results[key]

        if isinstance(result, Exception):
            # Raise a new exception, rather than raising the shared one again from each thread
            raise LookupError(
                f'Lookup failed for observation {observation_id}, taxon {taxon_id}'
            ) from result
        return result


@define
class PairResult:
    """Result of tagging or refreshing an :py:class:`.ImagePair`"""

    companion: Optional[DerivedMetadata] = None  #: Set if the companion image was written
    raw: Optional[DerivedMetadata] = None  #: Set if the paired RAW file was written
    #: Files that couldn't be read or written, with an error message for each
    failures: dict[Path, str] = field(factory=dict)

    @property
    def written(self) -> list[DerivedMetadata]:
        """Metadata for each file that was written"""
        return [m for m in (self.companion, self.raw) if m is not None]


def tag_images(
    image_paths: Iterable[PathOrStr],
    observation_id: Optional[int] = None,
    taxon_id: Optional[int] = None,
    recursive: bool = False,
    include_sidecars: bool = False,
    client: Optional[ObservationSource] = None,
    settings: Optional[Settings] = None,
    *,
    failures: Optional[dict[Path, str]] = None,
) -> list[DerivedMetadata]:
    """
    Get taxonomy tags from an iNaturalist observation or taxon, and write them to local image
    metadata.

    Examples:

        >>> # Tag images with full observation metadata:
        >>> from naturtag import tag_images
        >>> tag_images(['img1.jpg', 'img2.jpg'], observation_id=1234)

        >>> # Tag images with taxonomy metadata only
        >>> tag_images(['img1.jpg', 'img2.jpg'], taxon_id=1234)

        >>> # Glob patterns are also supported
        >>> tag_images(['~/observations/*.jpg'], taxon_id=1234)

    Args:
        image_paths: Paths to images to tag
        observation_id: ID of an iNaturalist observation
        taxon_id: ID of an iNaturalist species or other taxon
        recursive: Recursively search subdirectories for valid image files
        include_sidecars: Allow loading a sidecar file without an associated image
        settings: Settings for metadata types to generate
        failures: Optional dict to populate with any files that couldn't be read or written, with
            an error message for each

    Returns:
        Updated image metadata for each image
    """
    return list(
        _tag_images_iter(
            image_paths,
            observation_id,
            taxon_id,
            recursive,
            include_sidecars,
            client,
            settings,
            failures=failures,
        )
    )


def _tag_images_iter(
    image_paths: Iterable[PathOrStr],
    observation_id: Optional[int] = None,
    taxon_id: Optional[int] = None,
    recursive: bool = False,
    include_sidecars: bool = False,
    client: Optional[ObservationSource] = None,
    settings: Optional[Settings] = None,
    *,
    failures: Optional[dict[Path, str]] = None,
) -> Iterator[DerivedMetadata]:
    """Same as :py:func:`tag_images`, but returns an iterator"""
    settings = settings or Settings.read()
    client = client or iNatDbClient(settings.db_path)

    observation = client.from_id(observation_id, taxon_id)
    if not observation:
        return

    if not image_paths:
        yield _apply_observation(DerivedMetadata(), observation, settings)
        return

    paths = get_valid_image_paths(
        image_paths,
        recursive=recursive,
        include_sidecars=include_sidecars,
        create_sidecars=settings.sidecar,
        include_raw=True,
    )

    for pair in get_image_pairs(paths):
        result = _tag_pair(pair, observation, settings)
        if failures is not None:
            failures.update(result.failures)
        yield from result.written


def _tag_pair(pair: ImagePair, observation: Observation, settings: Settings) -> PairResult:
    """Tag a companion image and its optional paired RAW file. Each file is read and written
    independently, so a failure on one doesn't prevent tagging the other.
    """
    failures: dict[Path, str] = {}
    companion_meta = _read_metadata(pair.image_path, failures)
    raw_meta = _read_metadata(pair.raw_path, failures) if pair.raw_path else None
    # Update existing metadata in place, so any stale DwC tags from previous tagging are removed
    for meta in (companion_meta, raw_meta):
        if meta is not None:
            _apply_observation(meta, observation, settings)
    return _write_pair(companion_meta, raw_meta, settings, failures)


def refresh_tags(
    image_paths: Iterable[PathOrStr],
    recursive: bool = False,
    client: Optional[iNatDbClient] = None,
    settings: Optional[Settings] = None,
    *,
    failures: Optional[dict[Path, str]] = None,
) -> list[DerivedMetadata]:
    """Refresh metadata for previously tagged images with latest observation and/or taxon data.

    Example:

        >>> # Refresh previously tagged images with latest observation and taxonomy metadata
        >>> from naturtag import refresh_tags
        >>> refresh_tags(['~/observations/'], recursive=True)

    Args:
        image_paths: Paths to images to tag
        recursive: Recursively search subdirectories for valid image files
        settings: Settings for metadata types to generate
        failures: Optional dict to populate with any files that couldn't be read or written, with
            an error message for each. Images that are skipped (with no IDs to refresh from, or
            no records found for their IDs) aren't included.

    Returns:
        Updated metadata for each image that was successfully refreshed
    """
    return list(_refresh_tags_iter(image_paths, recursive, client, settings, failures=failures))


def _refresh_tags_iter(
    image_paths: Iterable[PathOrStr],
    recursive: bool = False,
    client: Optional[iNatDbClient] = None,
    settings: Optional[Settings] = None,
    *,
    failures: Optional[dict[Path, str]] = None,
) -> Iterator[DerivedMetadata]:
    """Same as :py:func:`refresh_tags`, but returns an iterator"""
    settings = settings or Settings.read()
    client = client or iNatDbClient(settings.db_path)
    paths = get_valid_image_paths(
        image_paths, recursive, create_sidecars=settings.sidecar, include_raw=True
    )
    for pair in get_image_pairs(paths):
        result = _refresh_pair(pair, client, settings)
        if failures is not None:
            failures.update(result.failures)
        yield from result.written


def refresh_metadata_tags(
    metadata: DerivedMetadata,
    client: ObservationSource,
    settings: Settings,
    *,
    raw_path: Optional[Path] = None,
    failures: Optional[dict[Path, str]] = None,
) -> Optional[DerivedMetadata]:
    """Refresh existing metadata for a single image, and its paired RAW file, if any.

    Returns the companion's result only; used by the GUI, which tracks each card by its
    displayed/companion path.

    Args:
        metadata: Previously loaded metadata for the companion (displayed) image path
        raw_path: A RAW file sharing a basename with ``metadata``'s image, to refresh alongside it
        failures: Optional dict to populate with either file, if it couldn't be read or written,
            with an error message

    Returns:
        Updated metadata for the companion image if existing IDs were found and its write
        succeeded, otherwise ``None``
    """
    pair = ImagePair(metadata.image_path, raw_path)
    result = _refresh_pair(pair, client, settings, metadata=metadata)
    if failures is not None:
        failures.update(result.failures)
    return result.companion


def _refresh_pair(
    pair: ImagePair,
    client: ObservationSource,
    settings: Settings,
    metadata: Optional[DerivedMetadata] = None,
) -> PairResult:
    """Refresh a companion image's metadata and its paired RAW file's, if any.

    Each file is refreshed from its own existing IDs, or from its partner's if it has none. Each
    file is also read and written independently, so a failure on one doesn't prevent refreshing
    the other. A file is skipped if there are no IDs to refresh it from, or no records are found
    for its IDs; skipped files aren't failures.

    Args:
        metadata: Previously loaded metadata for the companion image. If not given, it's read from
            ``pair.image_path``.
    """
    failures: dict[Path, str] = {}
    if metadata is None:
        metadata = _read_metadata(pair.image_path, failures)
    raw_meta = _read_metadata(pair.raw_path, failures) if pair.raw_path else None
    companion_ids = _get_ids(metadata)
    raw_ids = _get_ids(raw_meta)
    if companion_ids is None and raw_ids is None:
        logger.debug(f'No IDs found in {pair.image_path}')
        return PairResult(failures=failures)

    # Fetch once per distinct set of IDs, so a pair with matching IDs only needs one lookup
    observations: dict[LookupKey, Optional[Observation]] = {}

    def _refresh_one(
        meta: Optional[DerivedMetadata], ids: Optional[LookupKey]
    ) -> Optional[DerivedMetadata]:
        if meta is None or ids is None:
            return None
        if ids not in observations:
            observations[ids] = client.from_id(*ids)
        if not (observation := observations[ids]):
            logger.warning(
                f'No records found for observation {ids[0]}, taxon {ids[1]}; '
                f'skipping {meta.image_path}'
            )
            return None
        logger.debug(f'Refreshing tags for {meta.image_path}')
        return _apply_observation(meta, observation, settings)

    companion_meta = _refresh_one(metadata, companion_ids or raw_ids)
    raw_meta = _refresh_one(raw_meta, raw_ids or companion_ids)
    return _write_pair(companion_meta, raw_meta, settings, failures)


def _get_ids(metadata: Optional[DerivedMetadata]) -> Optional[LookupKey]:
    """Get ``(observation_id, taxon_id)`` from existing metadata, or ``None`` if it has neither"""
    if metadata is None or not (metadata.has_observation or metadata.has_taxon):
        return None
    return metadata.observation_id, metadata.taxon_id


def _apply_observation(
    metadata: DerivedMetadata, observation: Observation, settings: Settings
) -> DerivedMetadata:
    """Update metadata in place with observation and/or taxon info"""
    return metadata.from_observation(
        observation,
        common_names=settings.common_names,
        hierarchical=settings.hierarchical,
    )


def _write_pair(
    companion_meta: Optional[DerivedMetadata],
    raw_meta: Optional[DerivedMetadata],
    settings: Settings,
    failures: dict[Path, str],
) -> PairResult:
    """Write metadata to a companion image and its optional paired RAW file. Both writes are
    attempted, even if the other fails. A ``None`` value for either is skipped.

    A RAW file and its companion share one sidecar file, unless either one already has its own
    ``{basename}.{ext}.xmp`` sidecar. When XMP writes are enabled, the RAW file is that shared
    sidecar's owner and writes it as part of its normal write; if the RAW's write fails, the
    sidecar is recovered from the companion's already-merged metadata, since both were merged from
    the same source data. Otherwise, the RAW's write doesn't include XMP tags, so the companion
    writes the sidecar as usual.

    Args:
        failures: Failures found so far for this pair (for example, while reading). Any write
            failures are added to it, and it's included in the result.
    """
    raw_owns_sidecar = bool(
        companion_meta is not None
        and raw_meta is not None
        and settings.sidecar
        and settings.xmp
        and companion_meta.sidecar_path == raw_meta.sidecar_path
    )
    companion_ok = companion_meta is not None and _write_one(
        companion_meta, settings, settings.sidecar and not raw_owns_sidecar, failures
    )
    raw_ok = raw_meta is not None and _write_one(raw_meta, settings, settings.sidecar, failures)

    if raw_owns_sidecar and not raw_ok:
        # RAW owned the shared sidecar and failed before writing it; recover it from the
        # companion's merged metadata instead of leaving it stale/missing.
        assert companion_meta is not None  # implied by raw_owns_sidecar
        try:
            companion_meta.write(
                write_exif=False, write_iptc=False, write_xmp=False, write_sidecar=True
            )
        except RuntimeError, OSError:
            logger.exception(f'Also failed sidecar fallback for {companion_meta.image_path}')
    return PairResult(
        companion=companion_meta if companion_ok else None,
        raw=raw_meta if raw_ok else None,
        failures=failures,
    )


def _read_metadata(path: Path, failures: dict[Path, str]) -> Optional[DerivedMetadata]:
    """Read existing metadata for a single file. If it can't be read, its error is added to
    ``failures``.

    Returns:
        Metadata for the file, or ``None`` if it couldn't be read
    """
    try:
        return DerivedMetadata(path)
    except (RuntimeError, OSError) as e:
        # RuntimeError: exiv2 read failure (corrupted metadata)
        # OSError: file I/O failure (permissions, missing file)
        logger.exception(f'Failed to read metadata from {path}')
        failures[path] = str(e) or type(e).__name__
        return None


def _write_one(
    metadata: DerivedMetadata, settings: Settings, write_sidecar: bool, failures: dict[Path, str]
) -> bool:
    """Write metadata to a single file. If it can't be written, its error is added to
    ``failures``.

    Returns:
        True if the write succeeded.
    """
    try:
        metadata.write(
            write_exif=settings.exif,
            write_iptc=settings.iptc,
            write_xmp=settings.xmp,
            write_sidecar=write_sidecar,
        )
        return True
    except (RuntimeError, OSError) as e:
        # RuntimeError: exiv2 write failure (locked/corrupted file)
        # OSError: sidecar-stub file I/O failure (permissions, disk full)
        logger.exception(f'Failed to write {metadata.image_path}')
        failures[metadata.image_path] = str(e) or type(e).__name__
        return False


def observation_to_metadata(
    observation: Observation,
    metadata: Optional[DerivedMetadata] = None,
    common_names: bool = False,
    hierarchical: bool = False,
) -> DerivedMetadata:
    """Get image metadata from an Observation object"""
    metadata = metadata or DerivedMetadata()
    return metadata.from_observation(
        observation, common_names=common_names, hierarchical=hierarchical
    )

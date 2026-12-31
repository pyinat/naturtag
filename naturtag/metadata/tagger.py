"""Tools to translate + write iNaturalist observation and taxonomy data into image metadata"""

# TODO: Get separate keywords for species, binomial, and trinomial
# TODO: Get common names for specified locale (requires using different endpoints)
# TODO: Handle observation with no taxon ID?
# TODO: Include eol:dataObject info (metadata for an individual observation photo)
from collections.abc import Iterator
from logging import getLogger
from threading import Lock
from typing import Iterable, Optional, Protocol

from pyinaturalist import Observation

from naturtag.constants import PathOrStr
from naturtag.metadata import DerivedMetadata, MetadataError
from naturtag.storage import Settings, iNatDbClient
from naturtag.utils import get_valid_image_paths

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


def tag_images(
    image_paths: Iterable[PathOrStr],
    observation_id: Optional[int] = None,
    taxon_id: Optional[int] = None,
    recursive: bool = False,
    include_sidecars: bool = True,
    client: Optional[ObservationSource] = None,
    settings: Optional[Settings] = None,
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

    Returns:
        Updated metadata for each image that was successfully tagged, or a pathless preview
    """
    return list(
        _tag_images_iter(
            image_paths, observation_id, taxon_id, recursive, include_sidecars, client, settings
        )
    )


def _tag_images_iter(
    image_paths: Iterable[PathOrStr],
    observation_id: Optional[int] = None,
    taxon_id: Optional[int] = None,
    recursive: bool = False,
    include_sidecars: bool = True,
    client: Optional[ObservationSource] = None,
    settings: Optional[Settings] = None,
) -> Iterator[DerivedMetadata]:
    """Same as :py:func:`tag_images`, but returns an iterator"""
    settings = settings or Settings.read()
    client = client or iNatDbClient(settings.db_path)

    observation = client.from_id(observation_id, taxon_id)
    if not observation:
        return

    if not image_paths:
        yield observation_to_metadata(
            observation, common_names=settings.common_names, hierarchical=settings.hierarchical
        )
        return

    for image_path in get_valid_image_paths(
        image_paths,
        recursive=recursive,
        include_sidecars=include_sidecars,
        include_raw=True,
    ):
        try:
            yield tag_metadata(DerivedMetadata(image_path), observation, settings)
        except MetadataError as error:
            logger.error(error)


def refresh_tags(
    image_paths: Iterable[PathOrStr],
    recursive: bool = False,
    client: Optional[iNatDbClient] = None,
    settings: Optional[Settings] = None,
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

    Returns:
        Updated metadata for each image that was successfully refreshed
    """
    return [i for i in _refresh_tags_iter(image_paths, recursive, client, settings) if i]


def _refresh_tags_iter(
    image_paths: Iterable[PathOrStr],
    recursive: bool = False,
    client: Optional[iNatDbClient] = None,
    settings: Optional[Settings] = None,
) -> Iterator[DerivedMetadata | None]:
    """Same as :py:func:`refresh_tags`, but returns an iterator"""
    settings = settings or Settings.read()
    client = client or iNatDbClient(settings.db_path)
    for image_path in get_valid_image_paths(
        image_paths, recursive, include_sidecars=True, include_raw=True
    ):
        try:
            yield refresh_metadata_tags(DerivedMetadata(image_path), client, settings)
        except MetadataError as error:
            logger.error(error)


def tag_metadata(
    metadata: DerivedMetadata, observation: Observation, settings: Settings
) -> DerivedMetadata:
    """Tag and write metadata for a single image from an observation

    Raises:
        MetadataError: If the image's metadata couldn't be read or written
    """
    # Check before generating tags, since an incomplete read blocks the write anyway
    metadata.check_read_error()
    # Update existing metadata in place, so any stale DwC tags from previous tagging are removed
    metadata.from_observation(
        observation,
        common_names=settings.common_names,
        hierarchical=settings.hierarchical,
    )
    metadata.write(
        write_exif=settings.exif,
        write_iptc=settings.iptc,
        write_xmp=settings.xmp,
        write_sidecar=settings.sidecar,
    )
    return metadata


def refresh_metadata_tags(
    metadata: DerivedMetadata, client: ObservationSource, settings: Settings
) -> Optional[DerivedMetadata]:
    """Refresh existing metadata for a single image

    Returns:
        Updated metadata if existing IDs were found and their records could be looked up,
        otherwise ``None``

    Raises:
        MetadataError: If the image's metadata couldn't be read or written
    """
    metadata.check_read_error()
    if not metadata.has_observation and not metadata.has_taxon:
        logger.debug(f'No IDs found in {metadata.image_path}')
        return None

    logger.debug(f'Refreshing tags for {metadata.image_path}')
    settings = settings or Settings.read()
    observation = client.from_id(metadata.observation_id, metadata.taxon_id)
    if not observation:
        logger.warning(
            f'No records found for observation {metadata.observation_id}, '
            f'taxon {metadata.taxon_id}; skipping {metadata.image_path}'
        )
        return None
    return tag_metadata(metadata, observation, settings)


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

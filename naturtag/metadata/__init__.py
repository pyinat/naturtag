"""Main classes for processing image metadata"""
# ruff: noqa: F401, F403
# isort:skip_file

from naturtag.metadata.base import (
    BaseMetadata,
    MetadataError,
    MetadataReadError,
    MetadataWriteError,
)
from naturtag.metadata.gps import *
from naturtag.metadata.keywords import KeywordMetadata
from naturtag.metadata.derived import DerivedMetadata
from naturtag.metadata.tagger import (
    ObservationSource,
    SourceLookup,
    observation_to_metadata,
    refresh_metadata_tags,
    refresh_tags,
    tag_images,
    tag_metadata,
)

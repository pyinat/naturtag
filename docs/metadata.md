<!-- TODO: This is just a rough draft. Needs more details and editing. -->

(metadata)=
# {fa}`code` Metadata
This page describes the formats and types of metadata that naturtag generates.

## Metadata formats
```{note}
By default, Naturtag writes to all formats supported by the selected file.
If needed, you can change this behavior in {ref}`app-settings`.
```

### Embedded formats
Naturtag supports the following metadata formats (embedded in the original image file):
* [EXIF](https://exiftool.org/TagNames/EXIF.html)
* [IPTC](https://exiftool.org/TagNames/IPTC.html)
* [XMP](https://exiftool.org/TagNames/XMP.html)

Each of these formats have different capabilities, and different tools that are compatible with
them. Depending on which applications or websites you use for viewing/managing/hosting photos, you
may want to enable some of these formats but not others.

```{warning}
After using naturtag, you can manually edit your image metadata using any other tool, but it's not
recommended to use multiple tools to edit metadata for the same file, if it contains multiple
metadata formats.

For example, some tools may use EXIF only, while others may use a combination of EXIF and XMP.
```

### Sidecar files
A sidecar stores XMP alongside a photo. When reading a photo, Naturtag uses the sidecar's
value for any XMP tag that also appears in the image. New sidecars contain only the XMP
tags being written. Naturtag looks for `photo.jpg.xmp` first, then `photo.xmp`, and accepts
any capitalization of the `.xmp` extension. It creates `photo.xmp` if needed.

Files with the same base name can share one sidecar.

```bash
2022_01_01_02_52_13_polistes_rubiginosus.jpg
2022_01_01_02_52_13_polistes_rubiginosus.raw
2022_01_01_02_52_13_polistes_rubiginosus.xmp
```

```{note}
Many (but not all) photo viewers and managers support sidecar files.
If you want to use _only_ sidecar files, first check whether your other tools support them.
```

### Where tags are saved

| Input | Embedded formats | XMP sidecar |
|---|---|---|
| JPEG, PNG | Enabled EXIF, IPTC and XMP formats | Updated if it exists, created when sidecars are enabled |
| WebP | Enabled EXIF and XMP formats | Updated if it exists, created when sidecars are enabled |
| RAW, GIF | Original file stays unchanged | Always used, created if needed |
| An explicit `.xmp` file | None | Only the selected file is updated |

The embedded XMP setting is independent of sidecar writes. To keep the original image
unchanged, turn off all embedded formats and enable sidecars. Since a sidecar takes
precedence when reading, an existing one is updated even with sidecars disabled.

An empty image metadata record and a missing optional sidecar are valid. If Naturtag
cannot read an existing source, the gallery can still show the photo and any readable
metadata. Tag and refresh leave both files untouched. A file also fails if no enabled
format is supported. Batch operations log these failures and continue with other files.
In the app, the failure is shown on the image's error icon.

### Editing metadata in Python

Use `update()` with qualified tag names. Set a value to `None` to delete it, or use
`delete_xmp()` for a group of XMP tags. The last edit to each tag wins.

```python
from naturtag import DerivedMetadata

photo = DerivedMetadata('photo.jpg')
photo.update({'Xmp.xmp.Rating': '5'})
photo.delete_xmp(['Xmp.xmp.Label'])
photo.write()
```

`merge()`, `update_coordinates()` and `update_keywords()` also stage edits. These methods
refresh derived values such as keywords and IDs. Direct changes to the `exif`, `iptc`
and `xmp` dictionaries bypass edit tracking. To inspect the original sources separately,
use `embedded_exif`, `embedded_iptc`, `embedded_xmp` and `sidecar_xmp`.

Check `photo.read_error` for a `MetadataReadError` before relying on the merged values.
`write()` raises that error if reading failed. A `MetadataWriteError` identifies the failing
path and lists any formats and paths already saved in `saved`. Both are subclasses of
`MetadataError`. Writes across formats and files are not atomic.

## Metadata types
Naturtag generates the following types of metadata:

### Basic Keywords
These are basic keywords for both scientific and common names.

For example:
```
Animalia
Arthropoda
Arachnida
...
Animals
Arthropods
Spiders
...
```

### Structured Keywords
These are keywords will in the format: `taxonomy:{rank}={name}`

For example:
```ini
taxonomy:kingdom=Animalia
taxonomy:phylum=Arthropoda
taxonomy:subphylum=Hexapoda
taxonomy:class=Insecta
taxonomy:subclass=Pterygota
taxonomy:order=Hymenoptera
taxonomy:suborder=Apocrita
taxonomy:infraorder=Aculeata
taxonomy:superfamily=Vespoidea
taxonomy:family=Vespidae
taxonomy:subfamily=Polistinae
taxonomy:tribe=Polistini
taxonomy:genus=Polistes
taxonomy:subgenus=Fuscopolistes
taxonomy:species=Polistes rubiginosus
```


### Hierarchical Keywords
Hierarchical keywords are interpreted as a tree structure by tools that support them.

For example, the following keywords:
```
Animalia
Animalia|Arthropoda
Animalia|Arthropoda|Chelicerata
Animalia|Arthropoda|Hexapoda
```

Will translate into a tree structure that looks like:
```
Animalia
    ┗━Arthropoda
        ┣━Chelicerata
        ┗━Hexapoda
```

### GPS coordinates

Naturtag will use an observation's location to fill missing or invalid GPS coordinates,
but won't overwrite existing valid GPS coordinates when tagging or refreshing photos.
This is to prevent, for example replacing original coordinates with public obscured coordinates.

### Darwin Core
[Darwin Core](https://dwc.tdwg.org/terms/) (DwC) is an exchange format commonly used to transfer
observation data between different biodiversity systems (like [GBIF](https://www.gbif.org)).

There is also an [XMP namespace](https://www.exiftool.org/TagNames/DarwinCore.html) which enables
this information to be stored in image metadata. Naturtag can use this to save all relevant information about an iNaturalist observation, in addition to taxonomy.

Re-tagging replaces or removes fields that Naturtag generates, including any manual values
in those fields. Other Darwin Core and Dublin Core terms, such as `dwc:fieldNotes` and
`dcterms:rights`, are preserved.

```{note}
See the `.xmp` files in the [demo_images](https://github.com/pyinat/naturtag/tree/main/assets/demo_images) folder for some examples.
```

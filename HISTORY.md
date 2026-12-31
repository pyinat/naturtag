# History

## 0.10.0 (Unreleased)

* Add support for python 3.15, and drop support for python 3.13
* Update to PySide6 6.12.1 (Qt 6.12 LTS)
* Update to pyinaturalist 1.0 (pre-release)
* Bundle `nt` CLI with all platform packages, and add it to PATH for Linux (deb, rpm, pacman) and Windows packages
* The `naturtag` command now launches the GUI when run without a CLI subcommand (use `nt` for CLI only)
* Add support for RAW image formats: tagging, viewing, and preview thumbnails
* Add compatibility with digiKam TagsList
* Add SBOM, checksums, and signed build provenance attestations for release packages
* Fix parsing existing comma-separated keyword metadata
* Fix incorrect EXIF coordinates for Eastern hemisphere
* Fix potential resource leak when an exception occurs while writing image metadata
* Fix bug when "Search within children" is enabled but no taxon is selected
* Fix bug when closing the "Check for Updates" dialog before the request completes
* Fix signal cleanup for settings menu and welcome dialog
* Fix missed results, memory leaks, and log output from background threads, and improve log performance during heavy output
* Fix saving Recent and Favorite directories, and keep unsaved changes when reopening the settings menu
* Fix rank filters after changing the "all ranks" setting
* Fix app not exiting when the settings menu or a fullscreen image is still open
* Fix out-of-date thumbnails, observation pages, taxa, and observations occasionally replacing newer ones when loaded out of order
* Fix icons and toggle switches keeping their previous colors after switching between light and dark mode
* Fix observation details, comments, and taxon names containing characters like `<` or `&` displaying incorrectly, and only open web (HTTP/HTTPS) links from observation descriptions and comments
* Fix missing updates to observations that were modified during a sync
* Fix missing taxonomy and observations after a failed database reset
* Fix broken thumbnails when tagging images that are still loading
* Fix refreshing observations without a username, which started downloading observations from all users
* Fix an error when looking up a taxon or observation ID that doesn't exist, and show a message for failed lookups
* Fix observation download starting after closing the welcome dialog, and show a message in the dialog if a download fails
* Fix missing older observations after changing to a different username
* Fix errors saving taxa and observations while the database is being reset
* Fix downloading photos for previously selected taxa and observations when quickly browsing through them
* Fix Darwin Core metadata from a previous observation or taxon remaining after re-tagging an image
* Support EXIF rotation
* Improve GUI responsiveness during searches, syncs, and other operations
* Improve image loading speed and memory usage
* Fix image downloads holding up other tasks, and the window freezing when closed during background tasks
* Show sharper images on high-DPI displays
* Add more keyboard navigation shortcuts for image gallery and the taxon and observation lists

## 0.9.2 (Unreleased)

* Fix `AttributeError` when writing metadata to a corrupted image file (missing None check)
* Fix fullscreen mode on macOS
* Fix error when observation has no taxon
* Fix error when observation has no `place_guess`
* Fix error when searching taxa by name
* Fix error when multiple `Taxon.preferred_common_name` values are present
* Fix error when entering special characters in taxon autocomplete search
* Fix empty results for some search sequences in taxon autocomplete search

## 0.9.1 (2026-03-07)

* Fix shared library paths in macOS pyinstaller package + DMG
* Fix incorrect XMP coordinates for Eastern hemisphere
* Fix shell autocomplete setup (`nt setup shell`) for non-Linux platforms
* Fix Tools > Reset database and add progress spinner
* Fix silently ignored errors during background observation sync
* Add support for python 3.14 with pip (previously only supported with uv)

## 0.9.0 (2026-03-01)
**UI:**
* Add details to observation page: identifications, comments, annotations, observation fields, and tags
* Startup:
  * Add welcome dialog for first launch to show observation download progress
  * Add (optional) locale selection to welcome dialog
  * Improve UI responsiveness and stability while background tasks are running
  * Improve performance of loading observations (both background download and UI updates)
  * Resume previously interrupted observation downloads
* Menus:
  * Add menu item to open app data/config dir (Tools > Open App Directory)
  * Add menu item to check for newer stable release (Help > Check for Updates)
  * Add menu item to submit a bug report (Help > Bug Report)
* QoL:
  * Add collapsible side panel for taxonomy search
  * Add icon on thumbnails to indicate pending/unwritten tags available
  * Add colored indicators on thumbnail metadata icons to show specific types of pending metadata changes (taxonomy/observation/geo/embedded tags/sidecar)
  * Update layout and scaling to accommodate smaller screens
  * Default to dark mode
  * Re-read `settings.yml` if manually changed on disk before opening settings menu
* Error handling:
  * Add icon and error text tooltip for images + metadata that failed to load (typically corrupt files)
  * Add global error handler hook to show dialog for unhandled exceptions

**CLI:**
* Add progress bars for `tag` and `refresh` commands
* Suppress exiv2 warnings about corrupt EXIF thumbnails (except in verbose mode)

**Packaging/Setup:**
* Data & dependencies:
  * Include locale data in PyInstaller packages
  * Update packaged taxonomy db with iNaturalist data from March 2026
  * Include database migrations for future SQLite db updates
  * Upgrade to Qt 6.10
  * Upgrade to python 3.13 (+ partial support for 3.14)
* Artifacts:
  * Build pacman package for Arch Linux
  * Build AppImage package for other Linux distros not covered by other formats (replaces snap package)
  * Include wheel in GitHub release artifacts (for pre-release testing)
  * Automate Windows installer build with Inno Setup (replaces Actual Installer)
* Packaging bugfixes:
  * Fix an issue recovering from a failed db setup
  * Fix issue with first-time installation on Windows
  * Fix PyPI package with unresolvable constraints when installed with pip
  * Fix Gatekeeper-related issues with macOS DMG image (but may still require manual un-quarantining; see [installation guide](https://naturtag.readthedocs.io/en/stable/installation.html))

**Other Bugfixes:**
* Fix several multithreading issues potentially leading to segfaults
* Fix cancelling queued background tasks on app exit (observation/taxon/image downloads, etc.)
* Fix issue with canceling other background tasks when canceling taxonomy load
* Fix missing common name at root of hierarchical keywords
* Fix missing subspecies in hierarchical keywords
* Fix handling malformed `file://` URIs where path is parsed as netloc

## 0.8.1 (2025-01-02)
* Minor fixes for packaging and first-time setup

## 0.8.0 (2024-10-10)
**UI:**
* Add tab for browsing user's observations
* When an observation is selected, show a summary of basic observation details on main screen
* Display observation count and leaf taxon count on taxon info cards
* Add support for displaying and searching common names in any language supported by iNaturalist.org
    * Uses the `locale` setting from settings menu
    * The packaged taxon DB only contains english names, but a full version can be downloaded [here](https://github.com/pyinat/naturtag/releases/download/untagged-e757223556c30fa118ba/taxonomy_full.tar.gz)
* Add dialog to prompt for username on first startup

**CLI:**
* Split CLI into subcommands:
  * `tag`: Main tagging features
  * `refresh`: Refresh tags for previously tagged images
  * `setup`: install shell completion + taxonomy database
* Add 3 verbosity levels (`nt -v[vv]`)
* Update `nt tag -p` to accept directories and glob patterns
* Add support for alternate XMP sidecar path format, if it already exists
* Support selecting a sidecar file directly (instead of via an associated image file)
* Support selecting any file type with an associated sidecar (e.g., for RAW image files)
  * Works with individual paths or glob patterns, but not for directories

**Metadata:**
* Add support for GPS positional accuracy
* Add support for alternate XMP sidecar path format, if it already exists (`basename.ext.xmp` instead of `basename.xmp`)
* In refresh mode, check for taxonomy changes and update tags with the new taxon (1:1 changes only)

**Database:**
* Update packaged taxonomy db with iNaturalist data from June 2024
* Include data for most commonly observed taxa with PyInstaller packages and platform-specific installers
* Pre-compute ancestor IDs, child IDs, iconic taxon, observation count, and leaf taxon count based
  on RG observations from GBIF export
* Preserve photo order when loading observations from db
* When updating taxon record from API, don't overwrite pre-computed stats with null values
* Add menu button to reset database (Tools > Reset database)

## 0.7.0 (2022-07-29)
* Rebuilt UI from scratch using Qt
* Build local taxon and observation database for partial online access and better performance
* Build local taxon text search database for fully offline (and much faster) taxon autocomplete
* Add CLI taxon autocomplete search
* Add fullscreen image viewer
* Add full bi-directional conversion between iNat API results and Darwin Core XMP metadata
* Add recent and favorite image directories
* Build Windows installer, macOS `.dmg`, and PyInstaller artifacts for all platforms
* Add GPS metadata
* Many performance improvements, bugfixes, etc.

## 0.6.0 (2021-06-16)
* Improved image drag-and-drop, and support recursively adding images from subdirectories
* Initial packaging with PyInstaller
* Add tab for user-observed taxa
* CLI improvements and options
* Add more data models and move these to pyinaturalist
* Add caching improvements and merge into requests-cache
* Add progress bar for loading taxon data and images
* Multithreading for better performance with loading taxon data and images
* Update to Kivy 2
* Improvements for docs, CI/project config, bugfixes, etc.

## 0.5.0 (2020-06-03)
* Add a full taxon search with filters and search results tab
* Add tabs for recently viewed, frequently, viewed, and favorite taxa
* Add context menus for local images
* Add keyboard shortcuts
* Add a thumbnail atlas
* Add a Taxon data model
* Performance improvements, bugfixes, etc.

## 0.4.0 (2020-05-25)
* Add scrollable list of taxon children and ancestors
* Add caching for API requests and thumbnails
* UI cleanup, bugfixes, docs

## 0.3.0 (2020-05-24)
* Add a taxon info display
* Add a basic taxon name search with autocomplete

## 0.2.0 (2020-05-19)
* Add a basic GUI made with Kivy

## 0.1.0 (2020-05-14)
* Initial release; CLI tool with basic tagging functionality

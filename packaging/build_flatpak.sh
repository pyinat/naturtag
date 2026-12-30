#!/usr/bin/env bash
# Build a Flatpak bundle from pyinstaller package
set -euo pipefail

SCRIPT_DIR=$(dirname "$(realpath "$0")")
ROOT_DIR=$(dirname "$SCRIPT_DIR")
DIST_DIR=$ROOT_DIR/dist
TARBALL=$ROOT_DIR/naturtag-linux.tar.gz
WORK_DIR=$ROOT_DIR/build/flatpak
BUILD_DIR=$WORK_DIR/app
REPO_DIR=$WORK_DIR/repo
STATE_DIR=$WORK_DIR/state
MANIFEST=$SCRIPT_DIR/org.pyinat.naturtag.yml
METAINFO=$DIST_DIR/org.pyinat.naturtag.metainfo.xml
FLATHUB_REPO=https://flathub.org/repo/flathub.flatpakrepo

if [ ! -f "$TARBALL" ]; then
    echo "Error: $TARBALL not found. Run 'just build-pyinstaller' first." >&2
    exit 1
fi

mkdir -p "$DIST_DIR" "$WORK_DIR"

# Set version and date
VERSION=$(python3 "$SCRIPT_DIR/get_version.py")
DATE=$(date -u +%Y-%m-%d)
sed "s|@VERSION@|$VERSION|g; s|@DATE@|$DATE|g" \
    "$SCRIPT_DIR/org.pyinat.naturtag.metainfo.xml" \
    > "$METAINFO"
appstreamcli validate --no-net "$METAINFO"

# Build Flatpak, installing the runtime + SDK specified in the manifest if needed
flatpak remote-add --user --if-not-exists flathub "$FLATHUB_REPO"
flatpak-builder \
    --user \
    --force-clean \
    --install-deps-from=flathub \
    --state-dir="$STATE_DIR" \
    --repo="$REPO_DIR" \
    "$BUILD_DIR" \
    "$MANIFEST"

# Smoke test; any missing shared libraries in the runtime should raise errors here
version_output=$(flatpak-builder --run --state-dir="$STATE_DIR" "$BUILD_DIR" "$MANIFEST" \
    env QT_QPA_PLATFORM=offscreen naturtag --version)
echo "$version_output"
grep -q 'naturtag v' <<< "$version_output"

# Export a single-file bundle that pulls the runtime from Flathub on install
flatpak build-bundle \
    --runtime-repo="$FLATHUB_REPO" \
    "$REPO_DIR" \
    "$DIST_DIR/naturtag.flatpak" \
    org.pyinat.naturtag

echo "Flatpak bundle created: $DIST_DIR/naturtag.flatpak"

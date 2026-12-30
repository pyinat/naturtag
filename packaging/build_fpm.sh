#!/usr/bin/env bash
# Build Linux packages with FPM
set -euo pipefail

SCRIPT_DIR=$(dirname "$(realpath "$0")")
ROOT_DIR=$(dirname "$SCRIPT_DIR")
ASSETS_DIR=$ROOT_DIR/assets
DIST_DIR=$ROOT_DIR/dist
PKG_DIR=$DIST_DIR/fpm
SRC_DIR=$DIST_DIR/naturtag

# Copy pyinstaller output, icon, and desktop file
rm -rf "$PKG_DIR"
mkdir -p "$PKG_DIR/opt"
mkdir -p "$PKG_DIR/usr/share/applications"
mkdir -p "$PKG_DIR/usr/share/icons/hicolor/scalable/apps"
cp -r "$SRC_DIR" "$PKG_DIR/opt/"
cp "$SCRIPT_DIR/naturtag.desktop" "$PKG_DIR/usr/share/applications/"
cp "$ASSETS_DIR/icons/logo.svg" "$PKG_DIR/usr/share/icons/hicolor/scalable/apps/naturtag.svg"

# Set file permissions
find "$PKG_DIR/opt/naturtag/" -type f -exec chmod 644 -- {} +
find "$PKG_DIR/opt/naturtag/" -type d -exec chmod 755 -- {} +
find "$PKG_DIR/usr/share" -type f -exec chmod 644 -- {} +
chmod +x "$PKG_DIR/opt/naturtag/naturtag"
chmod +x "$PKG_DIR/opt/naturtag/nt"

# Symlink executables into /usr/bin so they're available on PATH after install
mkdir -p "$PKG_DIR/usr/bin"
ln -s /opt/naturtag/naturtag "$PKG_DIR/usr/bin/naturtag"
ln -s /opt/naturtag/nt "$PKG_DIR/usr/bin/nt"

# Get app version from pyproject.toml (without syncing the environment)
app_version=$(uv version --short --project "$ROOT_DIR")
echo "Version: $app_version"

# Build deb, rpm, and pacman packages
cd "$SCRIPT_DIR"
fpm -C "$PKG_DIR" \
    --version "$app_version" \
    --output-type deb \
    --package "$DIST_DIR/naturtag.deb"
fpm -C "$PKG_DIR" \
    --version "$app_version" \
    --output-type rpm \
    --package "$DIST_DIR/naturtag.rpm"
fpm -C "$PKG_DIR" \
    --version "$app_version" \
    --output-type pacman \
    --package "$DIST_DIR/naturtag.pkg.tar.zst"

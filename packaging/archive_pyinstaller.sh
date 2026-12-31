#!/usr/bin/env bash
# Create a portable tar.gz archive of the PyInstaller output: dist/naturtag-<platform>.tar.gz
set -euo pipefail

SCRIPT_DIR=$(dirname "$(realpath "$0")")
ROOT_DIR=$(dirname "$SCRIPT_DIR")
DIST_DIR=$ROOT_DIR/dist

# Set platform name
OS=$(uname -s)
case "$OS" in
  Linux)                dist_name=linux ;;
  MINGW*|MSYS*|CYGWIN*) dist_name=windows ;;  # Windows via Git Bash / GitHub Actions runner
  Darwin)               dist_name=macos ;;
  *)                    echo "Unsupported platform: $OS" >&2; exit 1 ;;
esac

# Archive the app directory itself, so it extracts into naturtag/ (or naturtag.app/)
if [[ "$dist_name" == macos ]]; then
  tar_target=naturtag.app
else
  tar_target=naturtag
fi

tar -C "$DIST_DIR" -czvf "$DIST_DIR/naturtag-${dist_name}.tar.gz" "$tar_target"

#!/usr/bin/env bash
# Ad-hoc sign the macOS app bundle and all bundled libraries.
# Runs before archiving, so the portable tar.gz and the DMG contain the same signed app.
set -euo pipefail

ROOT_DIR=$(dirname "$(dirname "$(realpath "$0")")")
APP_PATH=$ROOT_DIR/dist/naturtag.app

if [[ ! -d "$APP_PATH" ]]; then
    echo "Error: $APP_PATH not found. Run PyInstaller first." >&2
    exit 1
fi

find "$APP_PATH" -name '*.dylib' -o -name '*.so' | while IFS= read -r lib; do
    codesign --force --sign - "$lib"
done
codesign --force --deep --sign - "$APP_PATH"
codesign --verify --verbose=2 "$APP_PATH"

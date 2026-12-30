#!/bin/sh
# Builds the Kodi add-on zip:  sh libreelec/tools/build_addon.sh   ->  dist/plugin.video.pymedia-<version>.zip
set -eu
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SRC="$ROOT/libreelec/kodi-addon"
mkdir -p "${1:-$ROOT/dist}"
OUT="$(cd "${1:-$ROOT/dist}" && pwd)"   # absolute: the zip step runs from another folder
VERSION="$(sed -n 's/.*<addon id="plugin.video.pymedia"[^>]*version="\([^"]*\)".*/\1/p' "$SRC/plugin.video.pymedia/addon.xml" | head -n 1)"
[ -n "$VERSION" ] || { echo "could not read the add-on version" >&2; exit 1; }
ZIP="$OUT/plugin.video.pymedia-$VERSION.zip"
rm -f "$ZIP"
find "$SRC" -name __pycache__ -type d -prune -exec rm -rf {} +
( cd "$SRC" && python3 - "$ZIP" <<'PY'
import os, sys, zipfile
with zipfile.ZipFile(sys.argv[1], "w", zipfile.ZIP_DEFLATED) as z:
    for base, dirs, files in os.walk("plugin.video.pymedia"):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for f in sorted(files):
            if not f.endswith(".pyc"):
                z.write(os.path.join(base, f))
PY
)
echo "$ZIP"

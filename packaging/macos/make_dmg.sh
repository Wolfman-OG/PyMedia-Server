#!/bin/bash
# Turn dist/PyMedia.app (made by PyInstaller) into a drag-to-Applications disk image.
# Run on macOS from the project root:   bash packaging/macos/make_dmg.sh
#
# Without an Apple Developer ID the app gets an "ad-hoc" signature, which Apple Silicon Macs require
# for any program to run. If the APPLE_SIGN_ID variable is set (e.g. "Developer ID Application: Name (TEAMID)")
# and that certificate is in the keychain, the app is properly signed instead.
set -euo pipefail
cd "$(dirname "$0")/../.."

APP="dist/PyMedia.app"
[ -d "$APP" ] || { echo "dist/PyMedia.app not found - run pyinstaller packaging/pymedia.spec first"; exit 1; }
VERSION=$(python3 -c "import re;print(re.search(r'__version__ = \"(.+)\"', open('pymedia/__init__.py').read())[1])")
ARCH="${PYMEDIA_ARCH:-$(uname -m)}"
case "$ARCH" in arm64) LABEL="AppleSilicon";; x86_64) LABEL="Intel";; *) LABEL="$ARCH";; esac

# remove extended attributes that break signing, then sign everything inside-out
xattr -cr "$APP"
if [ -n "${APPLE_SIGN_ID:-}" ]; then
    codesign --force --deep --options runtime --timestamp --sign "$APPLE_SIGN_ID" "$APP"
else
    codesign --force --deep --sign - "$APP"
fi
codesign --verify --deep --strict "$APP" && echo "signature OK"

STAGE=$(mktemp -d)
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
mkdir -p dist-installer
OUT="dist-installer/PyMedia-$VERSION-macOS-$LABEL.dmg"
rm -f "$OUT"
hdiutil create -volname "PyMedia $VERSION" -srcfolder "$STAGE" -ov -format UDZO "$OUT"
rm -rf "$STAGE"
echo "Built $OUT"

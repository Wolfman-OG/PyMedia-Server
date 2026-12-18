#!/bin/bash
# Build pymedia_<version>_all.deb from this source tree.
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION=$(python3 -c "import re;print(re.search(r'__version__ = \"(.+)\"', open('pymedia/__init__.py').read())[1])")
OUT="pymedia_${VERSION}_all.deb"
PKG=$(mktemp -d)/pymedia
trap 'rm -rf "$(dirname "$PKG")"' EXIT

install -d "$PKG/DEBIAN" "$PKG/opt/pymedia" "$PKG/usr/bin" "$PKG/lib/systemd/system" \
           "$PKG/usr/share/applications" "$PKG/usr/share/icons/hicolor/scalable/apps" "$PKG/usr/share/doc/pymedia"
cp -r pymedia desktop run.py requirements.txt README.md DEVELOPER_GUIDE.md "$PKG/opt/pymedia/"
find "$PKG/opt/pymedia" -name '__pycache__' -type d -prune -exec rm -rf {} +
install -m 755 packaging/pymedia packaging/pymedia-server packaging/pymedia-open-web "$PKG/usr/bin/"
install -m 644 packaging/pymedia@.service "$PKG/lib/systemd/system/"
install -m 644 packaging/pymedia-desktop.desktop packaging/pymedia-web.desktop "$PKG/usr/share/applications/"
install -m 644 pymedia/static/icon.svg "$PKG/usr/share/icons/hicolor/scalable/apps/pymedia.svg"
# PNG icons for menus that don't read SVG
for s in 48 64 128 256; do
    d="$PKG/usr/share/icons/hicolor/${s}x${s}/apps"; install -d "$d"
    QT_QPA_PLATFORM=offscreen python3 - "$s" "$d/pymedia.png" <<'PY'
import sys
from PySide6.QtGui import QGuiApplication, QImage, QPainter, QColor
from PySide6.QtSvg import QSvgRenderer
app = QGuiApplication([])
s = int(sys.argv[1]); img = QImage(s, s, QImage.Format_ARGB32); img.fill(QColor(0, 0, 0, 0))
p = QPainter(img); QSvgRenderer("pymedia/static/icon.svg").render(p); p.end(); img.save(sys.argv[2])
PY
done
install -m 644 README.md DEVELOPER_GUIDE.md "$PKG/usr/share/doc/pymedia/"
install -m 755 packaging/debian/postinst packaging/debian/prerm packaging/debian/postrm "$PKG/DEBIAN/"
SIZE=$(du -sk "$PKG" | cut -f1)
sed "s/@VERSION@/$VERSION/; s/@SIZE@/$SIZE/" packaging/debian/control > "$PKG/DEBIAN/control"
find "$PKG" -type d -exec chmod 755 {} +
find "$PKG/opt" -type f -exec chmod 644 {} +
chmod 755 "$PKG/opt/pymedia/run.py" "$PKG/opt/pymedia/desktop/pymedia_desktop.py"
dpkg-deb --root-owner-group -Zxz --build "$PKG" "$OUT" >/dev/null
echo "Built $OUT ($(du -h "$OUT" | cut -f1))"

#!/usr/bin/env python3
"""PyMedia desktop app: browse your libraries, play everything with mpv,
manage libraries, subtitles and settings. Talks to a PyMedia server (local or remote)."""
from __future__ import annotations

import locale
import os
import random
import re
import sys
import time
import webbrowser

import traceback
from functools import partial
from pathlib import Path
from urllib.parse import quote

import httpx
from PySide6.QtCore import QObject, QRunnable, QSettings, QSize, QSizeF, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QKeySequence, QPainter, QPixmap, QShortcut, QTextOption
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QGraphicsDropShadowEffect, QGraphicsScene, QGraphicsTextItem, QGraphicsView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QMenu, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QStackedWidget,
    QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

APP_NAME = "PyMedia"
ICON_PATHS = ["/usr/share/icons/hicolor/scalable/apps/pymedia.svg",
              os.path.join(getattr(sys, "_MEIPASS", "/nonexistent"), "pymedia", "static", "icon.svg"),
              os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "pymedia", "static", "icon.svg")]
KIND_ICON = {"movies": "🎬", "shows": "📺", "music": "🎵", "photos": "🖼️"}
ACCENT = "#f5a524"

STYLE = f"""
QWidget {{ background: #11141b; color: #e8eaf0; font-size: 14px; }}
QFrame#side {{ background: #1b1f2a; }}
QFrame#top {{ background: #1b1f2a; border-bottom: 1px solid #262b3a; }}
QListWidget#nav {{ background: #1b1f2a; border: 0; outline: 0; }}
QListWidget#nav::item {{ padding: 9px 10px; border-radius: 6px; color: #9aa1b2; }}
QListWidget#nav::item:selected {{ background: #242938; color: {ACCENT}; }}
QListWidget#nav::item:hover {{ background: #242938; color: #e8eaf0; }}
QListWidget {{ border: 0; outline: 0; }}
QListWidget#grid::item {{ border-radius: 8px; padding: 4px; }}
QListWidget#grid::item:selected, QListWidget#grid::item:hover {{ background: #242938; color: {ACCENT}; }}
QPushButton {{ background: #242938; border: 1px solid #39405a; border-radius: 6px; padding: 7px 14px; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton#primary {{ background: {ACCENT}; color: #1a1200; border-color: {ACCENT}; font-weight: bold; }}
QPushButton#danger {{ background: #e5484d; color: white; border-color: #e5484d; }}
QPushButton:disabled {{ color: #666; }}
QLineEdit, QComboBox, QSpinBox {{ background: #242938; border: 1px solid #333a4d; border-radius: 6px; padding: 6px 8px; }}
QComboBox QAbstractItemView {{ background: #242938; selection-background-color: {ACCENT}; selection-color: black; }}
QTableWidget {{ background: #11141b; border: 0; gridline-color: #232838; }}
QTableWidget::item:selected {{ background: #242938; color: {ACCENT}; }}
QHeaderView::section {{ background: #1b1f2a; border: 0; padding: 6px; color: #9aa1b2; }}
QSlider::groove:horizontal {{ height: 6px; background: #3a4052; border-radius: 3px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 3px; }}
QSlider::handle:horizontal {{ background: white; width: 14px; margin: -5px 0; border-radius: 7px; }}
QScrollArea {{ border: 0; }}
QTabBar::tab {{ background: #1b1f2a; padding: 6px 14px; border-radius: 12px; margin-right: 6px; }}
QTabBar::tab:selected {{ background: {ACCENT}; color: black; }}
QLabel, QCheckBox {{ background: transparent; }}
QLabel#muted {{ color: #9aa1b2; }}
QLabel#h1 {{ font-size: 26px; font-weight: bold; }}
QLabel#h2 {{ font-size: 18px; font-weight: bold; margin-top: 10px; }}
QFrame#panel {{ background: #1b1f2a; border-radius: 10px; }}
QFrame#bar {{ background: #0c0e13; border-top: 1px solid #2a3042; }}
QMenu {{ background: #242938; }} QMenu::item:selected {{ background: {ACCENT}; color: black; }}
"""


def fmt(t) -> str:
    t = max(0, int(t or 0))
    h, m, s = t // 3600, t % 3600 // 60, t % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def app_icon() -> QIcon:
    for p in ICON_PATHS:
        if os.path.exists(p):
            return QIcon(p)
    return QIcon()


# ---------------------------------------------------------------------------- networking

class ApiError(Exception):
    pass


class Api:
    def __init__(self, base: str, token: str | None) -> None:
        self.base = base.rstrip("/")
        self.token = token
        self.client = httpx.Client(timeout=httpx.Timeout(60, connect=5), trust_env=not self._local())

    def _local(self) -> bool:
        return any(h in self.base for h in ("://localhost", "://127.", "://[::1]"))

    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def call(self, method: str, path: str, body=None, timeout=None):
        try:
            r = self.client.request(method, self.base + path, json=body, headers=self.headers(),
                                    timeout=timeout or httpx.USE_CLIENT_DEFAULT)
        except httpx.ConnectError:
            raise ApiError(f"Can't reach the PyMedia server at {self.base}. Is it running?")
        except httpx.HTTPError as e:
            raise ApiError(str(e))
        if r.status_code >= 400:
            try:
                msg = r.json().get("detail")
            except ValueError:
                msg = r.text[:200]
            raise ApiError(msg or f"HTTP {r.status_code}")
        return r.json() if r.headers.get("content-type", "").startswith("application/json") else r.content

    def get(self, path):
        return self.call("GET", path)

    def post(self, path, body=None, timeout=None):
        return self.call("POST", path, body if body is not None else {}, timeout)

    def put(self, path, body):
        return self.call("PUT", path, body)

    def delete(self, path):
        return self.call("DELETE", path)

    def media_url(self, path: str, **params) -> str:
        q = "&".join(f"{k}={quote(str(v))}" for k, v in {**params, "token": self.token}.items())
        return f"{self.base}{path}{'&' if '?' in path else '?'}{q}"


class _Signals(QObject):
    done = Signal(object)
    failed = Signal(str)


class Task(QRunnable):
    def __init__(self, fn, ok=None, err=None) -> None:
        super().__init__()
        self.fn, self.sig = fn, _Signals()
        if ok:
            self.sig.done.connect(ok)
        self.sig.failed.connect(err or (lambda m: MainWindow.instance.toast(m)))

    def run(self) -> None:
        try:
            res = self.fn()
        except ApiError as e:
            self.sig.failed.emit(str(e))
            return
        except Exception as e:  # pragma: no cover
            traceback.print_exc()
            self.sig.failed.emit(f"{type(e).__name__}: {e}")
            return
        self.sig.done.emit(res)


def run_bg(fn, ok=None, err=None) -> None:
    t = Task(fn, ok, err)
    QThreadPool.globalInstance().start(t)
    _keep.add(t.sig)
    t.sig.done.connect(lambda *_: _keep.discard(t.sig))
    t.sig.failed.connect(lambda *_: _keep.discard(t.sig))


_keep: set = set()


class Images:
    """Loads artwork in the background and caches it."""
    cache: dict[str, QPixmap] = {}
    pending: dict[str, list] = {}

    @classmethod
    def load(cls, api: Api, path: str, cb) -> None:
        url = api.media_url(path)
        if url in cls.cache:
            cb(cls.cache[url])
            return
        if url in cls.pending:
            cls.pending[url].append(cb)
            return
        cls.pending[url] = [cb]

        def fetch():
            r = api.client.get(url, timeout=60)
            if r.status_code != 200:
                return None
            img = QImage()
            img.loadFromData(r.content)
            return img if not img.isNull() else None

        def done(img):
            pm = QPixmap.fromImage(img) if img is not None else QPixmap()
            if not pm.isNull():
                cls.cache[url] = pm
            for c in cls.pending.pop(url, []):
                try:
                    c(pm)
                except RuntimeError:
                    pass  # widget already deleted

        run_bg(fetch, done, lambda _m: cls.pending.pop(url, None))


def placeholder(w: int, h: int, text: str) -> QPixmap:
    pm = QPixmap(w, h)
    pm.fill(QColor("#242938"))
    p = QPainter(pm)
    f = QFont()
    f.setPointSize(int(min(w, h) / 5))
    p.setFont(f)
    p.setPen(QColor("#4a5168"))
    p.drawText(pm.rect(), Qt.AlignCenter, text)
    p.end()
    return pm


def cover(pm: QPixmap, w: int, h: int) -> QPixmap:
    if pm.isNull():
        return pm
    s = pm.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    x, y = (s.width() - w) // 2, (s.height() - h) // 2
    return s.copy(x, y, w, h)


def clear_layout(layout) -> None:
    while layout.count():
        it = layout.takeAt(0)
        if it.widget():
            it.widget().hide()
            it.widget().deleteLater()
        elif it.layout():
            clear_layout(it.layout())


# ---------------------------------------------------------------------------- dialogs

class LoginDialog(QDialog):
    def __init__(self, server: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Sign in to PyMedia")
        self.setMinimumWidth(380)
        self.result_data = None
        lay = QVBoxLayout(self)
        title = QLabel("PyMedia")
        title.setObjectName("h1")
        title.setAlignment(Qt.AlignCenter)
        lay.addWidget(title)
        self.hint = QLabel("Sign in to continue.")
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        form = QFormLayout()
        self.server = QLineEdit(server)
        self.user = QLineEdit()
        self.pw = QLineEdit()
        self.pw.setEchoMode(QLineEdit.Password)
        form.addRow("Server", self.server)
        form.addRow("Username", self.user)
        form.addRow("Password", self.pw)
        lay.addLayout(form)
        self.err = QLabel()
        self.err.setStyleSheet("color:#ff8a8d")
        self.err.setWordWrap(True)
        lay.addWidget(self.err)
        self.btn = QPushButton("Sign in")
        self.btn.setObjectName("primary")
        self.btn.clicked.connect(self.submit)
        lay.addWidget(self.btn)
        self.setup = False
        self.server.editingFinished.connect(self.check)
        self.pw.returnPressed.connect(self.submit)
        QTimer.singleShot(0, self.check)

    def check(self) -> None:
        try:
            st = Api(self.server.text().strip(), None).get("/api/status")
            self.setup = st["needs_setup"]
            self.hint.setText("Welcome! Create the admin account for this server." if self.setup else "Sign in to continue.")
            self.btn.setText("Create admin account" if self.setup else "Sign in")
            self.err.setText("" if st.get("ffmpeg", True) else "Note: FFmpeg is not installed on the server.")
        except ApiError as e:
            self.err.setText(str(e))

    def submit(self) -> None:
        api = Api(self.server.text().strip(), None)
        try:
            r = api.post("/api/auth/setup" if self.setup else "/api/auth/login",
                         {"username": self.user.text(), "password": self.pw.text()})
        except ApiError as e:
            self.err.setText(str(e))
            return
        self.result_data = (self.server.text().strip(), r["token"], r["user"])
        self.accept()


class FolderListWidget(QWidget):
    """List of folders with Add (folder picker) / Remove buttons."""

    def __init__(self, paths: list[str], local: bool) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.setMinimumHeight(110)
        for p in paths:
            self.list.addItem(p)
        lay.addWidget(self.list)
        row = QHBoxLayout()
        add = QPushButton("Add folder…")
        add.clicked.connect(self.add)
        typed = QPushButton("Type a path…")
        typed.clicked.connect(self.add_typed)
        rm = QPushButton("Remove")
        rm.clicked.connect(lambda: [self.list.takeItem(self.list.row(i)) for i in self.list.selectedItems()])
        row.addWidget(add)
        row.addWidget(typed)
        row.addWidget(rm)
        row.addStretch()
        lay.addLayout(row)
        if not local:
            note = QLabel("The server is on another computer: type paths as they appear on that computer.")
            note.setObjectName("muted")
            note.setWordWrap(True)
            lay.addWidget(note)
        self.local = local

    def add(self) -> None:
        if not self.local:
            return self.add_typed()
        d = QFileDialog.getExistingDirectory(self, "Choose a media folder", os.path.expanduser("~"))
        if d:
            self.list.addItem(d)

    def add_typed(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Folder path")
        l = QVBoxLayout(dlg)
        e = QLineEdit()
        e.setPlaceholderText("/home/you/Videos/Movies")
        l.addWidget(e)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        l.addWidget(bb)
        if dlg.exec() and e.text().strip():
            self.list.addItem(e.text().strip())

    def paths(self) -> list[str]:
        return [self.list.item(i).text() for i in range(self.list.count())]


class LibraryDialog(QDialog):
    def __init__(self, api: Api, lib: dict | None, parent=None) -> None:
        super().__init__(parent)
        self.api, self.lib = api, lib
        self.setWindowTitle("Edit library" if lib else "Add library")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.kind = QComboBox()
        for k, t in (("movies", "Movies"), ("shows", "TV shows"), ("music", "Music"), ("photos", "Photos")):
            self.kind.addItem(f"{KIND_ICON[k]}  {t}", k)
        self.name = QLineEdit(lib["name"] if lib else "Movies")
        if lib:
            self.kind.setCurrentIndex(self.kind.findData(lib["kind"]))
            self.kind.setEnabled(False)
        self.kind.currentIndexChanged.connect(self._auto_name)
        form.addRow("Type", self.kind)
        form.addRow("Name", self.name)
        lay.addLayout(form)
        lay.addWidget(QLabel("Folders"))
        self.folders = FolderListWidget(lib["paths"] if lib else [], api._local())
        lay.addWidget(self.folders)
        self.err = QLabel()
        self.err.setStyleSheet("color:#ff8a8d")
        self.err.setWordWrap(True)
        lay.addWidget(self.err)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _auto_name(self) -> None:
        if self.name.text() in ("", "Movies", "TV Shows", "Music", "Photos"):
            self.name.setText({"movies": "Movies", "shows": "TV Shows", "music": "Music", "photos": "Photos"}[self.kind.currentData()])

    def save(self) -> None:
        body = {"name": self.name.text(), "kind": self.kind.currentData(), "paths": self.folders.paths()}
        try:
            if self.lib:
                self.api.put(f"/api/libraries/{self.lib['id']}", body)
            else:
                self.api.post("/api/libraries", body)
        except ApiError as e:
            self.err.setText(str(e))
            return
        self.accept()


class SubtitleSearchDialog(QDialog):
    def __init__(self, api: Api, item_id: int, langs: list[str], parent=None) -> None:
        super().__init__(parent)
        self.api, self.item_id = api, item_id
        self.downloaded: list[int] = []
        self.setWindowTitle("Find subtitles online")
        self.resize(760, 480)
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Languages"))
        self.langs = QLineEdit(", ".join(langs))
        row.addWidget(self.langs, 1)
        go = QPushButton("Search")
        go.setObjectName("primary")
        go.clicked.connect(self.search)
        row.addWidget(go)
        lay.addLayout(row)
        self.status = QLabel("Searching…")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Lang", "Release", "Source", "Downloads", ""])
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        lay.addWidget(self.table, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.accept)
        lay.addWidget(bb)
        self.results: list[dict] = []
        QTimer.singleShot(0, self.search)

    def search(self) -> None:
        self.status.setText("Searching…")
        self.table.setRowCount(0)
        langs = [l for l in self.langs.text().replace(",", " ").split() if l]
        run_bg(lambda: self.api.post(f"/api/items/{self.item_id}/subtitles/search", {"languages": langs}, timeout=120),
               self.show_results, self.status.setText)

    def show_results(self, r) -> None:
        self.results = r["results"]
        msg = "  ".join(r["errors"])
        self.status.setText(msg or (f"{len(self.results)} found" if self.results else "No subtitles found."))
        self.table.setRowCount(len(self.results))
        for i, x in enumerate(self.results):
            extra = (" · exact file match" if x["hash_match"] else "") + (" · SDH" if x["hearing_impaired"] else "")
            self.table.setItem(i, 0, QTableWidgetItem(x["lang"].upper()))
            self.table.setItem(i, 1, QTableWidgetItem(x["name"] + extra))
            self.table.setItem(i, 2, QTableWidgetItem("OpenSubtitles" if x["provider"] == "opensubtitles" else "Podnapisi"))
            self.table.setItem(i, 3, QTableWidgetItem(str(x["downloads"])))
            b = QPushButton("Download")
            b.clicked.connect(partial(self.download, i, b))
            self.table.setCellWidget(i, 4, b)

    def download(self, i: int, btn: QPushButton) -> None:
        btn.setEnabled(False)
        btn.setText("…")

        def ok(r):
            btn.setText("✓ Added")
            self.downloaded.append(r["id"])

        def bad(m):
            btn.setText("Failed")
            self.status.setText(m)

        run_bg(lambda: self.api.post(f"/api/items/{self.item_id}/subtitles/download", self.results[i], timeout=120), ok, bad)


class ArtworkDialog(QDialog):
    """Pick a poster / background / album cover: online choices, pictures in the folder,
    video frames, or an image file of your own."""

    def __init__(self, api: Api, target: str, tid: int, art: str, parent=None) -> None:
        super().__init__(parent)
        self.api, self.target, self.tid, self.art = api, target, tid, art
        self.changed = False
        what = {"poster": "poster", "backdrop": "background", "cover": "cover"}[art]
        self.what = what
        self.setWindowTitle(f"Choose a {what}")
        self.resize(980, 640)
        lay = QVBoxLayout(self)
        lay.addWidget(label("Double-click a picture to use it. Pictures you choose stay until you click “Use automatic”.", "muted", True))
        row = QHBoxLayout()
        up = QPushButton("Upload an image…")
        up.clicked.connect(self.upload)
        auto = QPushButton("Use automatic")
        auto.clicked.connect(self.reset)
        row.addWidget(up)
        row.addWidget(auto)
        row.addStretch()
        self.status = label("Looking for pictures…", "muted")
        row.addWidget(self.status)
        lay.addLayout(row)
        w, h = {"poster": (150, 225), "backdrop": (256, 144), "cover": (170, 170)}[art]
        self.cell = (w, h)
        self.grid = QListWidget()
        self.grid.setObjectName("grid")
        self.grid.setViewMode(QListWidget.IconMode)
        self.grid.setResizeMode(QListWidget.Adjust)
        self.grid.setMovement(QListWidget.Static)
        self.grid.setIconSize(QSize(w, h))
        self.grid.setGridSize(QSize(w + 18, h + 42))
        self.grid.setWordWrap(True)
        self.grid.itemDoubleClicked.connect(self.choose)
        lay.addWidget(self.grid, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.cands: list[dict] = []
        run_bg(lambda: api.get(f"/api/art/{target}/{tid}/candidates?type={art}"), self.show_cands, self.status.setText)

    def show_cands(self, d) -> None:
        self.cands = d["candidates"]
        msg = " ".join(d["errors"])
        self.status.setText(msg or (f"{len(self.cands)} pictures" if self.cands else "Nothing found online. You can upload your own."))
        w, h = self.cell
        for i, c in enumerate(self.cands):
            it = QListWidgetItem(QIcon(placeholder(w, h, "…")), c["source"])
            it.setData(Qt.UserRole, i)
            self.grid.addItem(it)

            def done(pm, it=it):
                try:
                    if not pm.isNull():
                        it.setIcon(QIcon(cover(pm, w, h)))
                except RuntimeError:
                    pass
            Images.load(self.api, c["preview"], done)

    def choose(self, it: QListWidgetItem) -> None:
        c = self.cands[it.data(Qt.UserRole)]
        self.status.setText("Saving…")

        def ok(_r):
            self.changed = True
            self.accept()
        run_bg(lambda: self.api.post(f"/api/art/{self.target}/{self.tid}", {"url": c["url"], "type": self.art}, timeout=60),
               ok, self.status.setText)

    def upload(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Choose an image", os.path.expanduser("~/Pictures"),
                                           "Images (*.jpg *.jpeg *.png *.webp *.bmp)")
        if not f:
            return
        api = self.api

        def send():
            with open(f, "rb") as fh:
                r = api.client.post(f"{api.base}/api/art/{self.target}/{self.tid}/upload", params={"type": self.art},
                                    files={"file": (os.path.basename(f), fh, "application/octet-stream")}, headers=api.headers())
            if r.status_code >= 400:
                raise ApiError(r.json().get("detail", "Upload failed"))
            return True

        def ok(_r):
            self.changed = True
            self.accept()
        self.status.setText("Uploading…")
        run_bg(send, ok, self.status.setText)

    def reset(self) -> None:
        def ok(_r):
            self.changed = True
            self.accept()
        self.status.setText("Looking up automatic artwork…")
        run_bg(lambda: self.api.call("DELETE", f"/api/art/{self.target}/{self.tid}?type={self.art}", timeout=120), ok, self.status.setText)


class MatchDialog(QDialog):
    """Fix match: search the online databases and choose the right movie or show."""

    def __init__(self, api: Api, target: str, tid: int, parent=None) -> None:
        super().__init__(parent)
        self.api, self.target, self.tid = api, target, tid
        self.changed = False
        self.setWindowTitle("Fix match")
        self.resize(820, 600)
        lay = QVBoxLayout(self)
        lay.addWidget(label(f"Search for the right {'show' if target == 'show' else 'movie'} and pick it. "
                            "Its poster and information replace the current ones.", "muted", True))
        row = QHBoxLayout()
        self.q = QLineEdit()
        self.q.setPlaceholderText("Title")
        self.q.returnPressed.connect(self.search)
        self.year = QLineEdit()
        self.year.setPlaceholderText("Year")
        self.year.setFixedWidth(80)
        go = QPushButton("Search")
        go.setObjectName("primary")
        go.clicked.connect(lambda: self.search())
        row.addWidget(self.q, 1)
        row.addWidget(self.year)
        row.addWidget(go)
        lay.addLayout(row)
        self.status = label("Searching…", "muted", True)
        lay.addWidget(self.status)
        self.list = QListWidget()
        self.list.setIconSize(QSize(54, 80))
        self.list.setWordWrap(True)
        self.list.itemDoubleClicked.connect(self.choose)
        lay.addWidget(self.list, 1)
        row2 = QHBoxLayout()
        row2.addStretch()
        use = QPushButton("Use selected")
        use.setObjectName("primary")
        use.clicked.connect(lambda: self.list.currentItem() and self.choose(self.list.currentItem()))
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        row2.addWidget(use)
        row2.addWidget(close)
        lay.addLayout(row2)
        self.results: list[dict] = []
        self.search(first=True)

    def search(self, first: bool = False) -> None:
        self.status.setText("Searching…")
        self.list.clear()
        qs = "" if first else f"?q={quote(self.q.text())}" + (f"&year={self.year.text()}" if self.year.text().isdigit() else "")
        run_bg(lambda: self.api.get(f"/api/match/{self.target}/{self.tid}{qs}"), self.show_results, self.status.setText)

    def show_results(self, d) -> None:
        if not self.q.text():
            self.q.setText(d["query"])
        self.results = d["results"]
        self.status.setText(" ".join(d["errors"]) or ("Double-click the right one." if self.results else
                                                     "Nothing found. Try a shorter title or remove the year."))
        for i, r in enumerate(self.results):
            text = f"{r['title']} ({r.get('year') or '?'})  ·  {r['source_label']}" + ("  ·  current match" if r.get("current") else "")
            if r.get("overview"):
                text += "\n" + r["overview"][:200]
            it = QListWidgetItem(QIcon(placeholder(54, 80, "🎬")), text)
            it.setData(Qt.UserRole, i)
            self.list.addItem(it)
            if r.get("preview"):
                Images.load(self.api, r["preview"], lambda pm, it=it: not pm.isNull() and it.setIcon(QIcon(cover(pm, 54, 80))))

    def choose(self, it: QListWidgetItem) -> None:
        r = self.results[it.data(Qt.UserRole)]
        self.status.setText(f"Loading {r['title']}…")

        def ok(_x):
            self.changed = True
            self.accept()
        run_bg(lambda: self.api.post(f"/api/match/{self.target}/{self.tid}", {"source": r["source"], "id": r["id"]}, timeout=180),
               ok, self.status.setText)


class PhotoViewer(QDialog):
    def __init__(self, api: Api, photos: list[dict], index: int, parent=None) -> None:
        super().__init__(parent)
        self.api, self.photos, self.i = api, photos, index
        self.setWindowTitle("Photos")
        self.setStyleSheet("background:black")
        self.resize(1200, 800)
        lay = QVBoxLayout(self)
        self.label = QLabel()
        self.label.setAlignment(Qt.AlignCenter)
        self.label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        lay.addWidget(self.label, 1)
        row = QHBoxLayout()
        prev = QPushButton("❮")
        nxt = QPushButton("❯")
        prev.clicked.connect(lambda: self.step(-1))
        nxt.clicked.connect(lambda: self.step(1))
        self.cap = QLabel()
        self.cap.setAlignment(Qt.AlignCenter)
        self.cap.setObjectName("muted")
        row.addWidget(prev)
        row.addWidget(self.cap, 1)
        row.addWidget(nxt)
        lay.addLayout(row)
        self.pm = QPixmap()
        QShortcut(QKeySequence(Qt.Key_Right), self, lambda: self.step(1))
        QShortcut(QKeySequence(Qt.Key_Left), self, lambda: self.step(-1))
        QShortcut(QKeySequence(Qt.Key_F), self, lambda: self.showNormal() if self.isFullScreen() else self.showFullScreen())
        self.show_photo()

    def step(self, d: int) -> None:
        self.i = (self.i + d) % len(self.photos)
        self.show_photo()

    def show_photo(self) -> None:
        p = self.photos[self.i]
        self.cap.setText(f"{p['title']} · {p.get('taken_at') or ''} · {self.i + 1}/{len(self.photos)}")
        self.label.setText("Loading…")
        want = self.i

        def done(pm):
            if want == self.i:
                self.pm = pm
                self.rescale()

        Images.load(self.api, f"/api/items/{p['id']}/image", done)

    def rescale(self) -> None:
        if not self.pm.isNull():
            self.label.setPixmap(self.pm.scaled(self.label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self.rescale()


# ---------------------------------------------------------------------------- playback engines
#
# The player and the music bar talk to an "engine" with one small interface, so the same
# controls work with either:
#   * MpvEngine - libmpv (Linux; plays everything, best subtitle support)
#   * QtEngine  - Qt Multimedia with its built-in FFmpeg (Windows and macOS, or Linux without libmpv)
#
# Signals: time(float s), duration(float s), paused(bool), tracks(list[dict]), ended(), loaded()
# Track dicts follow mpv's track-list: {id, type: "audio"|"sub", lang, title, codec, selected, external}

def engine_kind() -> str:
    """Which playback engine to use: PYMEDIA_PLAYER=mpv|qt overrides the automatic choice."""
    want = os.environ.get("PYMEDIA_PLAYER", "").lower()
    if want in ("mpv", "qt"):
        return want
    if sys.platform.startswith("linux"):
        try:
            import importlib
            importlib.import_module("mpv")  # loads libmpv; fails if it isn't installed
            return "mpv"
        except Exception:
            pass
    return "qt"


class Engine(QObject):
    time = Signal(float)
    duration = Signal(float)
    paused = Signal(bool)
    tracks = Signal(list)
    ended = Signal()
    loaded = Signal()
    failed = Signal(str)
    clicked = Signal()
    double_clicked = Signal()
    moved = Signal()

    def widget(self) -> QWidget | None:
        return None


class VideoSurface(QWidget):
    double_clicked = Signal()
    clicked = Signal()
    moved = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setAttribute(Qt.WA_DontCreateNativeAncestors)
        self.setAttribute(Qt.WA_NativeWindow)
        self.setStyleSheet("background: black")
        self.setMouseTracking(True)

    def mouseDoubleClickEvent(self, e) -> None:
        self.double_clicked.emit()

    def mouseReleaseEvent(self, e) -> None:
        self.clicked.emit()

    def mouseMoveEvent(self, e) -> None:
        self.moved.emit()


def make_mpv(wid: int | None, **opts):
    import mpv  # python-mpv; needs libmpv
    locale.setlocale(locale.LC_NUMERIC, "C")  # libmpv requires this
    kw = dict(input_default_bindings=False, input_vo_keyboard=False, osc=False, keep_open="yes", hr_seek="yes",
              ytdl=False, hwdec="auto-safe", log_handler=None)
    if wid is not None:
        kw["wid"] = str(wid)
    else:
        kw["vid"] = "no"
    if os.environ.get("PYMEDIA_MPV_VO"):
        kw["vo"] = os.environ["PYMEDIA_MPV_VO"]
        kw["ao"] = os.environ.get("PYMEDIA_MPV_AO", "null")
    kw.update(opts)
    return mpv.MPV(**kw)


class MpvEngine(Engine):
    def __init__(self, video: bool, sub_langs: list[str] | None = None) -> None:
        super().__init__()
        self.video = video
        self.sub_langs = sub_langs or []
        self.mpv = None
        self.pending_start = 0.0
        self.surface = VideoSurface() if video else None
        if self.surface:
            self.surface.clicked.connect(self.clicked)
            self.surface.double_clicked.connect(self.double_clicked)
            self.surface.moved.connect(self.moved)

    def widget(self):
        return self.surface

    def _ensure(self) -> None:
        if self.mpv is not None:
            return
        if self.video:
            self.mpv = make_mpv(int(self.surface.winId()), slang=",".join(self.sub_langs), sub_auto="no", alang="",
                                network_timeout=30, cache="yes")
        else:
            self.mpv = make_mpv(None)
        m = self.mpv
        m.observe_property("time-pos", lambda _n, v: v is not None and self.time.emit(float(v)))
        m.observe_property("duration", lambda _n, v: v is not None and self.duration.emit(float(v)))
        m.observe_property("pause", lambda _n, v: self.paused.emit(bool(v)))
        m.observe_property("track-list", lambda _n, v: self.tracks.emit(list(v or [])))
        m.observe_property("eof-reached", lambda _n, v: v and self.ended.emit())

        @m.event_callback("file-loaded")
        def _loaded(_ev):
            if self.pending_start:
                try:
                    m.seek(self.pending_start, "absolute", "exact")
                except Exception:
                    pass
                self.pending_start = 0
            self.loaded.emit()

    def load(self, url: str, start: float = 0) -> None:
        self._ensure()
        self.pending_start = start
        self.mpv.pause = False
        self.mpv.play(url)

    def is_paused(self) -> bool:
        return bool(self.mpv and self.mpv.pause)

    def set_paused(self, p: bool) -> None:
        if self.mpv:
            self.mpv.pause = p

    def position(self) -> float:
        return float(self.mpv.time_pos or 0) if self.mpv else 0.0

    def seek(self, t: float, relative: bool = False) -> None:
        if self.mpv:
            if relative:
                self.mpv.seek(t, "relative")
            else:
                self.mpv.seek(max(0, t), "absolute", "exact")

    def set_volume(self, v: int) -> None:
        if self.mpv:
            self.mpv.volume = v

    def set_sub(self, sid) -> None:
        if self.mpv:
            self.mpv.sid = sid

    def set_audio(self, aid) -> None:
        if self.mpv:
            self.mpv.aid = aid

    def add_sub(self, raw_url: str, vtt_url: str, title: str, lang: str, select: bool) -> None:
        if self.mpv:
            self.mpv.command("sub-add", raw_url, "select" if select else "auto", title, lang)

    def stop(self) -> None:
        if self.mpv:
            self.mpv.command("stop")

    def terminate(self) -> None:
        if self.mpv:
            self.mpv.terminate()
            self.mpv = None


def parse_vtt(text: str) -> list[tuple[float, float, str]]:
    """WebVTT -> [(start, end, text)] for drawing subtitles ourselves."""
    def secs(ts: str) -> float:
        parts = ts.replace(",", ".").split(":")
        if len(parts) == 2:
            parts = ["0"] + parts
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    cues = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        lines = [l for l in block.split("\n") if l.strip()]
        for i, l in enumerate(lines):
            if "-->" in l:
                a, b = l.split("-->")[:2]
                try:
                    start, end = secs(a.strip()), secs(b.strip().split(" ")[0])
                except (ValueError, IndexError):
                    break
                body = "\n".join(lines[i + 1:])
                cues.append((start, end, body))
                break
    cues.sort()
    return cues


class _VideoView(QGraphicsView):
    clicked = Signal()
    double_clicked = Signal()
    moved = Signal()
    resized = Signal()

    def __init__(self, scene) -> None:
        super().__init__(scene)
        self.setStyleSheet("background: black; border: 0")
        self.setBackgroundBrush(QColor("black"))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.NoFrame)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.NoFocus)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self.resized.emit()

    def mouseReleaseEvent(self, e) -> None:
        self.clicked.emit()

    def mouseDoubleClickEvent(self, e) -> None:
        self.double_clicked.emit()

    def mouseMoveEvent(self, e) -> None:
        self.moved.emit()


class QtEngine(Engine):
    """Qt Multimedia (its FFmpeg backend plays MKV, AVI, HEVC, AC3 ...). Subtitle files from the
    server are drawn by us on top of the picture; subtitle tracks inside the file are shown by Qt."""

    def __init__(self, video: bool, api_getter=None) -> None:
        super().__init__()
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        self.api_getter = api_getter
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.pending_start = 0.0
        self.was_loaded = False
        self.externals: list[dict] = []   # {title, lang, cues}
        self.active_ext = -1
        self.view = None
        if video:
            from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
            self.scene = QGraphicsScene(self)
            self.item = QGraphicsVideoItem()
            self.scene.addItem(self.item)
            self.player.setVideoOutput(self.item)
            self.sub_item = QGraphicsTextItem()
            self.sub_item.setDefaultTextColor(QColor("white"))
            self.sub_item.setZValue(10)
            shadow = QGraphicsDropShadowEffect()
            shadow.setBlurRadius(8)
            shadow.setOffset(0, 0)
            shadow.setColor(QColor("black"))
            self.sub_item.setGraphicsEffect(shadow)
            self.scene.addItem(self.sub_item)
            self.view = _VideoView(self.scene)
            self.view.resized.connect(self._layout)
            self.view.clicked.connect(self.clicked)
            self.view.double_clicked.connect(self.double_clicked)
            self.view.moved.connect(self.moved)
            self.item.nativeSizeChanged.connect(lambda _s: self._layout())
        p = self.player
        p.positionChanged.connect(self._on_pos)
        p.durationChanged.connect(lambda ms: ms > 0 and self.duration.emit(ms / 1000))
        p.playbackStateChanged.connect(lambda st: self.paused.emit(st != QMediaPlayer.PlayingState))
        p.mediaStatusChanged.connect(self._on_status)
        p.tracksChanged.connect(self._emit_tracks)
        p.activeTracksChanged.connect(self._emit_tracks)
        p.errorOccurred.connect(lambda _e, msg: msg and self.failed.emit(msg))

    def widget(self):
        return self.view

    def _layout(self) -> None:
        if not self.view:
            return
        r = self.view.viewport().rect()
        self.scene.setSceneRect(0, 0, r.width(), r.height())
        self.item.setSize(QSizeF(r.width(), r.height()))
        self.item.setPos(0, 0)
        self._place_sub()

    def _place_sub(self) -> None:
        if not self.view:
            return
        r = self.view.viewport().rect()
        f = self.sub_item.font()
        f.setPointSizeF(max(14, r.height() / 26))
        self.sub_item.setFont(f)
        self.sub_item.setTextWidth(r.width() * 0.9)
        doc = self.sub_item.document()
        doc.setDefaultTextOption(QTextOption(Qt.AlignHCenter))
        h = self.sub_item.boundingRect().height()
        self.sub_item.setPos(r.width() * 0.05, r.height() - h - r.height() * 0.06)

    def load(self, url: str, start: float = 0) -> None:
        self.externals, self.active_ext = [], -1
        self.sub_item.setPlainText("") if self.view else None
        self.pending_start = start
        self.was_loaded = False
        self.player.setSource(QUrl(url))
        self.player.play()

    def _on_status(self, st) -> None:
        from PySide6.QtMultimedia import QMediaPlayer
        if st in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia) and not self.was_loaded:
            self.was_loaded = True
            if self.pending_start:
                self.player.setPosition(int(self.pending_start * 1000))
                self.pending_start = 0
            self.loaded.emit()
            self._emit_tracks()
        elif st == QMediaPlayer.EndOfMedia:
            self.ended.emit()
        elif st == QMediaPlayer.InvalidMedia:
            self.failed.emit(self.player.errorString() or "This file can't be played")

    def _on_pos(self, ms: int) -> None:
        t = ms / 1000
        self.time.emit(t)
        if self.view and 0 <= self.active_ext < len(self.externals):
            text = ""
            for a, b, body in self.externals[self.active_ext]["cues"]:
                if a <= t < b:
                    text = body
                    break
                if a > t:
                    break
            html = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            html = re.sub(r"&lt;(/?)(i|b|u)&gt;", r"<\1\2>", html).replace("\n", "<br>")
            if html != getattr(self, "_last_sub", None):
                self._last_sub = html
                self.sub_item.setHtml(html)
                self._place_sub()

    @staticmethod
    def _meta(md) -> tuple[str, str, str]:
        from PySide6.QtCore import QLocale
        from PySide6.QtMultimedia import QMediaMetaData
        lang = md.value(QMediaMetaData.Language)
        code = ""
        try:
            if lang is not None and lang != QLocale.AnyLanguage:
                code = QLocale.languageToCode(lang)
        except Exception:
            code = ""
        title = md.value(QMediaMetaData.Title) or ""
        codec = md.stringValue(QMediaMetaData.Description) if hasattr(md, "stringValue") else ""
        return code, str(title), codec or ""

    def _emit_tracks(self, *_a) -> None:
        p = self.player
        out = []
        active_a, active_s = p.activeAudioTrack(), p.activeSubtitleTrack()
        for i, md in enumerate(p.audioTracks()):
            lang, title, _c = self._meta(md)
            out.append({"id": f"a{i}", "type": "audio", "lang": lang, "title": title or f"Audio {i + 1}",
                        "selected": i == active_a})
        for i, md in enumerate(p.subtitleTracks()):
            lang, title, _c = self._meta(md)
            out.append({"id": f"e{i}", "type": "sub", "lang": lang, "title": title or f"Track {i + 1}",
                        "selected": i == active_s and self.active_ext < 0})
        for i, x in enumerate(self.externals):
            out.append({"id": f"x{i}", "type": "sub", "lang": x["lang"], "title": x["title"], "external": True,
                        "selected": i == self.active_ext})
        self.tracks.emit(out)

    def is_paused(self) -> bool:
        from PySide6.QtMultimedia import QMediaPlayer
        return self.player.playbackState() != QMediaPlayer.PlayingState

    def set_paused(self, p: bool) -> None:
        self.player.pause() if p else self.player.play()

    def position(self) -> float:
        return self.player.position() / 1000

    def seek(self, t: float, relative: bool = False) -> None:
        target = self.position() + t if relative else t
        self.player.setPosition(int(max(0, target) * 1000))

    def set_volume(self, v: int) -> None:
        self.audio.setVolume(min(1.0, v / 100))

    def set_sub(self, sid) -> None:
        if sid in (None, "no"):
            self.player.setActiveSubtitleTrack(-1)
            self.active_ext = -1
        elif str(sid).startswith("e"):
            self.active_ext = -1
            self.player.setActiveSubtitleTrack(int(str(sid)[1:]))
        elif str(sid).startswith("x"):
            self.player.setActiveSubtitleTrack(-1)
            self.active_ext = int(str(sid)[1:])
        if self.view:
            self._last_sub = None
            self.sub_item.setPlainText("")
        self._emit_tracks()

    def set_audio(self, aid) -> None:
        if str(aid).startswith("a"):
            self.player.setActiveAudioTrack(int(str(aid)[1:]))

    def add_sub(self, raw_url: str, vtt_url: str, title: str, lang: str, select: bool) -> None:
        entry = {"title": title, "lang": lang, "cues": []}
        self.externals.append(entry)
        n = len(self.externals) - 1
        api = self.api_getter() if self.api_getter else None

        def fetch():
            r = (api.client if api else httpx).get(vtt_url, timeout=60)
            r.raise_for_status()
            return parse_vtt(r.text)

        def done(cues):
            entry["cues"] = cues
        run_bg(fetch, done, lambda _m: None)
        if select or (self.active_ext < 0 and self.player.activeSubtitleTrack() < 0 and lang in (getattr(self, "pref_langs", []) or [])[:1]):
            self.player.setActiveSubtitleTrack(-1)
            self.active_ext = n
        self._emit_tracks()

    def stop(self) -> None:
        self.player.stop()
        self.player.setSource(QUrl())
        if self.view:
            self.sub_item.setPlainText("")

    def terminate(self) -> None:
        self.stop()


def make_engine(video: bool, win) -> Engine:
    if engine_kind() == "mpv":
        return MpvEngine(video, win.sub_langs)
    e = QtEngine(video, lambda: win.api)
    e.pref_langs = win.sub_langs
    return e


class PlayerPage(QWidget):
    closed = Signal()

    def __init__(self, win: "MainWindow") -> None:
        super().__init__()
        self.win = win
        self.item: dict | None = None
        self.engine: Engine | None = None
        self.duration = 0.0
        self.pos = 0.0
        self.dragging = False
        self.ignore_track_change = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.lay = lay
        top = QHBoxLayout()
        top.setContentsMargins(10, 6, 10, 6)
        back = QPushButton("✕ Close")
        back.clicked.connect(self.stop)
        self.title = QLabel()
        self.title.setStyleSheet("font-size:16px")
        top.addWidget(back)
        top.addWidget(self.title, 1)
        self.top_bar = QFrame()
        self.top_bar.setLayout(top)
        lay.addWidget(self.top_bar)
        self.video_slot = QVBoxLayout()
        self.video_slot.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(self.video_slot, 1)
        self.controls = QFrame()
        self.controls.setObjectName("bar")
        cl = QVBoxLayout(self.controls)
        cl.setContentsMargins(12, 6, 12, 8)
        self.seek = QSlider(Qt.Horizontal)
        self.seek.setRange(0, 1000)
        self.seek.sliderPressed.connect(lambda: setattr(self, "dragging", True))
        self.seek.sliderReleased.connect(self._seek_release)
        cl.addWidget(self.seek)
        row = QHBoxLayout()
        self.play_btn = QPushButton("⏸")
        self.play_btn.clicked.connect(self.toggle_pause)
        b10 = QPushButton("↺ 10")
        b10.clicked.connect(lambda: self.seek_rel(-10))
        f30 = QPushButton("30 ↻")
        f30.clicked.connect(lambda: self.seek_rel(30))
        self.time_lbl = QLabel("0:00 / 0:00")
        self.next_btn = QPushButton("Next episode ⏭")
        self.next_btn.clicked.connect(self.play_next)
        self.audio_box = QComboBox()
        self.audio_box.setToolTip("Audio track")
        self.audio_box.activated.connect(self._audio_changed)
        self.sub_box = QComboBox()
        self.sub_box.setToolTip("Subtitles")
        self.sub_box.setMinimumWidth(200)
        self.sub_box.activated.connect(self._sub_changed)
        find = QPushButton("Find subtitles…")
        find.clicked.connect(self.find_subs)
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(0, 130 if engine_kind() == "mpv" else 100)
        self.vol.setValue(100)
        self.vol.setFixedWidth(90)
        self.vol.valueChanged.connect(lambda v: self.engine and self.engine.set_volume(v))
        full = QPushButton("⛶")
        full.setToolTip("Full screen (F)")
        full.clicked.connect(self.toggle_full)
        for w in (self.play_btn, b10, f30, self.time_lbl):
            row.addWidget(w)
        row.addStretch()
        for w in (self.next_btn, self.audio_box, self.sub_box, find, QLabel("🔊"), self.vol, full):
            row.addWidget(w)
        cl.addLayout(row)
        lay.addWidget(self.controls)
        self.save_timer = QTimer(self)
        self.save_timer.timeout.connect(self.save_progress)
        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.timeout.connect(self._hide_controls)
        self.setFocusPolicy(Qt.StrongFocus)

    # -- lifecycle
    def ensure_engine(self) -> None:
        if self.engine is not None:
            return
        e = make_engine(True, self.win)
        self.engine = e
        self.video_slot.addWidget(e.widget(), 1)
        e.time.connect(self._on_time)
        e.duration.connect(lambda d: setattr(self, "duration", d))
        e.paused.connect(lambda p: self.play_btn.setText("▶" if p else "⏸"))
        e.tracks.connect(self._on_tracks)
        e.ended.connect(self._on_end)
        e.loaded.connect(self._on_loaded)
        e.failed.connect(lambda m: self.win.toast(f"Playback problem: {m}", 6000))
        e.clicked.connect(self.toggle_pause)
        e.double_clicked.connect(self.toggle_full)
        e.moved.connect(self.wake)

    def play(self, item: dict, start: float | None = None) -> None:
        self.ensure_engine()
        self.item = item
        api = self.win.api
        start = item.get("position") or 0 if start is None else start
        t = item["title"]
        if item["kind"] == "episode":
            t = f"{item.get('show_name')} · S{item['season']}E{item['episode']} · {item['title']}"
        self.title.setText(t)
        self.next_btn.setVisible(bool(item.get("next_id")))
        self.duration = item.get("duration") or 0
        self.engine.load(api.media_url(f"/api/items/{item['id']}/file"), start)
        self.save_timer.start(10000)
        self.setFocus()
        self.wake()

    def _add_server_sub(self, s: dict, select: bool) -> None:
        api = self.win.api
        try:
            self.engine.add_sub(api.media_url(f"/api/subtitles/{s['id']}/raw"), api.media_url(f"/api/subtitles/{s['id']}.vtt"),
                                s["label"], s["lang"], select)
        except Exception as e:
            print("adding subtitle failed:", e)

    def _on_loaded(self) -> None:
        if not self.item or not self.engine:
            return
        # subtitles that live on the server (files next to the video and downloads)
        for s in self.item.get("subtitles", []):
            if s["source"] != "embedded" and s.get("text_based", True):
                self._add_server_sub(s, False)

    def stop(self) -> None:
        self.save_progress()
        self.save_timer.stop()
        if self.engine:
            self.engine.stop()
        self.item = None
        if self.win.isFullScreen():
            self.toggle_full()
        self.closed.emit()

    def shutdown(self) -> None:
        if self.item:
            self.save_progress(sync=True)
        if self.engine:
            self.engine.terminate()
            self.engine = None

    # -- progress
    def save_progress(self, sync: bool = False) -> None:
        if not self.item or not self.pos:
            return
        body = {"item_id": self.item["id"], "position": self.pos, "duration": self.duration}
        api = self.win.api
        if sync:
            try:
                api.post("/api/progress", body)
            except ApiError:
                pass
        else:
            run_bg(lambda: api.post("/api/progress", body), None, lambda _m: None)

    # -- controls
    def _on_time(self, t: float) -> None:
        self.pos = t
        if not self.dragging and self.duration:
            self.seek.setValue(int(t / self.duration * 1000))
        self.time_lbl.setText(f"{fmt(t)} / {fmt(self.duration)}")

    def _seek_release(self) -> None:
        self.dragging = False
        if self.engine and self.duration:
            self.engine.seek(self.seek.value() / 1000 * self.duration)

    def seek_rel(self, s: float) -> None:
        if self.engine:
            self.engine.seek(s, relative=True)
        self.wake()

    def toggle_pause(self) -> None:
        if self.engine:
            p = not self.engine.is_paused()
            self.engine.set_paused(p)
            if p:
                self.save_progress()
        self.wake()

    def toggle_full(self) -> None:
        self.win.set_fullscreen(not self.win.isFullScreen())
        self.wake()

    def wake(self) -> None:
        self.controls.show()
        self.top_bar.show()
        w = self.engine.widget() if self.engine else None
        if w:
            w.setCursor(Qt.ArrowCursor)
        self.hide_timer.start(3000)

    def _hide_controls(self) -> None:
        if self.win.isFullScreen() and self.engine and not self.engine.is_paused():
            self.controls.hide()
            self.top_bar.hide()
            w = self.engine.widget()
            if w:
                w.setCursor(Qt.BlankCursor)

    def _on_end(self) -> None:
        if not self.item:
            return
        self.pos = self.duration
        self.save_progress()
        if self.item.get("next_id"):
            self.play_next()

    def play_next(self) -> None:
        if self.item and self.item.get("next_id"):
            self.save_progress()
            nid = self.item["next_id"]
            run_bg(lambda: self.win.api.get(f"/api/items/{nid}"), lambda it: self.play(it, 0))

    def _on_tracks(self, tracks: list) -> None:
        self.ignore_track_change = True
        self.sub_box.clear()
        self.sub_box.addItem("Subtitles off", "no")
        self.audio_box.clear()
        sid = aid = None
        for t in tracks:
            name = t.get("title") or ""
            lang = t.get("lang") or ""
            label = " · ".join(x for x in (lang.upper(), name, t.get("codec") or "") if x) or f"Track {t['id']}"
            if t.get("external"):
                label += " (server)"
            if t["type"] == "sub":
                self.sub_box.addItem(label, t["id"])
                if t.get("selected"):
                    sid = t["id"]
            elif t["type"] == "audio":
                self.audio_box.addItem(label, t["id"])
                if t.get("selected"):
                    aid = t["id"]
        self.sub_box.setCurrentIndex(max(0, self.sub_box.findData(sid if sid is not None else "no")))
        if aid is not None:
            self.audio_box.setCurrentIndex(max(0, self.audio_box.findData(aid)))
        self.audio_box.setVisible(self.audio_box.count() > 1)
        self.ignore_track_change = False

    def _sub_changed(self, i: int) -> None:
        if self.engine and not self.ignore_track_change:
            self.engine.set_sub(self.sub_box.itemData(i))

    def _audio_changed(self, i: int) -> None:
        if self.engine and not self.ignore_track_change:
            self.engine.set_audio(self.audio_box.itemData(i))

    def find_subs(self) -> None:
        if not self.item or not self.engine:
            return
        was_paused = self.engine.is_paused()
        self.engine.set_paused(True)
        dlg = SubtitleSearchDialog(self.win.api, self.item["id"], self.win.sub_langs, self)
        dlg.exec()
        if dlg.downloaded:
            it = self.win.api.get(f"/api/items/{self.item['id']}")
            known = {s["id"] for s in self.item.get("subtitles", [])}
            self.item["subtitles"] = it["subtitles"]
            for s in it["subtitles"]:
                if s["id"] not in known and s["source"] != "embedded":
                    self._add_server_sub(s, True)
        self.engine.set_paused(was_paused)

    def keyPressEvent(self, e) -> None:
        k = e.key()
        if k in (Qt.Key_Space, Qt.Key_K):
            self.toggle_pause()
        elif k == Qt.Key_Right:
            self.seek_rel(10)
        elif k == Qt.Key_Left:
            self.seek_rel(-10)
        elif k == Qt.Key_F:
            self.toggle_full()
        elif k == Qt.Key_Escape:
            if self.win.isFullScreen():
                self.toggle_full()
            else:
                self.stop()
        elif k == Qt.Key_S and self.sub_box.count() > 1:
            i = (self.sub_box.currentIndex() + 1) % self.sub_box.count()
            self.sub_box.setCurrentIndex(i)
            self._sub_changed(i)
        else:
            super().keyPressEvent(e)


class MusicBar(QFrame):
    """Now-playing bar with a play queue; uses its own audio-only engine."""

    def __init__(self, win: "MainWindow") -> None:
        super().__init__()
        self.win = win
        self.setObjectName("bar")
        self.setFixedHeight(76)
        self.queue: list[dict] = []
        self.i = -1
        self.engine: Engine | None = None
        self.duration = 0.0
        self.dragging = False
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 6)
        self.art = QLabel()
        self.art.setFixedSize(60, 60)
        self.info = QLabel()
        self.info.setFixedWidth(240)
        prev = QPushButton("⏮")
        prev.clicked.connect(self.prev)
        self.play_btn = QPushButton("⏸")
        self.play_btn.clicked.connect(self.toggle)
        nxt = QPushButton("⏭")
        nxt.clicked.connect(self.next)
        self.t = QLabel("0:00")
        self.seek = QSlider(Qt.Horizontal)
        self.seek.setRange(0, 1000)
        self.seek.sliderPressed.connect(lambda: setattr(self, "dragging", True))
        self.seek.sliderReleased.connect(self._release)
        self.d = QLabel("0:00")
        qbtn = QPushButton("Queue")
        qbtn.clicked.connect(self.show_queue)
        close = QPushButton("✕")
        close.clicked.connect(self.close_bar)
        for w in (self.art, self.info, prev, self.play_btn, nxt, self.t):
            lay.addWidget(w)
        lay.addWidget(self.seek, 1)
        for w in (self.d, qbtn, close):
            lay.addWidget(w)
        self.hide()

    def ensure(self) -> None:
        if self.engine is None:
            e = make_engine(False, self.win)
            self.engine = e
            e.time.connect(self._on_time)
            e.duration.connect(lambda v: setattr(self, "duration", v))
            e.paused.connect(lambda p: self.play_btn.setText("▶" if p else "⏸"))
            e.ended.connect(self.next)
            e.failed.connect(lambda m: self.win.toast(f"Playback problem: {m}", 6000))

    def play(self, tracks: list[dict], i: int) -> None:
        self.queue, self.i = list(tracks), i
        self.load()

    def enqueue(self, tracks: list[dict]) -> None:
        if not self.queue:
            return self.play(tracks, 0)
        self.queue += tracks

    def cur(self) -> dict | None:
        return self.queue[self.i] if 0 <= self.i < len(self.queue) else None

    def load(self) -> None:
        t = self.cur()
        if not t:
            return
        self.win.player.stop() if self.win.player.item else None
        self.ensure()
        self.show()
        self.duration = t.get("duration") or 0
        self.info.setText(f"<b>{t['title']}</b><br><span style='color:#9aa1b2'>{t.get('artist') or ''} — {t.get('album') or ''}</span>")
        self.art.setPixmap(placeholder(60, 60, "🎵"))
        if t.get("album_id"):
            Images.load(self.win.api, f"/api/albums/{t['album_id']}/cover",
                        lambda pm: not pm.isNull() and self.art.setPixmap(cover(pm, 60, 60)))
        self.engine.load(self.win.api.media_url(f"/api/items/{t['id']}/file"), 0)
        self.win.highlight_track(t["id"])

    def toggle(self) -> None:
        if self.engine:
            self.engine.set_paused(not self.engine.is_paused())

    def pause(self) -> None:
        if self.engine:
            self.engine.set_paused(True)

    def next(self) -> None:
        if self.i < len(self.queue) - 1:
            self.i += 1
            self.load()

    def prev(self) -> None:
        if self.engine and self.engine.position() > 4:
            self.engine.seek(0)
        elif self.i > 0:
            self.i -= 1
            self.load()

    def _on_time(self, v: float) -> None:
        self.t.setText(fmt(v))
        self.d.setText(fmt(self.duration))
        if not self.dragging and self.duration:
            self.seek.setValue(int(v / self.duration * 1000))

    def _release(self) -> None:
        self.dragging = False
        if self.engine and self.duration:
            self.engine.seek(self.seek.value() / 1000 * self.duration)

    def show_queue(self) -> None:
        m = QMenu(self)
        for i, t in enumerate(self.queue):
            a = m.addAction(("▶ " if i == self.i else "   ") + f"{i + 1}. {t['title']} — {t.get('artist') or ''}")
            a.triggered.connect(partial(self._jump, i))
        m.exec(self.mapToGlobal(self.rect().topRight()))

    def _jump(self, i: int) -> None:
        self.i = i
        self.load()

    def close_bar(self) -> None:
        if self.engine:
            self.engine.stop()
        self.queue, self.i = [], -1
        self.hide()
        self.win.highlight_track(None)

    def shutdown(self) -> None:
        if self.engine:
            self.engine.terminate()
            self.engine = None


# ---------------------------------------------------------------------------- pages

class Hero(QFrame):
    """Header with a darkened backdrop picture behind it (Plex style)."""

    def __init__(self) -> None:
        super().__init__()
        self.bg = QPixmap()
        self.setMinimumHeight(360)

    def set_backdrop(self, pm: QPixmap) -> None:
        self.bg = pm
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#11141b"))
        if not self.bg.isNull():
            p.setOpacity(0.35)
            p.drawPixmap(0, 0, cover(self.bg, self.width(), self.height()))
            p.setOpacity(1)
            from PySide6.QtGui import QLinearGradient
            g = QLinearGradient(0, 0, self.width(), 0)
            g.setColorAt(0, QColor(17, 20, 27, 255))
            g.setColorAt(0.5, QColor(17, 20, 27, 190))
            g.setColorAt(1, QColor(17, 20, 27, 60))
            p.fillRect(self.rect(), g)
            g2 = QLinearGradient(0, self.height() * 0.6, 0, self.height())
            g2.setColorAt(0, QColor(17, 20, 27, 0))
            g2.setColorAt(1, QColor(17, 20, 27, 255))
            p.fillRect(self.rect(), g2)
        p.end()
        super().paintEvent(e)


def round_pixmap(pm: QPixmap, d: int) -> QPixmap:
    src = cover(pm, d, d)
    out = QPixmap(d, d)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    from PySide6.QtGui import QPainterPath
    path = QPainterPath()
    path.addEllipse(0, 0, d, d)
    p.setClipPath(path)
    p.drawPixmap(0, 0, src)
    p.end()
    return out


def fmt_date(d: str | None) -> str:
    try:
        return time.strftime("%d %b %Y", time.strptime(d, "%Y-%m-%d")).lstrip("0")
    except (TypeError, ValueError):
        return d or ""


def runtime_text(m) -> str:
    if not m:
        return ""
    m = int(m)
    return f"{m // 60} h {m % 60} min".replace(" 0 min", "") if m >= 60 else f"{m} min"


class Card(QFrame):
    def __init__(self, win, title: str, sub: str, img_path: str | None, w: int, h: int, ph: str, on_click,
                 progress: float = 0, badge: str = "") -> None:
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedWidth(w)
        self.on_click = on_click
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        self.img = QLabel()
        self.img.setFixedSize(w, h)
        pm = placeholder(w, h, ph)
        self.img.setPixmap(self._decorate(pm, progress, badge))
        lay.addWidget(self.img)
        t = QLabel(title)
        t.setStyleSheet("font-weight:bold")
        t.setFixedWidth(w)
        t.setToolTip(title)
        fm = t.fontMetrics()
        t.setText(fm.elidedText(title, Qt.ElideRight, w))
        lay.addWidget(t)
        if sub:
            s = QLabel(fm.elidedText(sub, Qt.ElideRight, w))
            s.setObjectName("muted")
            lay.addWidget(s)
        if img_path:
            Images.load(win.api, img_path, lambda p: self._set(p, w, h, progress, badge))

    def _set(self, pm, w, h, progress, badge) -> None:
        if not pm.isNull():
            self.img.setPixmap(self._decorate(cover(pm, w, h), progress, badge))

    @staticmethod
    def _decorate(pm: QPixmap, progress: float, badge: str) -> QPixmap:
        if not progress and not badge:
            return pm
        pm = QPixmap(pm)
        p = QPainter(pm)
        if progress:
            p.fillRect(0, pm.height() - 5, int(pm.width() * min(1, progress)), 5, QColor(ACCENT))
        if badge:
            p.setBrush(QColor(ACCENT))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(pm.width() - 34, 6, 28, 20, 9, 9)
            p.setPen(QColor("black"))
            p.drawText(pm.width() - 34, 6, 28, 20, Qt.AlignCenter, badge)
        p.end()
        return pm

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self.on_click()


class FlowGrid(QWidget):
    """Wrapping grid of cards."""

    def __init__(self, card_w: int) -> None:
        super().__init__()
        self.card_w = card_w
        self.cards: list[QWidget] = []
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(18)
        self.grid.setVerticalSpacing(18)
        self.cols = 0

    def set_cards(self, cards: list[QWidget]) -> None:
        clear_layout(self.grid)
        self.cards = cards
        self.cols = 0
        self.relayout()

    def relayout(self) -> None:
        cols = max(1, (self.width() + 18) // (self.card_w + 18))
        if cols == self.cols:
            return
        self.cols = cols
        for c in self.cards:
            self.grid.removeWidget(c)
        for i, c in enumerate(self.cards):
            self.grid.addWidget(c, i // cols, i % cols, Qt.AlignTop | Qt.AlignLeft)
        self.grid.setColumnStretch(cols, 1)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self.relayout()


class ScrollPage(QScrollArea):
    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.inner = QWidget()
        self.lay = QVBoxLayout(self.inner)
        self.lay.setContentsMargins(26, 20, 26, 30)
        self.lay.setSpacing(10)
        self.setWidget(self.inner)

    def reset(self) -> QVBoxLayout:
        clear_layout(self.lay)
        return self.lay


def h_row(cards: list[QWidget]) -> QScrollArea:
    sa = QScrollArea()
    sa.setWidgetResizable(True)
    sa.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    w = QWidget()
    l = QHBoxLayout(w)
    l.setContentsMargins(0, 0, 0, 0)
    l.setSpacing(16)
    for c in cards:
        l.addWidget(c, 0, Qt.AlignTop)
    l.addStretch()
    sa.setWidget(w)
    sa.setFixedHeight(max(c.sizeHint().height() for c in cards) + 22 if cards else 50)
    return sa


def label(text: str, name: str | None = None, wrap: bool = False) -> QLabel:
    l = QLabel(text)
    if name:
        l.setObjectName(name)
    l.setWordWrap(wrap)
    l.setTextInteractionFlags(Qt.TextSelectableByMouse) if wrap else None
    return l


# ---------------------------------------------------------------------------- main window

def server_command() -> list[str] | None:
    """How to start the PyMedia server on this computer: the packaged app runs itself with
    --server; a source/.deb install runs run.py next to the desktop folder."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--server", "--log-file"]
    run = Path(__file__).resolve().parent.parent / "run.py"
    if not run.exists():
        return None
    exe = sys.executable
    if os.name == "nt":  # no console window
        w = Path(exe).with_name("pythonw.exe")
        exe = str(w) if w.exists() else exe
    return [exe, str(run), "--log-file"]


def can_start_local_server() -> bool:
    return server_command() is not None


def start_local_server(base: str) -> bool:
    """Start the server in the background (detached) and wait up to 30 s for it to answer."""
    import subprocess
    cmd = server_command()
    if not cmd:
        return False
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000  # detached, own group, no window
    else:
        kw["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **kw)
    except OSError:
        return False
    probe = Api(base, None)
    for _ in range(60):
        time.sleep(0.5)
        try:
            probe.get("/api/status")
            return True
        except ApiError:
            pass
    return False


def ensure_mac_login_item() -> None:
    """macOS: start the server at login (a LaunchAgent pointing at this app), like the
    Linux service and the Windows Startup shortcut. Skipped when not running from a packaged app."""
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return
    exe = sys.executable
    if "/AppTranslocation/" in exe:
        return  # running straight from the download; the path is temporary until moved to Applications
    import plistlib
    import subprocess
    agents = Path.home() / "Library" / "LaunchAgents"
    plist = agents / "com.pymedia.server.plist"
    want = {"Label": "com.pymedia.server", "ProgramArguments": [exe, "--server", "--log-file"], "RunAtLoad": True,
            "KeepAlive": {"SuccessfulExit": False}, "ProcessType": "Background"}
    try:
        if plist.exists() and plistlib.loads(plist.read_bytes()) == want:
            return
        agents.mkdir(parents=True, exist_ok=True)
        plist.write_bytes(plistlib.dumps(want))
        uid = os.getuid()
        subprocess.run(["launchctl", "bootout", f"gui/{uid}", str(plist)], capture_output=True)
        subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(plist)], capture_output=True)
    except (OSError, ValueError):
        pass


class MainWindow(QMainWindow):
    instance: "MainWindow"

    def __init__(self) -> None:
        super().__init__()
        MainWindow.instance = self
        self.settings = QSettings("PyMedia", "PyMedia Desktop")
        self.api = Api(self.settings.value("server", "http://localhost:8420"), self.settings.value("token"))
        self.user: dict = {}
        self.libs: list[dict] = []
        self.sub_langs = ["en"]
        self.history: list = []
        self.current = None
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.resize(1360, 860)

        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        # top bar
        self.top = QFrame()
        self.top.setObjectName("top")
        tl = QHBoxLayout(self.top)
        tl.setContentsMargins(12, 8, 12, 8)
        self.back_btn = QPushButton("←")
        self.back_btn.setToolTip("Back")
        self.back_btn.clicked.connect(self.go_back)
        brand = QLabel(f"<span style='color:{ACCENT}'>▶</span> <b>PyMedia</b>")
        brand.setStyleSheet("font-size:18px")
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search movies, shows, music")
        self.search.setFixedWidth(360)
        self.search.returnPressed.connect(lambda: self.search.text().strip() and self.open(("search", self.search.text().strip())))
        self.status_lbl = QLabel()
        self.status_lbl.setObjectName("muted")
        self.user_btn = QToolButton()
        self.user_btn.setPopupMode(QToolButton.InstantPopup)
        m = QMenu(self)
        m.addAction("Switch server or user…", self.relogin)
        m.addAction("Open web interface", lambda: __import__("webbrowser").open(self.api.base))
        m.addSeparator()
        m.addAction("Sign out", self.sign_out)
        self.user_btn.setMenu(m)
        for w in (self.back_btn, brand):
            tl.addWidget(w)
        tl.addSpacing(16)
        tl.addWidget(self.search)
        tl.addWidget(self.status_lbl, 1)
        tl.addWidget(self.user_btn)
        outer.addWidget(self.top)
        # body
        body = QHBoxLayout()
        body.setSpacing(0)
        self.side = QFrame()
        self.side.setObjectName("side")
        self.side.setFixedWidth(220)
        sl = QVBoxLayout(self.side)
        sl.setContentsMargins(8, 10, 8, 10)
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.itemClicked.connect(self._nav_clicked)
        sl.addWidget(self.nav)
        body.addWidget(self.side)
        self.stack = QStackedWidget()
        body.addWidget(self.stack, 1)
        outer.addLayout(body, 1)
        self.music = MusicBar(self)
        outer.addWidget(self.music)

        self.page = ScrollPage()
        self.player = PlayerPage(self)
        self.player.closed.connect(self._player_closed)
        self.stack.addWidget(self.page)
        self.stack.addWidget(self.player)

        self.toast_lbl = QLabel(self)
        self.toast_lbl.setStyleSheet("background:#2d3346; padding:10px 18px; border-radius:8px;")
        self.toast_lbl.hide()
        self.toast_timer = QTimer(self)
        self.toast_timer.setSingleShot(True)
        self.toast_timer.timeout.connect(self.toast_lbl.hide)
        self.poll = QTimer(self)
        self.poll.timeout.connect(self.poll_status)
        QShortcut(QKeySequence("Ctrl+F"), self, self.search.setFocus)
        QShortcut(QKeySequence("Alt+Left"), self, self.go_back)
        QTimer.singleShot(0, self.connect_server)

    # -- session
    def connect_server(self) -> None:
        if self.api.token:
            try:
                self.user = self.api.get("/api/me")
            except ApiError as e:
                if "Can't reach" in str(e):
                    self.offline(str(e))
                    return
                self.api.token = None
        if not self.api.token and not self.relogin(first=True):
            return
        self.after_login()

    def offline(self, msg: str) -> None:
        if not getattr(self, "_tried_start", False) and self.api._local() and can_start_local_server():
            self._tried_start = True
            lay = self.page.reset()
            lay.addWidget(label("Starting the PyMedia server…", "h1"))
            lay.addStretch()
            run_bg(lambda: start_local_server(self.api.base), lambda ok: self.connect_server() if ok else self.offline(msg),
                   lambda _m: self.offline(msg))
            return
        lay = self.page.reset()
        lay.addWidget(label("Can't connect", "h1"))
        hint = ("If PyMedia was installed from the .deb, the server starts automatically at boot. "
                "You can check it with:  systemctl status 'pymedia@*'") if sys.platform.startswith("linux") else \
               ("The PyMedia server starts automatically when you sign in. If it has stopped, open PyMedia again "
                "or restart the computer.")
        lay.addWidget(label(msg + "\n\n" + hint, "muted", True))
        row = QHBoxLayout()
        retry = QPushButton("Try again")
        retry.setObjectName("primary")
        retry.clicked.connect(self.connect_server)
        other = QPushButton("Use another server…")
        other.clicked.connect(lambda: self.relogin() and self.after_login())
        row.addWidget(retry)
        row.addWidget(other)
        row.addStretch()
        lay.addLayout(row)
        lay.addStretch()

    def relogin(self, first: bool = False) -> bool:
        dlg = LoginDialog(self.api.base, self)
        if not dlg.exec():
            if first:
                self.offline("Not signed in.")
            return False
        server, token, user = dlg.result_data
        self.settings.setValue("server", server)
        self.settings.setValue("token", token)
        self.api = Api(server, token)
        self.user = user
        Images.cache.clear()
        if not first:
            self.after_login()
        return True

    def after_login(self) -> None:
        try:
            self.user = self.api.get("/api/me")
        except ApiError as e:
            return self.offline(str(e))
        self.sub_langs = self.user.get("subtitle_languages") or ["en"]
        self.user_btn.setText(f"👤 {self.user['username']} ▾")
        self.history.clear()
        self.load_nav()
        self.open(("home",))
        if self.user.get("is_admin") and not self.libs:
            self.open(("libraries",))
        self.poll.start(3000)

    def sign_out(self) -> None:
        try:
            self.api.post("/api/auth/logout")
        except ApiError:
            pass
        self.settings.remove("token")
        self.api.token = None
        self.music.close_bar()
        self.relogin(first=True) and self.after_login()

    def load_nav(self) -> None:
        try:
            self.libs = self.api.get("/api/libraries")
        except ApiError as e:
            self.toast(str(e))
            self.libs = []
        self.nav.clear()

        def add(text, route, header=False):
            it = QListWidgetItem(text)
            if header:
                it.setFlags(Qt.NoItemFlags)
                f = it.font()
                f.setPointSize(8)
                f.setBold(True)
                it.setFont(f)
                it.setForeground(QColor("#6c7488"))
            it.setData(Qt.UserRole, route)
            self.nav.addItem(it)

        add("🏠  Home", ("home",))
        add("LIBRARIES", None, True)
        for l in self.libs:
            add(f"{KIND_ICON[l['kind']]}  {l['name']}", ("library", l["id"]))
        if self.user.get("is_admin"):
            add("SERVER", None, True)
            add("📁  Manage libraries", ("libraries",))
            add("⚙️  Settings", ("settings",))
            add("👥  Users", ("users",))

    def _nav_clicked(self, it: QListWidgetItem) -> None:
        r = it.data(Qt.UserRole)
        if r:
            self.open(r)

    def poll_status(self) -> None:
        def ok(st):
            s, sub = st["scan"], st["subtitles"]
            if s["running"]:
                self.status_lbl.setText(f"Scanning {s.get('library') or ''}: {s['done']}/{s['total']} — {s['message']}")
            elif sub["running"]:
                self.status_lbl.setText(f"Finding subtitles {sub['done']}/{sub['queued']} {('— ' + sub['current']) if sub['current'] else ''}")
            else:
                self.status_lbl.setText("")
            was = getattr(self, "_scanning", False)
            self._scanning = s["running"]
            if was and not s["running"]:
                self.load_nav()
                if self.stack.currentWidget() is self.page and self.current and self.current[0] in ("home", "library", "libraries"):
                    self.open(self.current, push=False)
        if self.isVisible():
            run_bg(lambda: self.api.get("/api/scan/status"), ok, lambda _m: None)

    # -- navigation
    def open(self, route: tuple, push: bool = True) -> None:
        if push and self.current and self.current != route:
            self.history.append(self.current)
        self.current = route
        self.stack.setCurrentWidget(self.page)
        self.nav.clearSelection()
        for i in range(self.nav.count()):
            if self.nav.item(i).data(Qt.UserRole) == route[:2]:
                self.nav.setCurrentRow(i)
        lay = self.page.reset()
        lay.addWidget(label("Loading…", "muted"))
        kind = route[0]
        fetch = {
            "home": lambda: self.api.get("/api/home"),
            "library": lambda: self.api.get(f"/api/libraries/{route[1]}/items?sort={route[2] if len(route) > 2 else 'title'}"),
            "show": lambda: self.api.get(f"/api/shows/{route[1]}"),
            "album": lambda: self.api.get(f"/api/albums/{route[1]}"),
            "item": lambda: self.api.get(f"/api/items/{route[1]}"),
            "search": lambda: self.api.get(f"/api/search?q={quote(route[1])}"),
            "settings": lambda: self.api.get("/api/settings"),
            "users": lambda: self.api.get("/api/users"),
            "libraries": lambda: self.api.get("/api/libraries"),
        }[kind]
        render = getattr(self, "render_" + kind)

        def ok(data):
            if self.current == route:
                render(route, data)
        run_bg(fetch, ok, lambda m: self.current == route and self._error(m))
        self.page.verticalScrollBar().setValue(0)

    def _error(self, msg: str) -> None:
        lay = self.page.reset()
        lay.addWidget(label(msg, None, True))
        lay.addStretch()

    def go_back(self) -> None:
        if self.stack.currentWidget() is self.player:
            self.player.stop()
            return
        if self.history:
            self.open(self.history.pop(), push=False)

    def refresh(self) -> None:
        if self.current:
            self.open(self.current, push=False)

    def toast(self, msg: str, ms: int = 4000) -> None:
        self.toast_lbl.setText(msg)
        self.toast_lbl.adjustSize()
        self.toast_lbl.move((self.width() - self.toast_lbl.width()) // 2, self.height() - self.toast_lbl.height() - 100)
        self.toast_lbl.raise_()
        self.toast_lbl.show()
        self.toast_timer.start(ms)

    def set_fullscreen(self, on: bool) -> None:
        self.top.setVisible(not on)
        self.side.setVisible(not on)
        self.player.top_bar.setVisible(True)
        if on:
            self.music.hide()
            self.showFullScreen()
        else:
            self.showNormal()
            if self.music.queue:
                self.music.show()

    # -- cards
    def item_card(self, x: dict, wide: bool = False) -> Card:
        w, h = (240, 135) if wide or x["kind"] == "episode" else (150, 225)
        sub = f"{x.get('show_name') or ''} · S{x['season']}E{x['episode']}" if x["kind"] == "episode" else str(x.get("year") or "")
        prog = (x.get("position") or 0) / x["duration"] if x.get("duration") else 0
        return Card(self, x["title"], sub, f"/api/items/{x['id']}/poster", w, h, "🎬", lambda: self.open(("item", x["id"])),
                    prog, "✓" if x.get("watched") else "")

    def show_card(self, x: dict) -> Card:
        left = (x.get("episodes") or 0) - (x.get("watched_count") or 0)
        return Card(self, x["title"], str(x.get("year") or ""), f"/api/shows/{x['id']}/poster", 150, 225, "📺",
                    lambda: self.open(("show", x["id"])), 0, str(left) if x.get("episodes") and left else "")

    def album_card(self, x: dict) -> Card:
        return Card(self, x["title"], x.get("artist") or "", f"/api/albums/{x['id']}/cover", 160, 160, "🎵",
                    lambda: self.open(("album", x["id"])))

    def photo_cards(self, photos: list[dict]) -> list[Card]:
        return [Card(self, p["title"], p.get("taken_at") or "", f"/api/items/{p['id']}/poster", 160, 160, "🖼️",
                     partial(self.view_photo, photos, i)) for i, p in enumerate(photos)]

    def view_photo(self, photos, i) -> None:
        PhotoViewer(self.api, photos, i, self).exec()

    # -- renderers
    def render_home(self, route, d) -> None:
        lay = self.page.reset()
        if not self.libs:
            lay.addWidget(label("Welcome to PyMedia", "h1"))
            lay.addWidget(label("No libraries yet." + (" Add your movie, TV, music and photo folders to get started." if self.user.get("is_admin") else " Ask the server admin to add some."), "muted", True))
            if self.user.get("is_admin"):
                b = QPushButton("+ Add a library")
                b.setObjectName("primary")
                b.clicked.connect(self.add_library)
                lay.addWidget(b, 0, Qt.AlignLeft)
        if d["continue"]:
            lay.addWidget(label("Continue Watching", "h2"))
            lay.addWidget(h_row([self.item_card(x, True) for x in d["continue"]]))
        for r in d["recent"]:
            lay.addWidget(label(f"Recently added in {r['library']['name']}", "h2"))
            if r["type"] == "shows":
                cards = [self.show_card(x) for x in r["items"]]
            elif r["type"] == "albums":
                cards = [self.album_card(x) for x in r["items"]]
            elif r["type"] == "photos":
                cards = self.photo_cards(r["items"])
            else:
                cards = [self.item_card(x) for x in r["items"]]
            lay.addWidget(h_row(cards))
        lay.addStretch()

    def render_library(self, route, d) -> None:
        lay = self.page.reset()
        lib = d["library"]
        head = QHBoxLayout()
        head.addWidget(label(f"{KIND_ICON[lib['kind']]} {lib['name']}  <span style='color:#9aa1b2;font-size:15px'>{len(d['items'])}</span>", "h1"))
        head.addStretch()
        if d["type"] != "photos":
            sort = QComboBox()
            for v, t in (("title", "Title"), ("added", "Recently added"), ("year", "Year")):
                sort.addItem(t, v)
            sort.setCurrentIndex(max(0, sort.findData(route[2] if len(route) > 2 else "title")))
            sort.activated.connect(lambda i: self.open(("library", lib["id"], sort.itemData(i)), push=False))
            head.addWidget(sort)
        if self.user.get("is_admin"):
            meta = QPushButton("Refresh info")
            meta.setToolTip("Look up posters and information again")
            meta.clicked.connect(lambda: run_bg(lambda: self.api.post(f"/api/libraries/{lib['id']}/refresh-metadata"),
                                                lambda _r: self.toast("Looking up posters and info…")))
            head.addWidget(meta)
            scan = QPushButton("Scan")
            scan.clicked.connect(lambda: self._scan(lib["id"]))
            head.addWidget(scan)
        lay.addLayout(head)
        if not d["items"]:
            lay.addWidget(label("Nothing here yet." + (" Check the folders under Manage libraries, then scan." if self.user.get("is_admin") else ""), "muted"))
        if d["type"] == "shows":
            grid = FlowGrid(150)
            grid.set_cards([self.show_card(x) for x in d["items"]])
        elif d["type"] == "albums":
            grid = FlowGrid(160)
            grid.set_cards([self.album_card(x) for x in d["items"]])
        elif d["type"] == "photos":
            grid = FlowGrid(160)
            grid.set_cards(self.photo_cards(d["items"]))
        else:
            grid = FlowGrid(150)
            grid.set_cards([self.item_card(x) for x in d["items"]])
        lay.addWidget(grid)
        lay.addStretch()

    def _scan(self, lid=None) -> None:
        run_bg(lambda: self.api.post(f"/api/libraries/{lid}/scan" if lid else "/api/scan"),
               lambda r: self.toast("Scan started" if r.get("started") else "A scan is already running"))

    def _detail_header(self, lay, poster_path, w, h, ph, backdrop_path: str | None = None) -> QVBoxLayout:
        hero = Hero()
        row = QHBoxLayout(hero)
        row.setContentsMargins(20, 20, 20, 20)
        row.setSpacing(30)
        if backdrop_path:
            Images.load(self.api, backdrop_path, lambda pm: not pm.isNull() and hero.set_backdrop(pm))
        img = QLabel()
        img.setFixedSize(w, h)
        img.setPixmap(placeholder(w, h, ph))
        Images.load(self.api, poster_path, lambda pm: not pm.isNull() and img.setPixmap(cover(pm, w, h)))
        row.addWidget(img, 0, Qt.AlignTop)
        info = QVBoxLayout()
        row.addLayout(info, 1)
        lay.addWidget(hero)
        return info

    def chips(self, box: QVBoxLayout, items: list[str]) -> None:
        if not items:
            return
        row = QHBoxLayout()
        for g in items:
            c = QLabel(g)
            c.setStyleSheet("border:1px solid #4a5168; border-radius:11px; padding:2px 10px; font-size:12px;")
            row.addWidget(c)
        row.addStretch()
        box.addLayout(row)

    def links_row(self, row: QHBoxLayout, x: dict) -> None:
        if x.get("imdb_id"):
            b = QPushButton("IMDb ↗")
            b.clicked.connect(lambda: webbrowser.open(f"https://www.imdb.com/title/{x['imdb_id']}/"))
            row.addWidget(b)
        names = {"tmdb": "TMDB", "tvmaze": "TVmaze", "itunes": "Apple TV", "wikipedia": "Wikipedia"}
        if x.get("web_url") and x.get("meta_source") in names:
            b = QPushButton(names[x["meta_source"]] + " ↗")
            b.clicked.connect(lambda: webbrowser.open(x["web_url"]))
            row.addWidget(b)

    def cast_row(self, lay: QVBoxLayout, target: str, tid: int, cast: list[dict]) -> None:
        if not cast:
            return
        lay.addWidget(label("Cast", "h2"))
        cards = []
        for i, c in enumerate(cast):
            w = QWidget()
            w.setFixedWidth(124)
            v = QVBoxLayout(w)
            v.setContentsMargins(0, 0, 0, 0)
            face = QLabel()
            face.setFixedSize(104, 104)
            initials = "".join(x[0] for x in (c.get("name") or "?").split()[:2])
            face.setPixmap(round_pixmap(placeholder(104, 104, initials), 104))
            if c.get("has_photo"):
                Images.load(self.api, f"/api/cast/{target}/{tid}/{i}",
                            lambda pm, face=face: not pm.isNull() and face.setPixmap(round_pixmap(pm, 104)))
            v.addWidget(face, 0, Qt.AlignHCenter)
            n = label(f"<b>{c.get('name') or ''}</b>", None, True)
            n.setAlignment(Qt.AlignHCenter)
            v.addWidget(n)
            if c.get("character"):
                ch = label(c["character"], "muted", True)
                ch.setAlignment(Qt.AlignHCenter)
                ch.setStyleSheet("font-size:11px")
                v.addWidget(ch)
            v.addStretch()
            cards.append(w)
        lay.addWidget(h_row(cards))

    def meta_warning(self, box: QVBoxLayout, x: dict) -> None:
        if self.user.get("is_admin") and not x.get("meta_source") and x.get("meta_error"):
            w = label(f"PyMedia couldn't find this online ({x['meta_error']}). Use Fix match… to search by hand.", None, True)
            w.setStyleSheet("background:#3a2f12; border:1px solid #6d5516; padding:8px; border-radius:6px;")
            box.addWidget(w)

    def info_facts(self, box: QVBoxLayout, x: dict) -> None:
        if x.get("tagline"):
            t = label(x["tagline"], "muted", True)
            t.setStyleSheet("font-style: italic")
            box.addWidget(t)
        box.addWidget(label(x.get("overview") or "", None, True))
        rows = []
        if x.get("genres"):
            rows.append(("Genre", ", ".join(x["genres"])))
        if x.get("director"):
            rows.append(("Director", x["director"]))
        if x.get("network"):
            rows.append(("Network", x["network"] + (f" · {x['status']}" if x.get("status") else "")))
        if x.get("cast"):
            rows.append(("Starring", ", ".join(x["cast"][:8])))
        if rows:
            form = QFormLayout()
            for k, v in rows:
                form.addRow(label(k, "muted"), label(v, None, True))
            box.addLayout(form)
        src = {"tmdb": "TMDB (themoviedb.org)", "tvmaze": "TVmaze (tvmaze.com)", "itunes": "Apple iTunes"}.get(x.get("meta_source"))
        if src:
            c = label(f"Information from {src}", "muted")
            c.setStyleSheet("font-size: 11px")
            box.addWidget(c)

    def admin_art(self, box: QVBoxLayout, target: str, tid: int, backdrop=False, match=False) -> None:
        if not self.user.get("is_admin"):
            return
        row = QHBoxLayout()
        art = "cover" if target == "album" else "poster"
        buttons = [("Change cover…" if target == "album" else "Change poster…", lambda: self.change_art(target, tid, art))]
        if backdrop:
            buttons.append(("Change background…", lambda: self.change_art(target, tid, "backdrop")))
        if match:
            buttons.append(("Fix match…", lambda: self.fix_match(target, tid)))
        refresh = QPushButton("Refresh info")

        def do_refresh():
            refresh.setEnabled(False)
            refresh.setText("Refreshing…")
            run_bg(lambda: self.api.post(f"/api/refresh/{target}/{tid}", timeout=300), lambda _r: self.art_changed("Info refreshed"))
        refresh.clicked.connect(do_refresh)
        for text, fn in buttons:
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addWidget(refresh)
        row.addStretch()
        box.addLayout(row)

    def change_art(self, target, tid, art) -> None:
        dlg = ArtworkDialog(self.api, target, tid, art, self)
        dlg.exec()
        if dlg.changed:
            self.art_changed(f"New {dlg.what} saved")

    def fix_match(self, target, tid) -> None:
        dlg = MatchDialog(self.api, target, tid, self)
        dlg.exec()
        if dlg.changed:
            self.art_changed("Match updated")

    def art_changed(self, msg: str) -> None:
        Images.cache.clear()
        self.toast(msg)
        self.refresh()

    def render_show(self, route, d) -> None:
        lay = self.page.reset()
        s = d["show"]
        info = self._detail_header(lay, f"/api/shows/{s['id']}/poster", 240, 360, "📺",
                                   f"/api/shows/{s['id']}/backdrop" if s.get("has_backdrop") else None)
        years = ""
        if s.get("premiered"):
            years = s["premiered"][:4] + ("–" + s["ended"][:4] if s.get("ended") else ("–" if s.get("status") == "Running" else ""))
        elif s.get("year"):
            years = str(s["year"])
        info.addWidget(label(f"{s['name']} <span style='color:#9aa1b2;font-weight:normal'>{'(' + years + ')' if years else ''}</span>", "h1"))
        meta = []
        if s.get("rating"):
            meta.append(f"<span style='color:#f5c518'><b>★ {s['rating']:.1f}</b></span>/10")
        meta.append("TV series")
        if s.get("runtime"):
            meta.append(runtime_text(s["runtime"]))
        meta.append(f"{len(d['seasons'])} season{'s' if len(d['seasons']) != 1 else ''} · {s.get('episode_count', 0)} episodes")
        info.addWidget(label("   ·   ".join(meta), "muted"))
        self.chips(info, s.get("genres") or [])
        ov = label(s.get("overview") or "No summary yet.", None, True)
        ov.setStyleSheet("font-size:15px")
        info.addWidget(ov)
        form = QFormLayout()
        for k, v in (("Created by", ", ".join(s.get("creators") or [])), ("Network", s.get("network")),
                     ("Status", s.get("status")), ("First aired", fmt_date(s.get("premiered")))):
            if v:
                form.addRow(label(k, "muted"), label(v))
        info.addLayout(form)
        ne = d.get("next_episode")
        row = QHBoxLayout()
        if ne:
            b = QPushButton(f"▶ {'Resume' if ne.get('position') else 'Play'} S{ne['season']} · E{ne['episode']}")
            b.setObjectName("primary")
            b.clicked.connect(lambda: self.play_item(ne["id"]))
            row.addWidget(b)
        self.links_row(row, s)
        row.addStretch()
        info.addLayout(row)
        self.meta_warning(info, s)
        self.admin_art(info, "show", s["id"], backdrop=True, match=True)
        info.addStretch()
        self.cast_row(lay, "show", s["id"], s.get("cast") or [])

        lay.addWidget(label("Seasons", "h2"))
        start = 0
        if len(route) > 2:
            start = next((i for i, x in enumerate(d["seasons"]) if x["season"] == route[2]), 0)
        elif ne:
            start = next((i for i, x in enumerate(d["seasons"]) if any(e["id"] == ne["id"] for e in x["episodes"])), 0)
        cards = []
        for i, x in enumerate(d["seasons"]):
            sub = f"{len(x['episodes'])} episodes" + (f" · {x['year']}" if x.get("year") else "")
            c = Card(self, x["name"], sub, f"/api/shows/{s['id']}/seasons/{x['season']}/poster", 140, 210, "📺",
                     partial(self.open, ("show", s["id"], x["season"]), False),
                     0, "✓" if x["watched"] == len(x["episodes"]) else "")
            if i == start:
                c.img.setStyleSheet(f"border: 3px solid {ACCENT}; border-radius: 6px;")
            cards.append(c)
        lay.addWidget(h_row(cards))
        cur = d["seasons"][start] if d["seasons"] else None
        if cur:
            lay.addWidget(label(cur["name"], "h2"))
            if cur.get("overview"):
                lay.addWidget(label(cur["overview"], "muted", True))
            for e in cur["episodes"]:
                lay.addWidget(self._episode_row(e))
        lay.addStretch()

    def _episode_row(self, e: dict) -> QWidget:
        w = QFrame()
        w.setCursor(Qt.PointingHandCursor)
        w.setObjectName("eprow")
        w.setStyleSheet("QFrame#eprow { border-bottom: 1px solid #222838; }")
        l = QHBoxLayout(w)
        l.setContentsMargins(4, 10, 4, 10)
        prog = (e.get("position") or 0) / e["duration"] if e.get("duration") else 0
        img = QLabel()
        img.setFixedSize(256, 144)
        badge = "✓" if e.get("watched") else ""
        img.setPixmap(Card._decorate(placeholder(256, 144, "📺"), prog, badge))
        Images.load(self.api, f"/api/items/{e['id']}/poster",
                    lambda pm: not pm.isNull() and img.setPixmap(Card._decorate(cover(pm, 256, 144), prog, badge)))
        l.addWidget(img, 0, Qt.AlignTop)
        txt = QVBoxLayout()
        txt.addWidget(label(f"<b style='font-size:15px'>{e['episode']}. {e['title']}</b>"))
        bits = [("Aired " + fmt_date(e["airdate"])) if e.get("airdate") else "",
                runtime_text(e.get("runtime") or (round(e["duration"] / 60) if e.get("duration") else 0)),
                f"★ {e['rating']:.1f}" if e.get("rating") else ""]
        txt.addWidget(label(" · ".join(b for b in bits if b), "muted"))
        syn = label(e.get("overview") or "No synopsis yet.", None, True)
        syn.setStyleSheet("color:#c9cede")
        txt.addWidget(syn)
        txt.addStretch()
        l.addLayout(txt, 1)
        play = QPushButton("▶ Play")
        play.clicked.connect(lambda: self.play_item(e["id"]))
        l.addWidget(play, 0, Qt.AlignTop)
        w.mouseReleaseEvent = lambda ev: self.open(("item", e["id"]))
        return w

    def render_album(self, route, d) -> None:
        lay = self.page.reset()
        a = d["album"]
        info = self._detail_header(lay, f"/api/albums/{a['id']}/cover", 220, 220, "🎵")
        info.addWidget(label(a["title"], "h1"))
        total = sum(t.get("duration") or 0 for t in d["tracks"])
        info.addWidget(label(f"{a['artist']}   {a.get('year') or ''}   {len(d['tracks'])} tracks · {fmt(total)}", "muted"))
        tracks = [{**t, "album": a["title"]} for t in d["tracks"]]
        row = QHBoxLayout()
        for text, fn, primary in (("▶ Play", lambda: self.music.play(tracks, 0), True),
                                  ("Shuffle", lambda: self.music.play(random.sample(tracks, len(tracks)), 0), False),
                                  ("Add to queue", lambda: (self.music.enqueue(tracks), self.toast(f"Added {len(tracks)} tracks")), False)):
            b = QPushButton(text)
            if primary:
                b.setObjectName("primary")
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch()
        info.addLayout(row)
        self.admin_art(info, "album", a["id"])
        info.addStretch()
        table = QTableWidget(len(tracks), 3)
        table.setHorizontalHeaderLabels(["#", "Title", "Length"])
        table.verticalHeader().hide()
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        table.setShowGrid(False)
        for i, t in enumerate(tracks):
            table.setItem(i, 0, QTableWidgetItem(str(t.get("track_no") or i + 1)))
            title = t["title"] + (f"  —  {t['artist']}" if t.get("artist") and t["artist"] != a["artist"] else "")
            it = QTableWidgetItem(title)
            it.setData(Qt.UserRole, t["id"])
            table.setItem(i, 1, it)
            table.setItem(i, 2, QTableWidgetItem(fmt(t.get("duration"))))
        table.cellDoubleClicked.connect(lambda r, _c: self.music.play(tracks, r))
        table.setMinimumHeight(min(600, 40 + 34 * len(tracks)))
        self.track_table = table
        lay.addWidget(label("Double-click a song to play it.", "muted"))
        lay.addWidget(table)
        cur = self.music.cur()
        self.highlight_track(cur["id"] if cur else None)
        lay.addStretch()

    def highlight_track(self, tid) -> None:
        t = getattr(self, "track_table", None)
        try:
            if t is None or not t.isVisible():
                return
            for r in range(t.rowCount()):
                on = t.item(r, 1).data(Qt.UserRole) == tid
                for c in range(3):
                    t.item(r, c).setForeground(QColor(ACCENT if on else "#e8eaf0"))
        except RuntimeError:
            self.track_table = None

    def render_item(self, route, d) -> None:
        lay = self.page.reset()
        ep = d["kind"] == "episode"
        info = self._detail_header(lay, f"/api/items/{d['id']}/poster", 400 if ep else 240, 225 if ep else 360, "🎬",
                                   f"/api/items/{d['id']}/backdrop" if d.get("has_backdrop") else None)
        if ep:
            link = QPushButton(d.get("show_name") or "")
            link.setFlat(True)
            link.setStyleSheet(f"text-align:left; color:{ACCENT}; border:0; padding:0; font-size:16px; font-weight:bold; background:transparent")
            link.clicked.connect(lambda: self.open(("show", d["show_id"], d["season"])))
            info.addWidget(link, 0, Qt.AlignLeft)
            info.addWidget(label(f"Season {d['season']} · Episode {d['episode']}", "muted"))
        year = f" <span style='color:#9aa1b2;font-weight:normal'>({d['year']})</span>" if d.get("year") and not ep else ""
        info.addWidget(label(f"{d['title']}{year}", "h1"))
        length = d.get("runtime") or (round(d["duration"] / 60) if d.get("duration") else None)
        meta = [x for x in (d.get("content_rating"), runtime_text(length),
                            f"<span style='color:#f5c518'><b>★ {d['rating']:.1f}</b></span>/10" if d.get("rating") else None,
                            ("Aired " + fmt_date(d["airdate"])) if ep and d.get("airdate") else None,
                            f"{d['height']}p" if d.get("height") else None) if x]
        info.addWidget(label("   ·   ".join(meta), "muted"))
        self.chips(info, d.get("genres") or [])
        if d.get("tagline"):
            t = label(d["tagline"], "muted", True)
            t.setStyleSheet("font-style:italic")
            info.addWidget(t)
        info.addWidget(label("EPISODE SYNOPSIS" if ep else "SYNOPSIS", "muted"))
        ov = label(d.get("overview") or "No synopsis yet.", None, True)
        ov.setStyleSheet("font-size:15px")
        info.addWidget(ov)
        if d.get("director"):
            form = QFormLayout()
            form.addRow(label("Director", "muted"), label(d["director"]))
            info.addLayout(form)
        row = QHBoxLayout()
        if d.get("position"):
            b = QPushButton(f"▶ Resume from {fmt(d['position'])}")
            b.setObjectName("primary")
            b.clicked.connect(lambda: self.play_item(d["id"], d["position"]))
            row.addWidget(b)
            b2 = QPushButton("Play from start")
            b2.clicked.connect(lambda: self.play_item(d["id"], 0))
            row.addWidget(b2)
        else:
            b = QPushButton("▶ Play")
            b.setObjectName("primary")
            b.clicked.connect(lambda: self.play_item(d["id"], 0))
            row.addWidget(b)
        w = QPushButton("Mark unwatched" if d.get("watched") else "Mark watched")
        w.clicked.connect(lambda: run_bg(lambda: self.api.post(f"/api/items/{d['id']}/watched", {"watched": not d.get("watched")}),
                                         lambda _r: self.refresh()))
        row.addWidget(w)
        if ep:
            for key, text in (("prev_id", "‹ Previous"), ("next_id", "Next ›")):
                if d.get(key):
                    nb = QPushButton(text)
                    nb.clicked.connect(partial(self.open, ("item", d[key])))
                    row.addWidget(nb)
        self.links_row(row, d)
        row.addStretch()
        info.addLayout(row)
        self.meta_warning(info, d)
        if not ep and d.get("cast"):
            self.cast_row(info, "item", d["id"], d["cast"])
        info.addWidget(label("Subtitles", "h2"))
        self.sub_holder = QVBoxLayout()
        info.addLayout(self.sub_holder)
        self._render_subs(d["id"], d["subtitles"])
        srow = QHBoxLayout()
        find = QPushButton("Find subtitles online…")
        find.clicked.connect(lambda: self._find_subs(d["id"]))
        auto = QPushButton("Auto-download missing")

        def do_auto():
            auto.setEnabled(False)
            auto.setText("Searching…")

            def ok(r):
                auto.setEnabled(True)
                auto.setText("Auto-download missing")
                self._render_subs(d["id"], r["subtitles"])
                if r["downloaded"]:
                    self.toast("Downloaded: " + ", ".join(r["downloaded"]))
                elif r["errors"]:
                    self.toast(r["errors"][0])
                elif r["missing"]:
                    self.toast("Nothing found for: " + ", ".join(r["missing"]))
                else:
                    self.toast("All your subtitle languages are already there")

            def bad(m):
                auto.setEnabled(True)
                auto.setText("Auto-download missing")
                self.toast(m)
            run_bg(lambda: self.api.post(f"/api/items/{d['id']}/subtitles/auto", timeout=180), ok, bad)
        auto.clicked.connect(do_auto)
        srow.addWidget(find)
        srow.addWidget(auto)
        srow.addStretch()
        info.addLayout(srow)
        self.admin_art(info, "item", d["id"], backdrop=not ep, match=not ep)
        if self.user.get("is_admin") and d.get("path"):
            info.addWidget(label(d["path"], "muted", True))
        info.addStretch()
        lay.addStretch()

    def _render_subs(self, item_id: int, subs: list[dict]) -> None:
        try:
            clear_layout(self.sub_holder)
        except RuntimeError:
            return
        if not subs:
            self.sub_holder.addWidget(label("No subtitles yet.", "muted"))
        for s in subs:
            r = QHBoxLayout()
            r.addWidget(label(s["label"] + ("" if s["text_based"] else "  (picture-based)")))
            r.addStretch()
            if self.user.get("is_admin") and s["source"] != "embedded":
                rm = QPushButton("Remove")

                def remove(sid=s["id"]):
                    if QMessageBox.question(self, "Remove subtitle", "Remove this subtitle?" +
                                            ("\nThe file will be deleted." if True else "")) == QMessageBox.Yes:
                        run_bg(lambda: (self.api.delete(f"/api/subtitles/{sid}"), self.api.get(f"/api/items/{item_id}/subtitles"))[1],
                               lambda lst: self._render_subs(item_id, lst))
                rm.clicked.connect(remove)
                r.addWidget(rm)
            self.sub_holder.addLayout(r)

    def _find_subs(self, item_id: int) -> None:
        dlg = SubtitleSearchDialog(self.api, item_id, self.sub_langs, self)
        dlg.exec()
        if dlg.downloaded:
            self.refresh()

    def render_search(self, route, d) -> None:
        lay = self.page.reset()
        lay.addWidget(label(f"Results for “{route[1]}”", "h1"))
        found = False
        for key, title, mk in (("movies", "Movies", self.item_card), ("shows", "TV shows", self.show_card),
                               ("episodes", "Episodes", self.item_card), ("albums", "Albums", self.album_card)):
            if d[key]:
                found = True
                lay.addWidget(label(title, "h2"))
                lay.addWidget(h_row([mk(x) for x in d[key]]))
        if d["tracks"]:
            found = True
            lay.addWidget(label("Songs", "h2"))
            for i, t in enumerate(d["tracks"]):
                b = QPushButton(f"♪  {t['title']} — {t.get('artist') or ''}   ({fmt(t.get('duration'))})")
                b.setStyleSheet("text-align:left")
                b.clicked.connect(partial(self.music.play, d["tracks"], i))
                lay.addWidget(b)
        if not found:
            lay.addWidget(label("Nothing found.", "muted"))
        lay.addStretch()

    # -- admin pages
    def add_library(self) -> None:
        if LibraryDialog(self.api, None, self).exec():
            self.toast("Library added — scanning now")
            self.load_nav()
            self.open(("libraries",), push=False)

    def render_libraries(self, route, libs) -> None:
        self.libs = libs
        lay = self.page.reset()
        head = QHBoxLayout()
        head.addWidget(label("Libraries", "h1"))
        head.addStretch()
        scan_all = QPushButton("Scan all")
        scan_all.clicked.connect(lambda: self._scan())
        add = QPushButton("+ Add library")
        add.setObjectName("primary")
        add.clicked.connect(self.add_library)
        head.addWidget(scan_all)
        head.addWidget(add)
        lay.addLayout(head)
        lay.addWidget(label("Point each library at the folders that hold that kind of media. PyMedia watches them and "
                            "rescans automatically; files are never changed or deleted (downloaded subtitles are saved "
                            "next to videos if you allow it in Settings).", "muted", True))
        if not libs:
            lay.addWidget(label("No libraries yet.", "muted"))
        for l in libs:
            panel = QFrame()
            panel.setObjectName("panel")
            pl = QHBoxLayout(panel)
            pl.addWidget(label(KIND_ICON[l["kind"]]))
            txt = QVBoxLayout()
            txt.addWidget(label(f"<b>{l['name']}</b>  <span style='color:#9aa1b2'>{l['count']} items</span>"))
            txt.addWidget(label("\n".join(l["paths"]), "muted", True))
            pl.addLayout(txt, 1)
            for text, fn, name in (("Scan", partial(self._scan, l["id"]), None),
                                   ("Edit", partial(self._edit_lib, l), None),
                                   ("Remove", partial(self._remove_lib, l), "danger")):
                b = QPushButton(text)
                if name:
                    b.setObjectName(name)
                b.clicked.connect(fn)
                pl.addWidget(b)
            lay.addWidget(panel)
        lay.addStretch()

    def _edit_lib(self, l) -> None:
        if LibraryDialog(self.api, l, self).exec():
            self.load_nav()
            self.refresh()

    def _remove_lib(self, l) -> None:
        if QMessageBox.question(self, "Remove library", f"Remove “{l['name']}” from PyMedia?\nYour files are not deleted.") == QMessageBox.Yes:
            run_bg(lambda: self.api.delete(f"/api/libraries/{l['id']}"), lambda _r: (self.load_nav(), self.refresh()))

    def render_settings(self, route, cfg) -> None:
        lay = self.page.reset()
        lay.addWidget(label("Settings", "h1"))
        f = {}

        def panel(title):
            p = QFrame()
            p.setObjectName("panel")
            v = QVBoxLayout(p)
            v.addWidget(label(title, "h2"))
            form = QFormLayout()
            form.setLabelAlignment(Qt.AlignLeft)
            v.addLayout(form)
            lay.addWidget(p)
            return form, v

        form, v = panel("Subtitles")
        f["subtitle_languages"] = QLineEdit(", ".join(cfg["subtitle_languages"]))
        form.addRow("Languages", f["subtitle_languages"])
        form.addRow("", label("Two-letter codes, most important first, e.g. en, es", "muted"))
        f["auto_download_subtitles"] = QCheckBox("Download missing subtitles for every video added")
        f["save_subtitles_next_to_video"] = QCheckBox("Save them next to the video file")
        f["opensubtitles_api_key"] = QLineEdit(cfg["opensubtitles_api_key"])
        f["opensubtitles_api_key"].setPlaceholderText("Free key: opensubtitles.com → API consumers")
        f["opensubtitles_username"] = QLineEdit(cfg["opensubtitles_username"])
        f["opensubtitles_password"] = QLineEdit(cfg["opensubtitles_password"])
        f["opensubtitles_password"].setEchoMode(QLineEdit.Password)
        f["podnapisi_enabled"] = QCheckBox("Also search Podnapisi.net (no key needed)")
        form.addRow("Automatic", f["auto_download_subtitles"])
        form.addRow("Where to save", f["save_subtitles_next_to_video"])
        form.addRow("OpenSubtitles API key", f["opensubtitles_api_key"])
        form.addRow("OpenSubtitles username", f["opensubtitles_username"])
        form.addRow("OpenSubtitles password", f["opensubtitles_password"])
        form.addRow("", label("An account is optional but raises the daily download limit.", "muted"))
        form.addRow("Podnapisi", f["podnapisi_enabled"])
        run_now = QPushButton("Look for missing subtitles now")
        run_now.clicked.connect(lambda: run_bg(lambda: self.api.post("/api/subtitles/run"),
                                               lambda _r: self.toast("Looking for missing subtitles in the background")))
        form.addRow("", run_now)

        form, v = panel("Sharing with TVs and other devices (DLNA)")
        f["dlna_enabled"] = QCheckBox("Let smart TVs, game consoles, VLC and other DLNA apps find PyMedia")
        f["dlna_name"] = QLineEdit(cfg.get("dlna_name") or "")
        f["dlna_name"].setPlaceholderText("PyMedia on this computer")
        form.addRow("Share on my network", f["dlna_enabled"])
        form.addRow("Name shown on TVs", f["dlna_name"])
        form.addRow("", label("Only devices on your home network can use it. On the TV, look under Sources / Media / "
                              "“Media servers”. Files the TV can't play are converted automatically.", "muted", True))

        form, v = panel("Metadata & playback")
        f["tmdb_api_key"] = QLineEdit(cfg["tmdb_api_key"])
        f["tmdb_api_key"].setPlaceholderText("themoviedb.org → Settings → API")
        form.addRow("TMDB API key", f["tmdb_api_key"])
        form.addRow("", label("Optional. TVmaze and iTunes already supply posters and info without a key; TMDB adds cast, more movie detail and more posters to choose from.", "muted", True))
        f["hwaccel"] = QComboBox()
        for val, t in (("none", "Off (CPU)"), ("vaapi", "Intel / AMD (VA-API)"), ("nvenc", "NVIDIA (NVENC)"), ("qsv", "Intel Quick Sync")):
            f["hwaccel"].addItem(t, val)
        f["hwaccel"].setCurrentIndex(max(0, f["hwaccel"].findData(cfg["hwaccel"])))
        form.addRow("Hardware conversion (web)", f["hwaccel"])
        f["rescan_interval_minutes"] = QSpinBox()
        f["rescan_interval_minutes"].setRange(0, 10080)
        f["rescan_interval_minutes"].setValue(cfg["rescan_interval_minutes"])
        form.addRow("Rescan every (minutes)", f["rescan_interval_minutes"])
        f["port"] = QSpinBox()
        f["port"].setRange(1024, 65535)
        f["port"].setValue(cfg["port"])
        form.addRow("Server port", f["port"])
        form.addRow("", label("A new port takes effect after the server restarts.", "muted"))
        for k in ("auto_download_subtitles", "save_subtitles_next_to_video", "podnapisi_enabled", "dlna_enabled"):
            f[k].setChecked(bool(cfg.get(k)))

        save = QPushButton("Save settings")
        save.setObjectName("primary")

        def do_save():
            body = {}
            for k, wdg in f.items():
                if isinstance(wdg, QCheckBox):
                    body[k] = wdg.isChecked()
                elif isinstance(wdg, QComboBox):
                    body[k] = wdg.currentData()
                elif isinstance(wdg, QSpinBox):
                    body[k] = wdg.value()
                else:
                    body[k] = wdg.text().strip() if k != "opensubtitles_password" else wdg.text()

            def ok(c):
                self.sub_langs = c["subtitle_languages"]
                self.toast("Settings saved")
            run_bg(lambda: self.api.put("/api/settings", body), ok)
        save.clicked.connect(do_save)
        lay.addWidget(save, 0, Qt.AlignLeft)
        lay.addStretch()

    def render_users(self, route, users) -> None:
        lay = self.page.reset()
        head = QHBoxLayout()
        head.addWidget(label("Users", "h1"))
        head.addStretch()
        add = QPushButton("+ Add user")
        add.setObjectName("primary")
        add.clicked.connect(self._add_user)
        head.addWidget(add)
        lay.addLayout(head)
        lay.addWidget(label("Each user gets their own resume points, watched status and Continue Watching row.", "muted", True))
        for u in users:
            p = QFrame()
            p.setObjectName("panel")
            pl = QHBoxLayout(p)
            pl.addWidget(label(f"<b>{u['username']}</b>  <span style='color:#9aa1b2'>{'admin' if u['is_admin'] else ''}</span>"), 1)
            if u["id"] != self.user["id"]:
                rm = QPushButton("Remove")
                rm.setObjectName("danger")
                rm.clicked.connect(partial(self._del_user, u))
                pl.addWidget(rm)
            lay.addWidget(p)
        lay.addStretch()

    def _add_user(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Add user")
        form = QFormLayout(dlg)
        name, pw, adm = QLineEdit(), QLineEdit(), QCheckBox("Can manage libraries and settings")
        pw.setEchoMode(QLineEdit.Password)
        form.addRow("Username", name)
        form.addRow("Password", pw)
        form.addRow("Admin", adm)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if dlg.exec():
            run_bg(lambda: self.api.post("/api/users", {"username": name.text(), "password": pw.text(), "is_admin": adm.isChecked()}),
                   lambda _r: self.refresh())

    def _del_user(self, u) -> None:
        if QMessageBox.question(self, "Remove user", f"Remove {u['username']}?") == QMessageBox.Yes:
            run_bg(lambda: self.api.delete(f"/api/users/{u['id']}"), lambda _r: self.refresh())

    # -- playback
    def play_item(self, item_id: int, start: float | None = None) -> None:
        def ok(it):
            if it["kind"] == "track":
                self.music.play([it], 0)
                return
            self.music.pause()
            self.stack.setCurrentWidget(self.player)
            try:
                self.player.play(it, start)
            except Exception as e:
                self.stack.setCurrentWidget(self.page)
                QMessageBox.warning(self, "Playback", f"Could not start the player (is libmpv installed?)\n\n{e}")
        run_bg(lambda: self.api.get(f"/api/items/{item_id}"), ok)

    def _player_closed(self) -> None:
        self.stack.setCurrentWidget(self.page)
        self.refresh()

    def closeEvent(self, e) -> None:
        self.player.shutdown()
        self.music.shutdown()
        super().closeEvent(e)


def main() -> None:
    QApplication.setApplicationName(APP_NAME)
    QApplication.setDesktopFileName("pymedia-desktop")
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    app.setWindowIcon(app_icon())
    ensure_mac_login_item()
    w = MainWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

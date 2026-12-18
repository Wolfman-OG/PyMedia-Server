"""Settings, stored as JSON in the data folder."""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

DEFAULTS = {
    "host": "0.0.0.0",
    "port": 8420,
    "tmdb_api_key": "",
    # none | vaapi | nvenc | qsv
    "hwaccel": "none",
    "vaapi_device": "/dev/dri/renderD128",
    # subtitles
    "subtitle_languages": ["en"],
    "auto_download_subtitles": True,
    "save_subtitles_next_to_video": True,
    "opensubtitles_api_key": "",
    "opensubtitles_username": "",
    "opensubtitles_password": "",
    "podnapisi_enabled": True,
    # share with TVs, consoles and apps on the local network (DLNA / UPnP)
    "dlna_enabled": True,
    "dlna_name": "",
    "dlna_uuid": "",
    # minutes between automatic library rescans (0 = off)
    "rescan_interval_minutes": 60,
}

SECRET_KEYS = {"opensubtitles_password"}


def data_dir() -> Path:
    """Where the database, settings and caches live:
    Linux ~/.local/share/pymedia, Windows %LOCALAPPDATA%\\PyMedia, macOS ~/Library/Application Support/PyMedia."""
    env = os.environ.get("PYMEDIA_DATA")
    if env:
        p = Path(env).expanduser()
    elif os.name == "nt":
        p = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "PyMedia"
    elif sys.platform == "darwin":
        p = Path.home() / "Library" / "Application Support" / "PyMedia"
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(Path.home(), ".local", "share")
        p = Path(base) / "pymedia"
    p.mkdir(parents=True, exist_ok=True)
    (p / "cache").mkdir(exist_ok=True)
    (p / "subtitles").mkdir(exist_ok=True)
    return p


class Config:
    def __init__(self) -> None:
        self.path = data_dir() / "config.json"
        self._lock = threading.Lock()
        self.values = dict(DEFAULTS)
        if self.path.exists():
            try:
                self.values.update(json.loads(self.path.read_text("utf-8")))
            except (OSError, ValueError):
                pass
        if os.environ.get("PYMEDIA_PORT"):
            self.values["port"] = int(os.environ["PYMEDIA_PORT"])
        self.save()

    def __getitem__(self, key: str):
        return self.values.get(key, DEFAULTS.get(key))

    def get(self, key: str, default=None):
        return self.values.get(key, default)

    def update(self, changes: dict) -> None:
        with self._lock:
            for k, v in changes.items():
                if k not in DEFAULTS:
                    continue
                if k in SECRET_KEYS and v in (None, "********"):
                    continue  # unchanged secret
                if k == "subtitle_languages":
                    if isinstance(v, str):
                        v = [x.strip().lower() for x in v.split(",") if x.strip()]
                    v = [str(x).lower()[:3] for x in v] or ["en"]
                if k in ("port", "rescan_interval_minutes"):
                    v = int(v)
                if k == "dlna_uuid":
                    continue  # generated once, never changed from outside
                if k in ("auto_download_subtitles", "save_subtitles_next_to_video", "podnapisi_enabled", "dlna_enabled"):
                    v = bool(v)
                self.values[k] = v
            self.save()

    def public(self) -> dict:
        out = dict(self.values)
        for k in SECRET_KEYS:
            if out.get(k):
                out[k] = "********"
        return out

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.values, indent=2), "utf-8")
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass


config = Config()

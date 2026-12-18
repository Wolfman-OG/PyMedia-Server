"""SQLite storage."""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager

from .config import data_dir

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT UNIQUE NOT NULL COLLATE NOCASE,
    pw_hash TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS libraries (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,          -- movies | shows | music | photos
    paths TEXT NOT NULL,         -- JSON list of folders
    last_scan REAL
);
CREATE TABLE IF NOT EXISTS shows (
    id INTEGER PRIMARY KEY,
    library_id INTEGER NOT NULL REFERENCES libraries(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    year INTEGER,
    overview TEXT,
    rating REAL,
    poster TEXT,
    backdrop TEXT,
    tmdb_id INTEGER,
    imdb_id TEXT,
    meta_done INTEGER NOT NULL DEFAULT 0,
    UNIQUE(library_id, name)
);
CREATE TABLE IF NOT EXISTS albums (
    id INTEGER PRIMARY KEY,
    library_id INTEGER NOT NULL REFERENCES libraries(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    artist TEXT NOT NULL,
    year INTEGER,
    cover TEXT,
    UNIQUE(library_id, title, artist)
);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    library_id INTEGER NOT NULL REFERENCES libraries(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,          -- movie | episode | track | photo
    path TEXT NOT NULL UNIQUE,
    size INTEGER, mtime REAL,
    title TEXT, sort_title TEXT, year INTEGER,
    show_id INTEGER REFERENCES shows(id) ON DELETE SET NULL,
    season INTEGER, episode INTEGER,
    album_id INTEGER REFERENCES albums(id) ON DELETE SET NULL,
    artist TEXT, track_no INTEGER, disc_no INTEGER,
    duration REAL, taken_at TEXT,
    width INTEGER, height INTEGER,
    container TEXT, vcodec TEXT, acodec TEXT,
    overview TEXT, rating REAL,
    poster TEXT, backdrop TEXT,
    tmdb_id INTEGER, imdb_id TEXT,
    meta_done INTEGER NOT NULL DEFAULT 0,
    subs_scanned INTEGER NOT NULL DEFAULT 0,
    added_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_items_lib ON items(library_id, kind);
CREATE INDEX IF NOT EXISTS ix_items_show ON items(show_id);
CREATE INDEX IF NOT EXISTS ix_items_album ON items(album_id);
CREATE TABLE IF NOT EXISTS progress (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    position REAL NOT NULL DEFAULT 0,
    duration REAL,
    watched INTEGER NOT NULL DEFAULT 0,
    updated REAL NOT NULL,
    PRIMARY KEY(user_id, item_id)
);
CREATE TABLE IF NOT EXISTS subtitles (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    source TEXT NOT NULL,        -- local | embedded | opensubtitles | podnapisi
    lang TEXT,
    label TEXT,
    path TEXT,                   -- file path (local/downloaded)
    stream_index INTEGER,        -- subtitle stream number (embedded)
    codec TEXT,
    forced INTEGER NOT NULL DEFAULT 0,
    text_based INTEGER NOT NULL DEFAULT 1,
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_subs_item ON subtitles(item_id);
CREATE TABLE IF NOT EXISTS seasons (
    show_id INTEGER NOT NULL REFERENCES shows(id) ON DELETE CASCADE,
    season INTEGER NOT NULL,
    name TEXT, overview TEXT, year INTEGER, poster TEXT,
    PRIMARY KEY(show_id, season)
);
CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS sub_attempts (
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    lang TEXT NOT NULL,
    last_attempt REAL NOT NULL,
    result TEXT,
    PRIMARY KEY(item_id, lang)
);
"""

_local = threading.local()
_init_lock = threading.Lock()
_initialized = False


def db_path():
    return data_dir() / "pymedia.db"


def connect() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(db_path(), timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        _local.conn = conn
    return conn


# columns added after version 2.0.0; added to existing databases on start-up
MIGRATIONS = {
    "items": ["genres TEXT", "cast_list TEXT", "director TEXT", "tagline TEXT", "content_rating TEXT",
              "meta_source TEXT", "meta_id TEXT", "meta_tried REAL", "poster_locked INTEGER NOT NULL DEFAULT 0",
              "backdrop_locked INTEGER NOT NULL DEFAULT 0", "match_locked INTEGER NOT NULL DEFAULT 0",
              "airdate TEXT", "runtime INTEGER", "meta_error TEXT", "web_url TEXT"],
    "shows": ["genres TEXT", "cast_list TEXT", "network TEXT", "status TEXT", "display_name TEXT",
              "meta_source TEXT", "meta_id TEXT", "meta_tried REAL", "poster_locked INTEGER NOT NULL DEFAULT 0",
              "backdrop_locked INTEGER NOT NULL DEFAULT 0", "match_locked INTEGER NOT NULL DEFAULT 0",
              "alt_name TEXT", "premiered TEXT", "ended TEXT", "runtime INTEGER", "creators TEXT", "web_url TEXT",
              "meta_error TEXT"],
    "albums": ["meta_done INTEGER NOT NULL DEFAULT 0", "meta_tried REAL", "cover_locked INTEGER NOT NULL DEFAULT 0",
               "meta_error TEXT"],
}


def init() -> None:
    global _initialized
    with _init_lock:
        if _initialized:
            return
        c = connect()
        c.executescript(SCHEMA)
        for table, cols in MIGRATIONS.items():
            have = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
            for col in cols:
                if col.split()[0] not in have:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {col}")
        c.commit()
        _initialized = True


@contextmanager
def tx():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def q(sql: str, args=()) -> list[dict]:
    return [dict(r) for r in connect().execute(sql, args).fetchall()]


def q1(sql: str, args=()) -> dict | None:
    r = connect().execute(sql, args).fetchone()
    return dict(r) if r else None


def run(sql: str, args=()) -> int:
    with tx() as c:
        cur = c.execute(sql, args)
        return cur.lastrowid

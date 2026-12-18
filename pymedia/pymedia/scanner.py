"""Library scanning: finds new, changed and deleted files and reads their details."""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path

from . import db
from .media import AUDIO_EXT, PHOTO_EXT, VIDEO_EXT, extract_cover, probe

log = logging.getLogger("pymedia.scanner")

EP_PATTERNS = [
    re.compile(r"^(?P<show>.*?)[\s._-]*[Ss](?P<s>\d{1,2})[\s._-]*[Ee](?P<e>\d{1,3})"),
    re.compile(r"^(?P<show>.*?)[\s._-]+(?P<s>\d{1,2})x(?P<e>\d{2,3})\b"),
    re.compile(r"^(?P<show>.*?)[\s._-]*Season[\s._-]*(?P<s>\d{1,2})[\s._-]*Episode[\s._-]*(?P<e>\d{1,3})", re.I),
]
EP_ONLY = re.compile(r"(?:^|[\s._-])(?:[Ee]p?|Episode)[\s._-]*(?P<e>\d{1,3})(?:\D|$)")
SEASON_DIR = re.compile(r"^(?:season|series|s)[\s._-]*(\d{1,2})$", re.I)
YEAR = re.compile(r"[\(\[\s._-]((?:19|20)\d{2})(?:[\)\]\s._-]|$)")
JUNK = re.compile(
    r"[\s._-](?:2160p|1080p|720p|480p|4k|uhd|bluray|blu-ray|brrip|bdrip|web-?dl|webrip|hdtv|dvdrip|xvid|divx|x264|x265|h\.?264|h\.?265|hevc|aac|ac3|dts|remux|proper|repack|extended|unrated|hdr)\b.*$",
    re.I,
)

_lock = threading.Lock()
status = {"running": False, "library": None, "done": 0, "total": 0, "message": "", "last_finished": None}


# "(2002)", "[2002]", "(2002 - 2015)", "(2002-)" and unclosed "(2002 - 2015"
YEAR_GROUP = re.compile(r"[\(\[]\s*((?:19|20)\d{2})(?:\s*[-\u2013\u2014]\s*(?:(?:19|20)\d{2}|present|now)?)?\s*[\)\]]?", re.I)


def split_year(name: str) -> tuple[str, int | None]:
    """'Foyles War (2002 - 2015)' -> ('Foyles War', 2002)"""
    m = YEAR_GROUP.search(name)
    if not m:
        return name, None
    return (name[:m.start()] + " " + name[m.end():]).strip(), int(m.group(1))


def clean_title(s: str) -> str:
    s = YEAR_GROUP.sub(" ", s)
    s = JUNK.sub("", s)
    s = re.sub(r"[._]+", " ", s)
    s = re.sub(r"\s*[\(\[]\s*[\)\]]", "", s)
    s = re.sub(r"\s+", " ", s).strip(" -_[]()")
    return s


def parse_movie(path: Path) -> tuple[str, int | None]:
    stem = path.stem
    m = YEAR.search(" " + stem + " ")
    year = int(m.group(1)) if m else None
    title = stem[: m.start()] if m and m.start() > 1 else stem
    title = clean_title(title)
    if not title or title.lower() in ("movie", "video", "film"):
        p = path.parent.name
        m2 = YEAR.search(" " + p + " ")
        title = clean_title(p[: m2.start()] if m2 and m2.start() > 1 else p)
        year = year or (int(m2.group(1)) if m2 else None)
    return title or stem, year


def parse_episode(path: Path, root: Path) -> dict:
    """show, show_year, alt_name (the show name as written in the file name), season, episode, title."""
    stem = path.stem
    rel_parts = path.relative_to(root).parts[:-1]
    folder_show = None
    folder_season = None
    for part in rel_parts:
        sm = SEASON_DIR.match(part.strip())
        if sm:
            folder_season = int(sm.group(1))
        elif folder_show is None:
            folder_show = part
    year = None
    if folder_show:
        _, year = split_year(folder_show)
    for pat in EP_PATTERNS:
        m = pat.search(stem)
        if m:
            file_show = clean_title(m.group("show"))
            rest = clean_title(stem[m.end():])
            show = clean_title(folder_show) if folder_show else file_show
            return {"show": show or file_show or "Unknown show", "show_year": year,
                    "alt_name": file_show if file_show and file_show != show else None,
                    "season": int(m.group("s")), "episode": int(m.group("e")), "title": rest or None}
    m = EP_ONLY.search(stem)
    show = clean_title(folder_show) if folder_show else clean_title(stem)
    return {"show": show or "Unknown show", "show_year": year, "alt_name": None,
            "season": folder_season or 1, "episode": int(m.group("e")) if m else 0, "title": None}


def _int(v) -> int | None:
    try:
        return int(str(v).split("/")[0])
    except (TypeError, ValueError):
        return None


def read_audio_tags(path: Path) -> dict:
    out = {"title": None, "artist": None, "album": None, "albumartist": None, "track": None,
           "disc": None, "year": None, "duration": None}
    try:
        import mutagen
        f = mutagen.File(str(path), easy=True)
        if f is not None:
            tags = f.tags or {}
            def g(k):
                v = tags.get(k)
                v = v[0] if isinstance(v, list) and v else v
                return str(v).strip() if v is not None and str(v).strip() else None
            out.update(title=g("title"), artist=g("artist"), album=g("album"), albumartist=g("albumartist"),
                       track=_int(g("tracknumber")), disc=_int(g("discnumber")), year=_int((g("date") or "")[:4]))
            if getattr(f, "info", None) and getattr(f.info, "length", None):
                out["duration"] = float(f.info.length)
    except Exception as e:  # mutagen raises many types
        log.debug("tag read failed %s: %s", path, e)
    if not out["title"]:
        m = re.match(r"^(\d{1,3})[\s._-]+(.*)$", path.stem)
        if m:
            out["track"] = out["track"] or int(m.group(1))
            out["title"] = m.group(2).strip()
        else:
            out["title"] = path.stem
    if out["track"] is None:
        m = re.match(r"^(\d{1,3})[\s._-]", path.stem)
        if m:
            out["track"] = int(m.group(1))
    if not out["album"]:
        out["album"] = path.parent.name
    if not out["artist"]:
        out["artist"] = path.parent.parent.name if path.parent.parent != path.parent else "Unknown artist"
    return out


def read_photo(path: Path) -> dict:
    out = {"taken_at": None, "width": None, "height": None}
    try:
        from PIL import Image
        with Image.open(path) as im:
            out["width"], out["height"] = im.size
            exif = im.getexif()
            dt = exif.get_ifd(0x8769).get(36867) or exif.get(306)
            if dt:
                out["taken_at"] = str(dt).replace(":", "-", 2)
    except Exception:
        pass
    if not out["taken_at"]:
        out["taken_at"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(path.stat().st_mtime))
    return out


def _album_cover(path: Path) -> str | None:
    for name in ("cover.jpg", "folder.jpg", "cover.png", "front.jpg", "album.jpg", "Cover.jpg", "Folder.jpg"):
        p = path.parent / name
        if p.exists():
            return str(p)
    c = extract_cover(str(path))
    return str(c) if c else None


def _get_show(library_id: int, name: str, year: int | None = None, alt: str | None = None) -> int:
    row = db.q1("SELECT id, year, alt_name FROM shows WHERE library_id=? AND name=?", (library_id, name))
    if row:
        if (year and not row["year"]) or (alt and not row["alt_name"]):
            db.run("UPDATE shows SET year=COALESCE(year,?), alt_name=COALESCE(alt_name,?) WHERE id=?", (year, alt, row["id"]))
        return row["id"]
    return db.run("INSERT INTO shows(library_id,name,year,alt_name) VALUES(?,?,?,?)", (library_id, name, year, alt))


def repair_names() -> None:
    """One-time fixes for libraries scanned by older versions:
    show names that kept a year range, e.g. 'Foyles War (2002 - 2015', and lookups that failed because of it."""
    done = db.q1("SELECT value FROM app_meta WHERE key='names_v22'")
    if done:
        return
    for sh in db.q("SELECT * FROM shows"):
        raw, year = split_year(sh["name"])
        new = clean_title(raw) or sh["name"]
        if new == sh["name"]:
            continue
        other = db.q1("SELECT id FROM shows WHERE library_id=? AND name=? AND id!=?", (sh["library_id"], new, sh["id"]))
        if other:  # merge into the show that already has the clean name
            db.run("UPDATE items SET show_id=? WHERE show_id=?", (other["id"], sh["id"]))
            db.run("DELETE FROM shows WHERE id=?", (sh["id"],))
        else:
            db.run("UPDATE shows SET name=?, year=COALESCE(year,?) WHERE id=?", (new, year, sh["id"]))
    # give everything that was "not found" another go with the improved names and sources
    db.run("UPDATE shows SET meta_done=0 WHERE meta_done=2")
    db.run("UPDATE items SET meta_done=0 WHERE meta_done=2")
    db.run("UPDATE albums SET meta_done=0 WHERE meta_done=2")
    # file-name show names for existing episodes (helps matching)
    for sh in db.q("SELECT s.id, s.name, l.paths, (SELECT path FROM items WHERE show_id=s.id LIMIT 1) AS p "
                   "FROM shows s JOIN libraries l ON l.id=s.library_id WHERE s.alt_name IS NULL"):
        if not sh["p"]:
            continue
        for root in json.loads(sh["paths"]):
            try:
                info = parse_episode(Path(sh["p"]), Path(root))
            except ValueError:
                continue
            db.run("UPDATE shows SET alt_name=?, year=COALESCE(year,?) WHERE id=?", (info["alt_name"], info["show_year"], sh["id"]))
            break
    db.run("INSERT OR REPLACE INTO app_meta(key,value) VALUES('names_v22','1')")


def _get_album(library_id: int, title: str, artist: str, year, cover) -> int:
    row = db.q1("SELECT id, cover FROM albums WHERE library_id=? AND title=? AND artist=?", (library_id, title, artist))
    if row:
        if not row["cover"] and cover:
            db.run("UPDATE albums SET cover=? WHERE id=?", (cover, row["id"]))
        return row["id"]
    return db.run("INSERT INTO albums(library_id,title,artist,year,cover) VALUES(?,?,?,?,?)",
                  (library_id, title, artist, year, cover))


def index_file(lib: dict, root: Path, path: Path, st: os.stat_result, existing_id: int | None) -> int:
    kind_map = {"movies": "movie", "shows": "episode", "music": "track", "photos": "photo"}
    kind = kind_map[lib["kind"]]
    fields: dict = {"library_id": lib["id"], "kind": kind, "path": str(path), "size": st.st_size, "mtime": st.st_mtime,
                    "meta_done": 0, "subs_scanned": 0}
    if kind in ("movie", "episode"):
        info = probe(str(path))
        fields.update(duration=info.get("duration"), container=info.get("container"), vcodec=info.get("vcodec"),
                      acodec=info.get("acodec"), width=info.get("width"), height=info.get("height"))
        if kind == "movie":
            title, year = parse_movie(path)
            fields.update(title=title, year=year, sort_title=re.sub(r"^(the|a|an)\s+", "", title.lower()))
        else:
            ep = parse_episode(path, root)
            s, e = ep["season"], ep["episode"]
            fields.update(show_id=_get_show(lib["id"], ep["show"], ep["show_year"], ep["alt_name"]), season=s, episode=e,
                          title=ep["title"] or f"Episode {e}", sort_title=f"{s:03d}{e:04d}")
    elif kind == "track":
        t = read_audio_tags(path)
        artist = t["albumartist"] or t["artist"] or "Unknown artist"
        info = probe(str(path))
        fields.update(title=t["title"], artist=t["artist"] or artist, year=t["year"], track_no=t["track"],
                      disc_no=t["disc"], duration=t["duration"] or info.get("duration"), acodec=info.get("acodec"),
                      container=info.get("container"),
                      album_id=_get_album(lib["id"], t["album"], artist, t["year"], _album_cover(path)),
                      sort_title=f"{(t['disc'] or 1):02d}{(t['track'] or 0):04d}{(t['title'] or '').lower()}")
    else:
        p = read_photo(path)
        fields.update(title=path.stem, taken_at=p["taken_at"], width=p["width"], height=p["height"],
                      sort_title=p["taken_at"], meta_done=1, subs_scanned=1)
    if existing_id:
        sets = ", ".join(f"{k}=?" for k in fields)
        db.run(f"UPDATE items SET {sets} WHERE id=?", (*fields.values(), existing_id))
        db.run("DELETE FROM subtitles WHERE item_id=? AND source IN ('local','embedded')", (existing_id,))
        return existing_id
    fields["added_at"] = time.time()
    cols = ", ".join(fields)
    return db.run(f"INSERT INTO items({cols}) VALUES({', '.join('?' * len(fields))})", tuple(fields.values()))


def scan_library(library_id: int) -> dict:
    lib = db.q1("SELECT * FROM libraries WHERE id=?", (library_id,))
    if not lib:
        return {}
    exts = {"movies": VIDEO_EXT, "shows": VIDEO_EXT, "music": AUDIO_EXT, "photos": PHOTO_EXT}[lib["kind"]]
    roots = [Path(p).expanduser() for p in json.loads(lib["paths"])]
    known = {r["path"]: r for r in db.q("SELECT id, path, size, mtime FROM items WHERE library_id=?", (library_id,))}
    found: list[tuple[Path, Path, os.stat_result]] = []
    for root in roots:
        if not root.is_dir():
            log.warning("Library folder missing: %s", root)
            continue
        for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d.lower() not in ("@eadir", "$recycle.bin")]
            for fn in filenames:
                if fn.startswith("."):
                    continue
                p = Path(dirpath) / fn
                if p.suffix.lower() in exts:
                    try:
                        found.append((root, p, p.stat()))
                    except OSError:
                        pass
    status.update(total=len(found), done=0, library=lib["name"])
    added = changed = 0
    seen = set()
    for root, p, st in found:
        sp = str(p)
        seen.add(sp)
        k = known.get(sp)
        try:
            if k is None:
                index_file(lib, root, p, st, None)
                added += 1
            elif k["size"] != st.st_size or abs((k["mtime"] or 0) - st.st_mtime) > 1:
                index_file(lib, root, p, st, k["id"])
                changed += 1
        except Exception as e:
            log.exception("Failed to index %s: %s", p, e)
        status["done"] += 1
    removed = [k["id"] for sp, k in known.items() if sp not in seen]
    for item_id in removed:
        db.run("DELETE FROM items WHERE id=?", (item_id,))
    # drop empty shows/albums
    db.run("DELETE FROM shows WHERE library_id=? AND id NOT IN (SELECT DISTINCT show_id FROM items WHERE show_id IS NOT NULL)", (library_id,))
    db.run("DELETE FROM albums WHERE library_id=? AND id NOT IN (SELECT DISTINCT album_id FROM items WHERE album_id IS NOT NULL)", (library_id,))
    db.run("UPDATE libraries SET last_scan=? WHERE id=?", (time.time(), library_id))
    return {"added": added, "changed": changed, "removed": len(removed)}


_queue: list[int] = []
_queue_lock = threading.Lock()


def scan(library_ids: list[int] | None = None) -> bool:
    """Scan libraries in a background thread. Requests made while a scan is running are
    queued and done straight after it. Returns True if a new scan thread was started."""
    ids = library_ids if library_ids is not None else [r["id"] for r in db.q("SELECT id FROM libraries")]
    with _queue_lock:
        for i in ids:
            if i not in _queue:
                _queue.append(i)
    if not _lock.acquire(blocking=False):
        return False

    def worker():
        from . import metadata, subtitles
        db.init()
        results = []
        try:
            status.update(running=True, message="Scanning")
            try:
                repair_names()
            except Exception as e:
                log.warning("name repair failed: %s", e)
            while True:
                with _queue_lock:
                    if not _queue:
                        break
                    lid = _queue.pop(0)
                status["message"] = "Scanning"
                r = scan_library(lid)
                results.append(r)
                status["message"] = "Fetching posters and info"
                try:
                    metadata.enrich_library(lid)
                except Exception as e:
                    log.warning("metadata failed: %s", e)
                status["message"] = "Finding subtitles"
                subtitles.index_local_for_library(lid)
            subtitles.worker.wake()
            status["message"] = "Done: " + ", ".join(
                f"{r.get('added', 0)} added, {r.get('changed', 0)} changed, {r.get('removed', 0)} removed" for r in results if r)
        finally:
            status.update(running=False, last_finished=time.time())
            _lock.release()
            with _queue_lock:
                again = bool(_queue)
            if again:  # something was queued in the moment between the loop and releasing the lock
                scan([])

    threading.Thread(target=worker, daemon=True, name="scanner").start()
    return True

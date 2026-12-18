"""HTTP API and web UI."""
from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import subprocess
from urllib.parse import quote
import os

import threading
import time
from pathlib import Path

from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, auth, db, dlna, media, metadata, scanner, subtitles
from .auth import admin_user, current_user
from .config import config

log = logging.getLogger("pymedia")
STATIC = Path(__file__).parent / "static"
app = FastAPI(title="PyMedia", version=__version__)


@app.on_event("startup")
def _startup() -> None:
    db.init()
    subtitles.worker.start()
    subtitles.worker.wake()
    threading.Thread(target=_rescan_loop, daemon=True, name="rescan").start()
    dlna.start()


@app.on_event("shutdown")
def _shutdown() -> None:
    dlna.ssdp.stop()  # tell devices we're leaving
    if not media.have_ffmpeg():
        log.warning("FFmpeg was not found. Playback of most formats and thumbnails need it.")


def _rescan_loop() -> None:
    db.init()
    time.sleep(20)
    scanner.scan()  # pick up changes made while the server was off
    while True:
        mins = config["rescan_interval_minutes"]
        time.sleep(max(5, mins or 60) * 60)
        if mins:
            scanner.scan()


# ------------------------------------------------------------------ helpers

def _item(item_id: int) -> dict:
    it = db.q1("SELECT * FROM items WHERE id=?", (item_id,))
    if not it:
        raise HTTPException(404, "Not found")
    return it


def _progress_map(user_id: int, ids: list[int]) -> dict[int, dict]:
    if not ids:
        return {}
    rows = db.q(f"SELECT * FROM progress WHERE user_id=? AND item_id IN ({','.join('?' * len(ids))})", (user_id, *ids))
    return {r["item_id"]: r for r in rows}


PUBLIC_ITEM = ("id", "library_id", "kind", "title", "year", "show_id", "season", "episode", "album_id", "artist",
               "track_no", "disc_no", "duration", "taken_at", "width", "height", "overview", "rating", "added_at",
               "container", "vcodec", "acodec")


def _jl(v) -> list:
    try:
        return json.loads(v) if v else []
    except ValueError:
        return []


def cast_out(raw) -> list[dict]:
    """Cast for clients: name, character and whether there's a photo (served by /api/cast/...)."""
    out = []
    for c in _jl(raw):
        if isinstance(c, str):
            c = {"name": c}
        out.append({"name": c.get("name"), "character": c.get("character"),
                    "has_photo": bool(c.get("photo") and os.path.exists(c["photo"]))})
    return out


def item_out(it: dict, prog: dict | None = None) -> dict:
    o = {k: it.get(k) for k in PUBLIC_ITEM}
    o["filename"] = Path(it["path"]).name
    o["has_poster"] = bool(it.get("poster")) or it["kind"] in ("movie", "episode", "photo")
    if it["kind"] in ("movie", "episode"):
        for k in ("director", "tagline", "content_rating", "meta_source", "airdate", "runtime", "web_url", "imdb_id"):
            o[k] = it.get(k)
        o["genres"] = _jl(it.get("genres"))
        o["cast"] = cast_out(it.get("cast_list"))
    if prog:
        o["position"] = prog["position"]
        o["watched"] = bool(prog["watched"])
    else:
        o["position"], o["watched"] = 0, False
    return o


def _send_file(path: str, request: Request, media_type: str | None = None) -> Response:
    """File response with HTTP range support (needed for seeking)."""
    try:
        size = os.path.getsize(path)
    except OSError:
        raise HTTPException(404, "File missing on disk")
    media_type = media_type or mimetypes.guess_type(path)[0] or "application/octet-stream"
    if path.lower().endswith(".mkv"):
        media_type = "video/x-matroska"
    rng = request.headers.get("range")
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "no-cache"}
    if not rng or not rng.startswith("bytes="):
        return FileResponse(path, media_type=media_type, headers=headers)
    try:
        start_s, end_s = rng[6:].split(",")[0].split("-")
        if start_s == "":
            start = max(0, size - int(end_s))
            end = size - 1
        else:
            start = int(start_s)
            end = int(end_s) if end_s else size - 1
    except ValueError:
        raise HTTPException(416, "Bad range")
    if start >= size:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
    end = min(end, size - 1)
    length = end - start + 1

    def body():
        with open(path, "rb") as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(1 << 20, left))
                if not chunk:
                    break
                left -= len(chunk)
                yield chunk

    headers.update({"Content-Range": f"bytes {start}-{end}/{size}", "Content-Length": str(length)})
    return StreamingResponse(body(), status_code=206, media_type=media_type, headers=headers)


async def _pipe(cmd: list[str], request: Request, media_type: str) -> StreamingResponse:
    """Stream ffmpeg's output. Reads happen in a worker thread, which works the same with
    every asyncio event loop (Windows included); ffmpeg is stopped when the viewer leaves."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                            **media.NO_WINDOW)

    async def body():
        try:
            while True:
                chunk = await asyncio.to_thread(proc.stdout.read, 256 * 1024)
                if not chunk:
                    break
                yield chunk
                if await request.is_disconnected():
                    break
        finally:
            if proc.poll() is None:
                proc.kill()
            try:
                await asyncio.to_thread(proc.wait, 10)
            except subprocess.TimeoutExpired:
                pass
            proc.stdout.close()

    return StreamingResponse(body(), media_type=media_type, headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------ auth

@app.get("/api/status")
def status():
    return {"name": "PyMedia", "version": __version__, "needs_setup": auth.needs_setup(), "ffmpeg": media.have_ffmpeg()}


@app.post("/api/auth/setup")
def setup(body: dict = Body(...)):
    if not auth.needs_setup():
        raise HTTPException(403, "Setup is already done")
    auth.create_user(body.get("username", ""), body.get("password", ""), True)
    token, user = auth.login(body["username"], body["password"])
    return {"token": token, "user": user}


@app.post("/api/auth/login")
def login(body: dict = Body(...)):
    token, user = auth.login(body.get("username", ""), body.get("password", ""))
    return {"token": token, "user": user}


@app.post("/api/auth/logout")
def logout(request: Request, user=Depends(current_user)):
    db.run("DELETE FROM sessions WHERE token=?", (auth.token_from_request(request),))
    return {"ok": True}


@app.get("/api/me")
def me(user=Depends(current_user)):
    return {**auth.public_user(user), "subtitle_languages": config["subtitle_languages"]}


@app.post("/api/me/password")
def change_password(body: dict = Body(...), user=Depends(current_user)):
    if not auth.check_password(body.get("old", ""), user["pw_hash"]):
        raise HTTPException(400, "Current password is wrong")
    if len(body.get("new", "")) < 4:
        raise HTTPException(400, "New password is too short")
    db.run("UPDATE users SET pw_hash=? WHERE id=?", (auth.hash_password(body["new"]), user["id"]))
    return {"ok": True}


@app.get("/api/users")
def users(_=Depends(admin_user)):
    return [auth.public_user(u) for u in db.q("SELECT * FROM users ORDER BY username")]


@app.post("/api/users")
def add_user(body: dict = Body(...), _=Depends(admin_user)):
    uid = auth.create_user(body.get("username", ""), body.get("password", ""), bool(body.get("is_admin")))
    return {"id": uid}


@app.delete("/api/users/{uid}")
def del_user(uid: int, admin=Depends(admin_user)):
    if uid == admin["id"]:
        raise HTTPException(400, "You can't delete your own account")
    db.run("DELETE FROM users WHERE id=?", (uid,))
    return {"ok": True}


# ------------------------------------------------------------------ settings

@app.get("/api/settings")
def get_settings(_=Depends(admin_user)):
    return config.public()


@app.put("/api/settings")
def put_settings(body: dict = Body(...), _=Depends(admin_user)):
    before = (config["dlna_enabled"], config["dlna_name"])
    config.update(body)
    if (config["dlna_enabled"], config["dlna_name"]) != before:
        threading.Thread(target=dlna.restart, daemon=True).start()
    subtitles.worker.status["paused_until"] = 0
    subtitles.worker.wake()
    return config.public()


@app.get("/api/browse")
def browse(path: str = "~", _=Depends(admin_user)):
    """Folder picker for adding libraries from the web UI."""
    p = Path(path).expanduser().resolve()
    if not p.is_dir():
        raise HTTPException(404, "Not a folder")
    dirs = []
    try:
        for c in sorted(p.iterdir(), key=lambda x: x.name.lower()):
            if c.is_dir() and not c.name.startswith("."):
                dirs.append(c.name)
    except PermissionError:
        pass
    return {"path": str(p), "parent": str(p.parent) if p != p.parent else None, "dirs": dirs}


# ------------------------------------------------------------------ libraries

def _lib_out(l: dict) -> dict:
    n = db.q1("SELECT COUNT(*) n FROM items WHERE library_id=?", (l["id"],))["n"]
    return {**l, "paths": json.loads(l["paths"]), "count": n}


@app.get("/api/libraries")
def libraries(_=Depends(current_user)):
    return [_lib_out(l) for l in db.q("SELECT * FROM libraries ORDER BY name")]


def _validate_lib(body: dict) -> tuple[str, str, list[str]]:
    name = (body.get("name") or "").strip()
    kind = body.get("kind")
    paths = [str(Path(p).expanduser()) for p in body.get("paths", []) if str(p).strip()]
    if not name or kind not in ("movies", "shows", "music", "photos"):
        raise HTTPException(400, "Name and a type (movies, shows, music, photos) are required")
    if not paths:
        raise HTTPException(400, "Add at least one folder")
    missing = [p for p in paths if not Path(p).is_dir()]
    if missing:
        raise HTTPException(400, "Folder not found on the server: " + ", ".join(missing))
    return name, kind, paths


@app.post("/api/libraries")
def add_library(body: dict = Body(...), _=Depends(admin_user)):
    name, kind, paths = _validate_lib(body)
    lid = db.run("INSERT INTO libraries(name,kind,paths) VALUES(?,?,?)", (name, kind, json.dumps(paths)))
    scanner.scan([lid])
    return _lib_out(db.q1("SELECT * FROM libraries WHERE id=?", (lid,)))


@app.put("/api/libraries/{lid}")
def edit_library(lid: int, body: dict = Body(...), _=Depends(admin_user)):
    old = db.q1("SELECT * FROM libraries WHERE id=?", (lid,))
    if not old:
        raise HTTPException(404, "No such library")
    name, _kind, paths = _validate_lib({**body, "kind": old["kind"]})
    db.run("UPDATE libraries SET name=?, paths=? WHERE id=?", (name, json.dumps(paths), lid))
    scanner.scan([lid])
    return _lib_out(db.q1("SELECT * FROM libraries WHERE id=?", (lid,)))


@app.delete("/api/libraries/{lid}")
def del_library(lid: int, _=Depends(admin_user)):
    db.run("DELETE FROM libraries WHERE id=?", (lid,))
    return {"ok": True}


@app.post("/api/libraries/{lid}/scan")
def scan_lib(lid: int, _=Depends(admin_user)):
    return {"started": scanner.scan([lid])}


@app.post("/api/scan")
def scan_all(_=Depends(admin_user)):
    return {"started": scanner.scan()}


@app.get("/api/scan/status")
def scan_status(_=Depends(current_user)):
    return {"scan": scanner.status, "subtitles": subtitles.worker.status}


@app.get("/api/libraries/{lid}/items")
def library_items(lid: int, sort: str = "title", user=Depends(current_user)):
    lib = db.q1("SELECT * FROM libraries WHERE id=?", (lid,))
    if not lib:
        raise HTTPException(404, "No such library")
    order = {"title": "sort_title COLLATE NOCASE", "added": "added_at DESC", "year": "year DESC"}.get(sort, "sort_title")
    if lib["kind"] == "shows":
        sorder = {"title": "s.name COLLATE NOCASE", "added": "added DESC", "year": "s.year DESC"}.get(sort, "s.name")
        rows = db.q(f"""SELECT s.id, COALESCE(s.display_name, s.name) AS title, s.year, s.rating, s.overview, COUNT(i.id) AS episodes,
                        MAX(i.added_at) AS added,
                        SUM(CASE WHEN p.watched=1 THEN 1 ELSE 0 END) AS watched_count
                        FROM shows s JOIN items i ON i.show_id=s.id
                        LEFT JOIN progress p ON p.item_id=i.id AND p.user_id=?
                        WHERE s.library_id=? GROUP BY s.id ORDER BY {sorder}""", (user["id"], lid))
        return {"library": _lib_out(lib), "type": "shows", "items": rows}
    if lib["kind"] == "music":
        aorder = {"title": "a.title COLLATE NOCASE", "added": "added DESC", "year": "a.year DESC"}.get(sort, "a.artist")
        rows = db.q(f"""SELECT a.id, a.title, a.artist, a.year, COUNT(i.id) AS tracks, MAX(i.added_at) AS added
                        FROM albums a JOIN items i ON i.album_id=a.id WHERE a.library_id=?
                        GROUP BY a.id ORDER BY {aorder}""", (lid,))
        return {"library": _lib_out(lib), "type": "albums", "items": rows}
    if lib["kind"] == "photos":
        rows = db.q("SELECT * FROM items WHERE library_id=? ORDER BY taken_at DESC", (lid,))
        return {"library": _lib_out(lib), "type": "photos", "items": [item_out(r) for r in rows]}
    rows = db.q(f"SELECT * FROM items WHERE library_id=? ORDER BY {order}", (lid,))
    pm = _progress_map(user["id"], [r["id"] for r in rows])
    return {"library": _lib_out(lib), "type": "movies", "items": [item_out(r, pm.get(r["id"])) for r in rows]}


@app.get("/api/shows/{sid}")
def show(sid: int, user=Depends(current_user)):
    s = db.q1("SELECT * FROM shows WHERE id=?", (sid,))
    if not s:
        raise HTTPException(404, "No such show")
    eps = db.q("SELECT * FROM items WHERE show_id=? ORDER BY season, episode, sort_title", (sid,))
    pm = _progress_map(user["id"], [e["id"] for e in eps])
    seasons: dict[int, list] = {}
    for e in eps:
        seasons.setdefault(e["season"] or 0, []).append(item_out(e, pm.get(e["id"])))
    nxt = next((e for e in eps if not (pm.get(e["id"]) or {}).get("watched")), eps[0] if eps else None)
    info = {k: s[k] for k in ("id", "year", "overview", "rating", "network", "status", "meta_source",
                              "premiered", "ended", "runtime", "web_url", "imdb_id")}
    info.update(name=s["display_name"] or s["name"], genres=_jl(s["genres"]), cast=cast_out(s["cast_list"]),
                creators=_jl(s["creators"]), has_backdrop=bool(s["backdrop"]), episode_count=len(eps))
    if user["is_admin"]:
        info["meta_error"] = s["meta_error"]
    extra = {r["season"]: r for r in db.q("SELECT * FROM seasons WHERE show_id=?", (sid,))}
    season_list = []
    for k, v in sorted(seasons.items()):
        e = extra.get(k) or {}
        season_list.append({"season": k, "episodes": v, "name": e.get("name") or (f"Season {k}" if k else "Specials"),
                            "overview": e.get("overview"), "year": e.get("year") or _year_of(v),
                            "watched": sum(1 for x in v if x["watched"])})
    return {"show": info, "seasons": season_list,
            "next_episode": item_out(nxt, pm.get(nxt["id"])) if nxt else None}


def _year_of(eps: list[dict]):
    dates = sorted(e["airdate"] for e in eps if e.get("airdate"))
    return int(dates[0][:4]) if dates else None


@app.get("/api/albums/{aid}")
def album(aid: int, user=Depends(current_user)):
    a = db.q1("SELECT * FROM albums WHERE id=?", (aid,))
    if not a:
        raise HTTPException(404, "No such album")
    tracks = db.q("SELECT * FROM items WHERE album_id=? ORDER BY COALESCE(disc_no,1), COALESCE(track_no,9999), title", (aid,))
    return {"album": {k: a[k] for k in ("id", "title", "artist", "year")}, "tracks": [item_out(t) for t in tracks]}


@app.get("/api/home")
def home(user=Depends(current_user)):
    cont = db.q("""SELECT i.*, p.position AS ppos FROM progress p JOIN items i ON i.id=p.item_id
                   WHERE p.user_id=? AND p.watched=0 AND p.position>=10 AND i.kind IN ('movie','episode')
                   ORDER BY p.updated DESC LIMIT 20""", (user["id"],))
    out_cont = []
    for c in cont:
        o = item_out(c, {"position": c["ppos"], "watched": 0})
        if c["show_id"]:
            s = db.q1("SELECT COALESCE(display_name, name) AS name FROM shows WHERE id=?", (c["show_id"],))
            o["show_name"] = s["name"] if s else None
        out_cont.append(o)
    rows = []
    for lib in db.q("SELECT * FROM libraries ORDER BY name"):
        if lib["kind"] == "shows":
            items = db.q("""SELECT s.id, COALESCE(s.display_name, s.name) AS title, s.year, MAX(i.added_at) AS added FROM shows s JOIN items i ON i.show_id=s.id
                            WHERE s.library_id=? GROUP BY s.id ORDER BY added DESC LIMIT 20""", (lib["id"],))
            t = "shows"
        elif lib["kind"] == "music":
            items = db.q("""SELECT a.id, a.title, a.artist, a.year, MAX(i.added_at) AS added FROM albums a JOIN items i ON i.album_id=a.id
                            WHERE a.library_id=? GROUP BY a.id ORDER BY added DESC LIMIT 20""", (lib["id"],))
            t = "albums"
        else:
            r = db.q("SELECT * FROM items WHERE library_id=? ORDER BY added_at DESC LIMIT 20", (lib["id"],))
            pm = _progress_map(user["id"], [x["id"] for x in r])
            items = [item_out(x, pm.get(x["id"])) for x in r]
            t = "photos" if lib["kind"] == "photos" else "movies"
        if items:
            rows.append({"library": _lib_out(lib), "type": t, "items": items})
    return {"continue": out_cont, "recent": rows}


@app.get("/api/search")
def search(q: str, user=Depends(current_user)):
    like = f"%{q}%"
    movies = db.q("SELECT * FROM items WHERE kind='movie' AND title LIKE ? ORDER BY title LIMIT 30", (like,))
    shows = db.q("SELECT id, COALESCE(display_name, name) AS title, year FROM shows WHERE name LIKE ? OR display_name LIKE ? ORDER BY title LIMIT 30", (like, like))
    albums = db.q("SELECT id, title, artist, year FROM albums WHERE title LIKE ? OR artist LIKE ? LIMIT 30", (like, like))
    tracks = db.q("SELECT * FROM items WHERE kind='track' AND (title LIKE ? OR artist LIKE ?) LIMIT 30", (like, like))
    eps = db.q("SELECT * FROM items WHERE kind='episode' AND title LIKE ? LIMIT 30", (like,))
    return {"movies": [item_out(m) for m in movies], "shows": shows, "albums": albums,
            "tracks": [item_out(t) for t in tracks], "episodes": [item_out(e) for e in eps]}


# ------------------------------------------------------------------ items

@app.get("/api/items/{item_id}")
def item(item_id: int, user=Depends(current_user)):
    it = _item(item_id)
    o = item_out(it, _progress_map(user["id"], [item_id]).get(item_id))
    o["path"] = it["path"] if user["is_admin"] else None
    o["direct_play"] = media.can_direct_play_video(it) if it["kind"] in ("movie", "episode") else (
        media.can_direct_play_audio(it) if it["kind"] == "track" else True)
    o["subtitles"] = subtitle_list(item_id, user)
    if user["is_admin"]:
        o["meta_error"] = it.get("meta_error")
    o["has_backdrop"] = bool(it.get("backdrop"))
    if it["show_id"]:
        s = db.q1("SELECT COALESCE(display_name, name) AS name, backdrop FROM shows WHERE id=?", (it["show_id"],))
        o["show_name"] = s["name"] if s else None
        o["has_backdrop"] = o["has_backdrop"] or bool(s and s["backdrop"])
        sib = db.q("SELECT id FROM items WHERE show_id=? ORDER BY season, episode, sort_title", (it["show_id"],))
        ids = [x["id"] for x in sib]
        i = ids.index(item_id)
        o["next_id"] = ids[i + 1] if i + 1 < len(ids) else None
        o["prev_id"] = ids[i - 1] if i > 0 else None
    return o


@app.get("/api/items/{item_id}/file")
def item_file(item_id: int, request: Request, _=Depends(current_user)):
    """The original file (direct play, downloads, and the desktop player)."""
    return _send_file(_item(item_id)["path"], request)


@app.get("/api/items/{item_id}/stream")
async def item_stream(item_id: int, request: Request, start: float = 0, quality: str = "original",
                      _=Depends(current_user)):
    """Converted stream for files the browser can't play itself."""
    it = _item(item_id)
    if not media.have_ffmpeg():
        raise HTTPException(500, "FFmpeg is not installed on the server")
    if it["kind"] == "track":
        return await _pipe(media.audio_transcode_cmd(it, start), request, "audio/mpeg")
    return await _pipe(media.video_transcode_cmd(it, start, quality), request, "video/mp4")


def _img(path: str | None) -> Response:
    if not path or not os.path.exists(path):
        raise HTTPException(404, "No image")
    # "no-cache" = the browser checks back (cheaply, via ETag) so a newly chosen poster shows at once
    return FileResponse(path, headers={"Cache-Control": "no-cache"})


@app.get("/api/items/{item_id}/poster")
def item_poster(item_id: int, _=Depends(current_user)):
    it = _item(item_id)
    if it["kind"] == "photo":
        return _img(str(media.image_thumbnail(it["path"]) or ""))
    if it["kind"] == "track" and it["album_id"]:
        return album_cover(it["album_id"])
    if it.get("poster") and os.path.exists(it["poster"]):
        return _img(it["poster"])
    if it["kind"] == "episode" and it["show_id"] and not media.have_ffmpeg():
        return show_poster(it["show_id"])
    t = media.video_thumbnail(it["path"], it["duration"])
    return _img(str(t) if t else None)


@app.get("/api/items/{item_id}/backdrop")
def item_backdrop(item_id: int, _=Depends(current_user)):
    it = _item(item_id)
    if it.get("backdrop"):
        return _img(it["backdrop"])
    if it["show_id"]:
        s = db.q1("SELECT backdrop FROM shows WHERE id=?", (it["show_id"],))
        if s and s["backdrop"]:
            return _img(s["backdrop"])
    raise HTTPException(404, "No backdrop")


@app.get("/api/items/{item_id}/image")
def item_image(item_id: int, request: Request, size: int = 0, _=Depends(current_user)):
    it = _item(item_id)
    if size:
        return _img(str(media.image_thumbnail(it["path"], min(size, 4096)) or ""))
    if Path(it["path"]).suffix.lower() in (".heic", ".tif", ".tiff"):
        return _img(str(media.image_thumbnail(it["path"], 2560) or ""))
    return _send_file(it["path"], request)


@app.get("/api/shows/{sid}/poster")
def show_poster(sid: int, _=Depends(current_user)):
    s = db.q1("SELECT * FROM shows WHERE id=?", (sid,))
    if s and s["poster"]:
        return _img(s["poster"])
    ep = db.q1("SELECT * FROM items WHERE show_id=? ORDER BY season, episode LIMIT 1", (sid,))
    if not ep:
        raise HTTPException(404, "No image")
    t = media.video_thumbnail(ep["path"], ep["duration"])
    return _img(str(t) if t else None)


@app.get("/api/shows/{sid}/backdrop")
def show_backdrop(sid: int, _=Depends(current_user)):
    s = db.q1("SELECT backdrop FROM shows WHERE id=?", (sid,))
    return _img(s["backdrop"] if s else None)


@app.get("/api/albums/{aid}/cover")
def album_cover(aid: int, _=Depends(current_user)):
    a = db.q1("SELECT cover FROM albums WHERE id=?", (aid,))
    return _img(a["cover"] if a else None)


@app.post("/api/progress")
def progress(body: dict = Body(...), user=Depends(current_user)):
    it = _item(int(body["item_id"]))
    pos = float(body.get("position") or 0)
    dur = float(body.get("duration") or it["duration"] or 0)
    watched = 1 if dur and pos / dur > 0.92 else 0
    if watched:
        pos = 0
    db.run("""INSERT INTO progress(user_id,item_id,position,duration,watched,updated) VALUES(?,?,?,?,?,?)
              ON CONFLICT(user_id,item_id) DO UPDATE SET position=excluded.position, duration=excluded.duration,
              watched=MAX(progress.watched, excluded.watched), updated=excluded.updated""",
           (user["id"], it["id"], pos, dur, watched, time.time()))
    return {"watched": bool(watched)}


@app.post("/api/items/{item_id}/watched")
def set_watched(item_id: int, body: dict = Body(...), user=Depends(current_user)):
    _item(item_id)
    w = 1 if body.get("watched") else 0
    db.run("""INSERT INTO progress(user_id,item_id,position,watched,updated) VALUES(?,?,0,?,?)
              ON CONFLICT(user_id,item_id) DO UPDATE SET watched=excluded.watched, position=0, updated=excluded.updated""",
           (user["id"], item_id, w, time.time()))
    return {"ok": True}


@app.get("/api/shows/{sid}/seasons/{n}/poster")
def season_poster(sid: int, n: int, _=Depends(current_user)):
    r = db.q1("SELECT poster FROM seasons WHERE show_id=? AND season=?", (sid, n))
    if r and r["poster"] and os.path.exists(r["poster"]):
        return _img(r["poster"])
    return show_poster(sid)


@app.get("/api/cast/{target}/{tid}/{idx}")
def cast_photo(target: str, tid: int, idx: int, _=Depends(current_user)):
    table = {"item": "items", "show": "shows"}.get(target)
    if not table:
        raise HTTPException(404, "Unknown type")
    row = db.q1(f"SELECT cast_list FROM {table} WHERE id=?", (tid,))
    cast = _jl(row["cast_list"]) if row else []
    if idx >= len(cast) or not isinstance(cast[idx], dict):
        raise HTTPException(404, "No photo")
    return _img(cast[idx].get("photo"))


# ------------------------------------------------------------------ artwork and matching

ART_TABLE = {"item": "items", "show": "shows", "album": "albums"}


def _target_row(target: str, tid: int) -> dict:
    if target not in ART_TABLE:
        raise HTTPException(404, "Unknown type")
    row = db.q1(f"SELECT * FROM {ART_TABLE[target]} WHERE id=?", (tid,))
    if not row:
        raise HTTPException(404, "Not found")
    return row


def _art_column(target: str, art: str) -> str:
    if target == "album":
        return "cover"
    if art not in ("poster", "backdrop"):
        raise HTTPException(400, "type must be poster or backdrop")
    return art


@app.get("/api/art/{target}/{tid}/candidates")
def art_candidates(target: str, tid: int, type: str = "poster", _=Depends(admin_user)):
    row = _target_row(target, tid)
    col = _art_column(target, type)
    cands, errors = metadata.artwork_candidates(target, row, col)
    for c in cands:
        c["preview"] = f"/api/art/local/{c['url'][6:]}" if c["url"].startswith("local:") else _remote_preview(c["url"])
    return {"candidates": cands, "errors": errors}


def _remote_preview(u: str | None) -> str | None:
    return f"/api/art/remote?u={quote(u, safe='')}" if u else None


@app.get("/api/art/remote")
def art_remote(u: str, _=Depends(admin_user)):
    """Online artwork fetched by the server (cached), so clients don't need to reach the image sites."""
    if not u.startswith(("http://", "https://")):
        raise HTTPException(400, "Bad URL")
    path = metadata.download_image(u)
    if not path:
        raise HTTPException(404, "Image not available")
    thumb = media.image_thumbnail(path, 600)
    return _img(str(thumb) if thumb else path)


@app.get("/api/art/local/{key}")
def art_local(key: str, _=Depends(current_user)):
    p = metadata.local_path(key)
    if not p:
        raise HTTPException(404, "Expired, reopen the picker")
    thumb = media.image_thumbnail(p, 600)
    return _img(str(thumb) if thumb else p)


def _set_art(target: str, tid: int, col: str, path: str | None, locked: int) -> None:
    lock = "cover_locked" if col == "cover" else f"{col}_locked"
    db.run(f"UPDATE {ART_TABLE[target]} SET {col}=?, {lock}=? WHERE id=?", (path, locked, tid))


@app.post("/api/art/{target}/{tid}")
def art_choose(target: str, tid: int, body: dict = Body(...), _=Depends(admin_user)):
    _target_row(target, tid)
    col = _art_column(target, body.get("type", "poster"))
    path = metadata.resolve_choice(body.get("url", ""))
    if not path:
        raise HTTPException(400, "Could not get that image")
    _set_art(target, tid, col, path, 1)
    return {"ok": True}


@app.post("/api/art/{target}/{tid}/upload")
async def art_upload(target: str, tid: int, request: Request, type: str = "poster", _=Depends(admin_user)):
    _target_row(target, tid)
    col = _art_column(target, type)
    form = await request.form()
    f = form.get("file")
    if f is None:
        raise HTTPException(400, "No file")
    data = await f.read()
    if len(data) > 30 * 1024 * 1024:
        raise HTTPException(413, "Image too large (30 MB max)")
    try:
        path = metadata.save_uploaded_image(data)
    except Exception:
        raise HTTPException(400, "That file is not an image PyMedia can read")
    _set_art(target, tid, col, path, 1)
    return {"ok": True}


@app.delete("/api/art/{target}/{tid}")
def art_reset(target: str, tid: int, type: str = "poster", _=Depends(admin_user)):
    """Go back to automatic artwork."""
    _target_row(target, tid)
    col = _art_column(target, type)
    _set_art(target, tid, col, None, 0)
    _refresh(target, tid)
    return {"ok": True}


def _refresh(target: str, tid: int) -> None:
    row = _target_row(target, tid)
    if target == "show":
        metadata.refresh_show(row)
    elif target == "album":
        metadata.refresh_album(row)
    elif row["kind"] == "movie":
        metadata.refresh_movie(row)
    elif row["kind"] == "episode" and row["show_id"]:
        metadata.refresh_show(_target_row("show", row["show_id"]))


@app.post("/api/refresh/{target}/{tid}")
def refresh_info(target: str, tid: int, _=Depends(admin_user)):
    _refresh(target, tid)
    return {"ok": True}


@app.post("/api/libraries/{lid}/refresh-metadata")
def refresh_library(lid: int, _=Depends(admin_user)):
    """Look everything up again (keeps posters you chose and matches you fixed)."""
    db.run("UPDATE items SET meta_done=0 WHERE library_id=? AND kind!='photo'", (lid,))
    db.run("UPDATE shows SET meta_done=0 WHERE library_id=?", (lid,))
    db.run("UPDATE albums SET meta_done=0 WHERE library_id=?", (lid,))
    return {"started": scanner.scan([lid])}


@app.get("/api/match/{target}/{tid}")
def match_search(target: str, tid: int, q: str = "", year: int | None = None, _=Depends(admin_user)):
    row = _target_row(target, tid)
    if target == "item" and row["kind"] != "movie":
        raise HTTPException(400, "Fix the match on the show instead")
    if target == "album":
        raise HTTPException(400, "Albums use their file tags")
    kind = "movie" if target == "item" else "show"
    query = q.strip() or (row["title"] if kind == "movie" else (row["display_name"] or row["name"]))
    results, errors = metadata.search_matches(kind, query, year)
    current = (row.get("meta_source"), row.get("meta_id"))
    for r in results:
        r["current"] = (r["source"], r["id"]) == current
        r["preview"] = _remote_preview(r.get("poster"))
    return {"query": query, "results": results, "errors": errors}


@app.post("/api/match/{target}/{tid}")
def match_choose(target: str, tid: int, body: dict = Body(...), _=Depends(admin_user)):
    row = _target_row(target, tid)
    if target == "album" or (target == "item" and row["kind"] != "movie"):
        raise HTTPException(400, "Only movies and shows can be matched")
    try:
        prov = metadata.provider(body["source"])
    except KeyError:
        raise HTTPException(400, "Unknown source")
    table = ART_TABLE[target]
    # a new match brings its own artwork, unless the user picked a poster themselves afterwards
    db.run(f"UPDATE {table} SET poster_locked=0, backdrop_locked=0, match_locked=1 WHERE id=?", (tid,))
    row = _target_row(target, tid)
    try:
        if target == "show":
            metadata.apply_show(row, prov.show(body["id"]), prov)
        else:
            metadata.apply_movie(row, prov.movie(body["id"]))
    except Exception as e:
        raise HTTPException(502, f"Could not load that match: {e}")
    return {"ok": True}


# ------------------------------------------------------------------ subtitles

def subtitle_list(item_id: int, user=None) -> list[dict]:
    rows = db.q("SELECT * FROM subtitles WHERE item_id=? ORDER BY lang, source, id", (item_id,))
    out = []
    for r in rows:
        label = subtitles.lang_name(r["lang"])
        extra = {"embedded": "in file", "local": "file", "opensubtitles": "OpenSubtitles", "podnapisi": "Podnapisi"}[r["source"]]
        if r["forced"]:
            extra += ", forced"
        if r["source"] == "embedded" and r["label"]:
            extra += f", {r['label']}"
        out.append({"id": r["id"], "lang": r["lang"], "source": r["source"], "label": f"{label} ({extra})",
                    "text_based": bool(r["text_based"]), "forced": bool(r["forced"]), "codec": r["codec"],
                    "stream_index": r["stream_index"]})
    return out


@app.get("/api/items/{item_id}/subtitles")
def item_subtitles(item_id: int, user=Depends(current_user)):
    _item(item_id)
    return subtitle_list(item_id, user)


@app.get("/api/subtitles/{sid}.vtt")
def subtitle_vtt(sid: int, offset: float = 0, _=Depends(current_user)):
    s = db.q1("SELECT * FROM subtitles WHERE id=?", (sid,))
    if not s:
        raise HTTPException(404, "No such subtitle")
    if not s["text_based"]:
        raise HTTPException(415, "Picture-based subtitles can only be shown in the desktop app")
    vtt = subtitles.subtitle_vtt(s)
    if vtt is None:
        raise HTTPException(500, "Could not convert this subtitle")
    return PlainTextResponse(subtitles.shift_vtt(vtt, offset), media_type="text/vtt; charset=utf-8")


@app.get("/api/subtitles/{sid}/raw")
def subtitle_raw(sid: int, _=Depends(current_user)):
    s = db.q1("SELECT * FROM subtitles WHERE id=?", (sid,))
    if not s:
        raise HTTPException(404, "No such subtitle")
    data, ext = subtitles.subtitle_raw(s)
    return Response(data, media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f'inline; filename="sub{sid}.{s["lang"]}{ext}"'})


@app.delete("/api/subtitles/{sid}")
def subtitle_delete(sid: int, _=Depends(admin_user)):
    s = db.q1("SELECT * FROM subtitles WHERE id=?", (sid,))
    if not s:
        raise HTTPException(404, "No such subtitle")
    if s["source"] in ("opensubtitles", "podnapisi") and s["path"]:
        try:
            os.remove(s["path"])
        except OSError:
            pass
    elif s["source"] != "local":
        raise HTTPException(400, "Subtitles inside the video file can't be deleted")
    db.run("DELETE FROM subtitles WHERE id=?", (sid,))
    # don't re-download straight away
    db.run("INSERT OR REPLACE INTO sub_attempts(item_id,lang,last_attempt,result) VALUES(?,?,?,?)",
           (s["item_id"], s["lang"], time.time() + 86400 * 30, "deleted by user"))
    return {"ok": True}


@app.post("/api/items/{item_id}/subtitles/search")
def subtitle_search(item_id: int, body: dict = Body(default={}), _=Depends(current_user)):
    it = _item(item_id)
    if it["kind"] not in ("movie", "episode"):
        raise HTTPException(400, "Only videos have subtitles")
    langs = body.get("languages") or config["subtitle_languages"]
    langs = [subtitles.norm_lang(l) for l in langs if subtitles.norm_lang(l) != "und"] or ["en"]
    results, errors = subtitles.search_online(it, langs)
    return {"results": results[:60], "errors": errors}


@app.post("/api/items/{item_id}/subtitles/download")
def subtitle_download(item_id: int, body: dict = Body(...), user=Depends(current_user)):
    it = _item(item_id)
    try:
        sid = subtitles.download_result(it, body)
    except subtitles.QuotaReached as e:
        raise HTTPException(429, f"Download limit reached: {e}")
    except Exception as e:
        raise HTTPException(502, f"Download failed: {e}")
    return {"id": sid, "subtitles": subtitle_list(item_id, user)}


@app.post("/api/items/{item_id}/subtitles/auto")
def subtitle_auto(item_id: int, user=Depends(current_user)):
    it = _item(item_id)
    subtitles.index_local(it)
    try:
        report = subtitles.auto_fetch(it, force=True)
    except subtitles.QuotaReached as e:
        raise HTTPException(429, f"Download limit reached: {e}")
    return {**report, "subtitles": subtitle_list(item_id, user)}


@app.post("/api/subtitles/run")
def subtitle_run(_=Depends(admin_user)):
    subtitles.worker.status["paused_until"] = 0
    subtitles.worker.wake()
    return {"ok": True}


# ------------------------------------------------------------------ web UI

@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


app.include_router(dlna.router)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

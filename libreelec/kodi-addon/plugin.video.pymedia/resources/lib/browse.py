"""Directory listings and playback for the PyMedia add-on."""
import json
import os
import sys
import time
import urllib.parse

import xbmc
import xbmcgui
import xbmcplugin

from . import kodi_util as ku
from .api import PyMediaError
from .kodi_util import L, plugin_url

HANDLE = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].lstrip("-").isdigit() else -1


# ------------------------------------------------------------------ small builders
def _add(label, url, folder, li=None):
    li = li or xbmcgui.ListItem(label=label)
    xbmcplugin.addDirectoryItem(HANDLE, url, li, folder)
    return li


def _done(content=None, sort=True, cache=False):
    if content:
        xbmcplugin.setContent(HANDLE, content)
    if sort:
        xbmcplugin.addSortMethod(HANDLE, xbmcplugin.SORT_METHOD_UNSORTED)
        xbmcplugin.addSortMethod(HANDLE, xbmcplugin.SORT_METHOD_LABEL_IGNORE_THE)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=cache)


def _watched_menu(it):
    watched = bool(it.get("watched"))
    return [(L(30024) if watched else L(30023),
             "RunPlugin(%s)" % plugin_url(action="watched", id=it["id"], value=0 if watched else 1)),
            (L(30025), "PlayMedia(%s)" % plugin_url(action="play", id=it["id"], start=0))]


def _playable(api, it, label=None, media_type="movie", show_name=None, art_extra=None):
    li = xbmcgui.ListItem(label=label or it.get("title") or it.get("filename") or "?")
    li.setProperty("IsPlayable", "true")
    ku.set_video_info(li, it, media_type, show_name, it.get("position") or 0, bool(it.get("watched")))
    art = {"thumb": api.poster(it["id"]), "poster": api.poster(it["id"])}
    art.update(art_extra or {})
    ku.set_art(li, **art)
    li.addContextMenuItems(_watched_menu(it))
    return li


def _ep_label(it):
    n = it.get("episode")
    return f"{n}. {it.get('title')}" if n else (it.get("title") or "?")


# ------------------------------------------------------------------ sign-in
def _connect():
    """Returns a signed-in Api, or None after telling the user what's wrong."""
    a = ku.addon()
    api = ku.make_api()
    try:
        st = api.status()
    except PyMediaError as e:
        ku.dialog().ok("PyMedia", L(30031, api.base or "?", str(e)))
        a.openSettings()
        return None
    if not api.username:
        ku.dialog().ok("PyMedia", L(30033))
        a.openSettings()
        return None
    try:
        if st.get("needs_setup"):
            if not ku.dialog().yesno("PyMedia", L(30032)):
                return None
            api.setup_admin()
        elif not api.token:
            api.login()
    except PyMediaError as e:
        ku.dialog().ok("PyMedia", L(30034, str(e)))
        a.openSettings()
        return None
    return api


# ------------------------------------------------------------------ pages
def root(api):
    for label, action in ((L(30020), "continue"), (L(30021), "search")):
        _add(label, plugin_url(action=action), True)
    libs = api.libraries()
    for lib in libs:
        li = xbmcgui.ListItem(label=lib["name"])
        li.setLabel2(str(lib.get("count", "")))
        ku.set_art(li, icon="DefaultFolder.png")
        _add(lib["name"], plugin_url(action="library", id=lib["id"]), True, li)
    if not libs:
        ku.dialog().notification("PyMedia", L(30037), xbmcgui.NOTIFICATION_INFO, 6000)
    _add(L(30022), plugin_url(action="settings"), False)
    _done(sort=False)


def continue_watching(api):
    for it in api.home().get("continue", []):
        if it["kind"] == "episode":
            label = f"{it.get('show_name') or ''} - S{(it.get('season') or 0):02d}E{(it.get('episode') or 0):02d} - {it['title']}"
            li = _playable(api, it, label, "episode", it.get("show_name"))
        else:
            li = _playable(api, it)
        _add(li.getLabel(), plugin_url(action="play", id=it["id"]), False, li)
    _done("videos", sort=False)


def library(api, lid):
    data = api.library_items(lid)
    kind = data["type"]
    items = data["items"]
    if kind == "movies":
        for it in items:
            li = _playable(api, it)
            _add(li.getLabel(), plugin_url(action="play", id=it["id"]), False, li)
        _done("movies")
    elif kind == "shows":
        for s in items:
            li = xbmcgui.ListItem(label=s["title"])
            ku.set_show_info(li, s)
            ku.set_art(li, poster=api.show_poster(s["id"]), thumb=api.show_poster(s["id"]),
                       fanart=api.show_backdrop(s["id"]))
            _add(s["title"], plugin_url(action="show", id=s["id"]), True, li)
        _done("tvshows")
    elif kind == "albums":
        for a in items:
            label = f"{a['artist']} - {a['title']}" if a.get("artist") else a["title"]
            li = xbmcgui.ListItem(label=label)
            ku.set_art(li, thumb=api.album_cover(a["id"]), poster=api.album_cover(a["id"]))
            li.setInfo("music", {"title": a["title"], "artist": a.get("artist") or "", "album": a["title"],
                                 "year": a.get("year") or 0, "mediatype": "album"})
            _add(label, plugin_url(action="album", id=a["id"]), True, li)
        _done("albums")
    else:  # photos
        size = ku.addon().getSettingInt("photo_size") or 2560
        _photos(api, items, size)


def _photos(api, items, size):
    for p in items:
        label = p.get("title") or p.get("filename") or "Photo"
        li = xbmcgui.ListItem(label=label)
        ku.set_art(li, thumb=api.poster(p["id"]), icon=api.poster(p["id"]))
        try:
            li.setInfo("pictures", {"title": label, "picturepath": api.photo_url(p["id"], size)})
        except Exception:
            pass
        _add(label, api.photo_url(p["id"], size), False, li)
    _done("images", sort=False)


def show(api, sid, season=None):
    data = api.show(sid)
    info, seasons = data["show"], data["seasons"]
    if season is None and len(seasons) > 1:
        for s in seasons:
            name = s["name"] or (L(30028, s["season"]) if s["season"] else L(30027))
            li = xbmcgui.ListItem(label=name)
            ku.set_season_info(li, info["name"], s)
            ku.set_art(li, poster=api.season_poster(sid, s["season"]), thumb=api.season_poster(sid, s["season"]),
                       fanart=api.show_backdrop(sid), tvshow_poster=api.show_poster(sid))
            _add(name, plugin_url(action="show", id=sid, season=s["season"]), True, li)
        _done("seasons", sort=False)
        return
    for s in seasons:
        if season is not None and int(season) != s["season"]:
            continue
        for ep in s["episodes"]:
            li = _playable(api, ep, _ep_label(ep), "episode", info["name"], {"fanart": api.show_backdrop(sid)})
            _add(li.getLabel(), plugin_url(action="play", id=ep["id"]), False, li)
    _done("episodes", sort=False)


def album(api, aid):
    data = api.album(aid)
    tracks = data["tracks"]
    li = xbmcgui.ListItem(label="[B]%s[/B]" % L(30026))
    ku.set_art(li, thumb=api.album_cover(aid), icon="DefaultMusicPlaylists.png")
    _add(L(30026), plugin_url(action="play_album", id=aid), False, li)
    for t in tracks:
        label = f"{t.get('track_no') or ''}. {t['title']}".lstrip(". ")
        li = xbmcgui.ListItem(label=label)
        li.setProperty("IsPlayable", "true")
        ku.set_music_info(li, t, data["album"]["title"])
        ku.set_art(li, thumb=api.album_cover(aid), poster=api.album_cover(aid))
        _add(label, plugin_url(action="play", id=t["id"]), False, li)
    _done("songs", sort=False)


def play_album(api, aid):
    data = api.album(aid)
    pl = xbmc.PlayList(xbmc.PLAYLIST_MUSIC)
    pl.clear()
    for t in data["tracks"]:
        li = xbmcgui.ListItem(label=t["title"], path=plugin_url(action="play", id=t["id"]))
        li.setProperty("IsPlayable", "true")
        ku.set_music_info(li, t, data["album"]["title"])
        ku.set_art(li, thumb=api.album_cover(aid))
        pl.add(plugin_url(action="play", id=t["id"]), li)
    xbmc.Player().play(pl)


def search(api, q=None):
    if not q:
        kb = xbmc.Keyboard("", L(30021))
        kb.doModal()
        if not kb.isConfirmed() or not kb.getText().strip():
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
            return
        q = kb.getText().strip()
    r = api.search(q)
    n = 0
    for it in r.get("movies", []):
        li = _playable(api, it, "[Movie] " + it["title"])
        _add(li.getLabel(), plugin_url(action="play", id=it["id"]), False, li)
        n += 1
    for s in r.get("shows", []):
        li = xbmcgui.ListItem(label="[Show] " + s["title"])
        ku.set_art(li, poster=api.show_poster(s["id"]), thumb=api.show_poster(s["id"]))
        _add(li.getLabel(), plugin_url(action="show", id=s["id"]), True, li)
        n += 1
    for it in r.get("episodes", []):
        li = _playable(api, it, "[Episode] " + it["title"], "episode")
        _add(li.getLabel(), plugin_url(action="play", id=it["id"]), False, li)
        n += 1
    for a in r.get("albums", []):
        li = xbmcgui.ListItem(label="[Album] %s - %s" % (a.get("artist") or "", a["title"]))
        ku.set_art(li, thumb=api.album_cover(a["id"]))
        _add(li.getLabel(), plugin_url(action="album", id=a["id"]), True, li)
        n += 1
    for t in r.get("tracks", []):
        li = xbmcgui.ListItem(label="[Song] %s - %s" % (t.get("artist") or "", t["title"]))
        li.setProperty("IsPlayable", "true")
        ku.set_music_info(li, t)
        ku.set_art(li, thumb=api.album_cover(t["album_id"]) if t.get("album_id") else None)
        _add(li.getLabel(), plugin_url(action="play", id=t["id"]), False, li)
        n += 1
    if not n:
        ku.dialog().notification("PyMedia", L(30036), xbmcgui.NOTIFICATION_INFO, 3000)
    _done("videos", sort=False)


# ------------------------------------------------------------------ playback
def _external_subtitles(api, it):
    """Download text subtitles PyMedia knows about (not the ones inside the file: Kodi sees those itself)."""
    if not ku.addon().getSettingBool("external_subs"):
        return []
    folder = os.path.join(ku.profile_dir(), "subs")
    os.makedirs(folder, exist_ok=True)
    paths = []
    for s in it.get("subtitles", []):
        if s.get("source") == "embedded" or not s.get("text_based", True):
            continue
        try:
            data, name = api.download_subtitle(s["id"])
        except PyMediaError as e:
            ku.log(f"subtitle {s['id']} skipped: {e}", xbmc.LOGWARNING)
            continue
        ext = os.path.splitext(name)[1] or ".srt"
        lang = (s.get("lang") or "").strip().lower()
        parts = [f"pymedia{s['id']}"] + ([lang] if lang else []) + (["forced"] if s.get("forced") else [])
        path = os.path.join(folder, ".".join(parts) + ext)
        with open(path, "wb") as f:
            f.write(data)
        paths.append(path)
    return paths


def play(api, item_id, start=None):
    it = api.item(item_id)
    kind = it["kind"]
    li = xbmcgui.ListItem(label=it.get("title") or "", path=api.file_url(item_id))
    li.setContentLookup(False)
    if kind in ("movie", "episode"):
        ku.set_video_info(li, it, kind, it.get("show_name"), 0, False)
        ku.set_art(li, thumb=api.poster(item_id), poster=api.poster(item_id),
                   fanart=api.backdrop(item_id) if it.get("has_backdrop") else None)
        subs = _external_subtitles(api, it)
        if subs:
            li.setSubtitles(subs)
    elif kind == "track":
        ku.set_music_info(li, it)
        if it.get("album_id"):
            ku.set_art(li, thumb=api.album_cover(it["album_id"]))
    pos = float(it.get("position") or 0)
    offset = 0.0
    if start is not None:
        offset = float(start)
    elif kind in ("movie", "episode") and pos >= 10 and not it.get("watched"):
        offset = pos
        if ku.addon().getSettingBool("resume_ask"):
            choice = ku.dialog().contextmenu([L(30038) + " " + ku.fmt_time(pos), L(30039)])
            if choice < 0:
                xbmcplugin.setResolvedUrl(HANDLE, False, li)
                return
            if choice == 1:
                offset = 0.0
    if offset > 0:
        li.setProperty("StartOffset", str(offset))
    if kind in ("movie", "episode", "track"):
        xbmcgui.Window(10000).setProperty(ku.PLAY_PROP, json.dumps({"id": item_id, "t": time.time()}))
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def mark_watched(api, item_id, value):
    api.set_watched(item_id, int(value) == 1)
    xbmc.executebuiltin("Container.Refresh")


def test(api_unused=None):
    api = ku.make_api()
    try:
        st = api.status()
        if st.get("needs_setup"):
            if not api.username:
                ku.dialog().ok("PyMedia", L(30033))
                return
            if not ku.dialog().yesno("PyMedia", L(30032)):
                return
            user = api.setup_admin()
        else:
            user = api.login()
        ku.dialog().ok("PyMedia", L(30030, api.base, user["username"]))
    except PyMediaError as e:
        ku.dialog().ok("PyMedia", L(30031, api.base or "?", str(e)) if e.status == 0 else L(30034, str(e)))


# ------------------------------------------------------------------ router
def run(argv):
    params = dict(urllib.parse.parse_qsl(argv[2][1:])) if len(argv) > 2 else {}
    action = params.get("action", "root")
    if action == "test":
        test()
        return
    if action == "settings":
        ku.addon().openSettings()
        return
    api = _connect()
    if api is None:
        if HANDLE >= 0:
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
        return
    try:
        if action == "root":
            root(api)
        elif action == "continue":
            continue_watching(api)
        elif action == "library":
            library(api, params["id"])
        elif action == "show":
            show(api, params["id"], params.get("season"))
        elif action == "album":
            album(api, params["id"])
        elif action == "play_album":
            play_album(api, params["id"])
        elif action == "search":
            search(api, params.get("q"))
        elif action == "play":
            play(api, params["id"], params.get("start"))
        elif action == "watched":
            mark_watched(api, params["id"], params.get("value", 1))
        else:
            ku.log(f"unknown action {action}", xbmc.LOGWARNING)
    except PyMediaError as e:
        ku.dialog().ok("PyMedia", L(30031, api.base, str(e)))
        if HANDLE >= 0 and action not in ("play", "watched", "play_album"):
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
        elif HANDLE >= 0 and action == "play":
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())

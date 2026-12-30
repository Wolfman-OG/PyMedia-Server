"""Runs the Kodi add-on against a live PyMedia server using stand-ins for Kodi's Python modules.

    python libreelec/tests/test_addon.py http://127.0.0.1:8466 admin secret123

The server needs at least a movies, a TV (shows), a music and a photos library with a few items each."""
import os
import shutil
import sys
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.join(HERE, "..", "kodi-addon", "plugin.video.pymedia")
sys.path.insert(0, os.path.join(HERE, "kodi_stubs"))
sys.path.insert(0, ADDON)

import importlib

import xbmc, xbmcaddon, xbmcgui, xbmcplugin, xbmcvfs  # noqa: E402 (stubs)

if len(sys.argv) > 1:
    xbmcaddon.SETTINGS.update(server_url=sys.argv[1], username=sys.argv[2], password=sys.argv[3])
shutil.rmtree(xbmcvfs.ROOT, ignore_errors=True)


def run(url_query="", handle=1, modern=True):
    """Load the plugin like Kodi does: argv = [url, handle, ?query]."""
    xbmcgui.ListItem.MODERN = modern
    xbmcplugin.reset()
    xbmcgui.DIALOGS.clear()
    sys.argv = ["plugin://plugin.video.pymedia/", str(handle), "?" + url_query]
    for m in [m for m in sys.modules if m.startswith("resources")]:
        del sys.modules[m]
    from resources.lib import browse
    browse.run(sys.argv)
    return xbmcplugin.STATE


def q(url):
    return dict(urllib.parse.parse_qsl(url.split("?", 1)[1]))


fails = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


for modern in (True, False):
    print(f"\n=== Kodi {'20+' if modern else '19'} metadata API ===")
    st = run("", modern=modern)
    labels = [li.getLabel() for _, li, _ in st["items"]]
    check(st["ended"] is True and labels[:2] == ["Continue watching", "Search"], f"root lists menu + libraries: {labels}")
    libs = {li.getLabel(): q(u)["id"] for u, li, f in st["items"] if q(u).get("action") == "library"}
    check(set(libs) >= {"Movies", "TV", "Music", "Photos"}, "all four libraries shown")

    st = run(f"action=library&id={libs['Movies']}", modern=modern)
    movies = [(u, li) for u, li, f in st["items"]]
    check(len(movies) == 2 and st["content"] == "movies", f"movies library: {[li.getLabel() for _, li in movies]}")
    check(all(li.props.get("IsPlayable") == "true" for _, li in movies), "movies are playable")
    check(all("/api/items/" in li.art["poster"] and "token=" in li.art["poster"] for _, li in movies), "poster URLs carry the token")
    movie_id = q(movies[0][0])["id"]
    if modern:
        check(movies[0][1].vtag.data.get("MediaType") == "movie" and "Title" in movies[0][1].vtag.data, "video info tag filled")
    else:
        check(movies[0][1].info["video"].get("mediatype") == "movie", "setInfo() used on old Kodi")

    st = run(f"action=library&id={libs['TV']}", modern=modern)
    shows = [(u, li, f) for u, li, f in st["items"]]
    check(len(shows) == 1 and shows[0][2] and st["content"] == "tvshows", f"shows: {[li.getLabel() for _, li, _ in shows]}")
    sid = q(shows[0][0])["id"]
    st = run(f"action=show&id={sid}", modern=modern)
    eps = [(u, li) for u, li, f in st["items"]]
    check(len(eps) == 2 and st["content"] == "episodes", f"episodes (single season skips the season list): {[li.getLabel() for _, li in eps]}")
    ep_id = q(eps[0][0])["id"]

    st = run(f"action=library&id={libs['Music']}", modern=modern)
    albums = [(u, li, f) for u, li, f in st["items"]]
    check(len(albums) >= 1 and albums[0][2], f"albums: {[li.getLabel() for _, li, _ in albums]}")
    aid = q(albums[0][0])["id"]
    st = run(f"action=album&id={aid}", modern=modern)
    check(st["items"][0][1].getLabel() == "[B]Play album[/B]" and len(st["items"]) == 5, f"album page: play-all + {len(st['items']) - 1} tracks")
    track_id = q(st["items"][1][0])["id"]
    run(f"action=play_album&id={aid}", modern=modern)
    pl = xbmc.PlayList(xbmc.PLAYLIST_MUSIC).items
    check(len(pl) == 4 and "action=play" in pl[0][0], f"play album queued {len(pl)} tracks")

    st = run(f"action=library&id={libs['Photos']}", modern=modern)
    check(len(st["items"]) == 3 and st["content"] == "images" and "size=2560" in st["items"][0][0], "photos listed with size parameter")

# ---- playback + resume + subtitles (embedded sub only in sample, so also add a fake external one on the server side if present)
print("\n=== playback ===")
st = run(f"action=play&id={movie_id}")
ok, li = st["resolved"]
check(ok and "/api/items/%s/file?token=" % movie_id in li.getPath() if hasattr(li, "getPath") else ok and "/file?token=" in li.path, "movie resolves to the original file URL")
check(li.content_lookup is False, "content lookup disabled")
check("StartOffset" not in li.props, "no resume offset for an unwatched movie")
check(xbmcgui.Window.PROPS.get("pymedia.play") is not None, "service hand-off property set")

from resources.lib import kodi_util as ku  # noqa: E402
api = ku.make_api()
api.progress(movie_id, 600, 3600)
st = run(f"action=play&id={movie_id}")
check(st["resolved"][1].props.get("StartOffset") == "600.0", "resumes at saved 600 s")
st = run(f"action=play&id={movie_id}&start=0")
check("StartOffset" not in st["resolved"][1].props, "play from beginning ignores resume")
xbmcaddon.SETTINGS["resume_ask"] = True
xbmcgui.Dialog.ANSWERS["contextmenu"] = 1
st = run(f"action=play&id={movie_id}")
check("StartOffset" not in st["resolved"][1].props, "resume dialog -> 'From beginning'")
xbmcgui.Dialog.ANSWERS["contextmenu"] = -1
st = run(f"action=play&id={movie_id}")
check(st["resolved"][0] is False, "cancelling the resume dialog aborts playback")
xbmcaddon.SETTINGS["resume_ask"] = False

st = run("action=continue")
cw = st["items"][0][1] if st["items"] else None
check(cw is not None and len(st["items"]) == 1 and cw.vtag.data.get("ResumePoint", (0,))[0] == 600.0,
      "continue watching lists the half-watched movie with its resume point")
run(f"action=watched&id={movie_id}&value=1", handle=-1)
check("Container.Refresh" in xbmc.BUILTINS, "mark watched refreshes the list")
check(run(f"action=play&id={movie_id}")["resolved"][1].props.get("StartOffset") is None, "watched movie plays from the start")
st = run("action=continue")
check(len(st["items"]) == 0, "watched movie left 'continue watching'")

st = run(f"action=play&id={track_id}")
check(st["resolved"][0] and "/file?token=" in st["resolved"][1].path, "track resolves")

# ---- subtitles: put an external subtitle on the server and make sure the add-on fetches + names it correctly
print("\n=== subtitles ===")
import sqlite3
dbp = os.environ.get("PYMEDIA_DATA", "")
subs_checked = False
if dbp and os.path.exists(os.path.join(dbp, "pymedia.db")):
    con = sqlite3.connect(os.path.join(dbp, "pymedia.db"))
    srt = os.path.join(dbp, "fake.es.srt")
    open(srt, "w", encoding="utf-8").write("1\n00:00:01,000 --> 00:00:02,000\nHola\n")
    con.execute("INSERT INTO subtitles(item_id,source,lang,label,path,codec,forced,text_based,created) VALUES(?,?,?,?,?,?,0,1,0)",
                (int(ep_id), "local", "es", "x", srt, "subrip"))
    con.commit()
    con.close()
    st = run(f"action=play&id={ep_id}")
    li = st["resolved"][1]
    check(len(li.subs) == 1 and li.subs[0].endswith(".es.srt") and os.path.exists(li.subs[0]), f"external subtitle downloaded as {os.path.basename(li.subs[0]) if li.subs else None}")
    check("Hola" in open(li.subs[0], encoding="utf-8").read(), "subtitle content intact")
    xbmcaddon.SETTINGS["external_subs"] = False
    check(run(f"action=play&id={ep_id}")["resolved"][1].subs == [], "setting turns external subtitles off")
    xbmcaddon.SETTINGS["external_subs"] = True

# ---- search
print("\n=== search ===")
xbmc.Keyboard.TEXT = "Demo"
st = run("action=search")
check(any("[Show]" in li.getLabel() for _, li, _ in st["items"]), "search finds the show")
xbmc.Keyboard.TEXT = "zzzzzz"
st = run("action=search")
check(len(st["items"]) == 0 and ("notify", "Nothing found.") in xbmcgui.DIALOGS, "empty search notifies")

# ---- background service
print("\n=== service ===")
import service  # noqa: E402
xbmcgui.Window.PROPS.clear()
import json, time
xbmcgui.Window.PROPS["pymedia.play"] = json.dumps({"id": int(movie_id), "t": time.time()})
xbmc.Player.TOTAL, xbmc.Player.POS, xbmc.Player.PLAYING = 3000.0, 100.0, True
t = service.Tracker()
t.onAVStarted()
check(t.current == {"id": int(movie_id), "total": 3000.0}, "service picks up the item that started")
xbmc.Player.POS = 1200.0
t.tick()
check(round(api.item(movie_id)["position"]) == 1200, "periodic tick saved 1200 s on the server")
xbmc.Player.POS = 1500.0
t.tick()
t.onPlayBackStopped()
check(round(api.item(movie_id)["position"]) == 1500 and t.current is None, "stop saved the last position")
xbmcgui.Window.PROPS["pymedia.play"] = json.dumps({"id": int(movie_id), "t": time.time()})
t.onAVStarted()
t.onPlayBackEnded()
check(api.item(movie_id)["watched"] is True, "finishing marks it watched")
xbmcgui.Window.PROPS["pymedia.play"] = json.dumps({"id": int(movie_id), "t": time.time() - 999})
t.onAVStarted()
check(t.current is None, "stale hand-off is ignored")
xbmcaddon.SETTINGS["sync_progress"] = False
xbmcgui.Window.PROPS["pymedia.play"] = json.dumps({"id": int(movie_id), "t": time.time()})
t.onAVStarted()
api.set_watched(movie_id, False)
t.onPlayBackStopped()
check(api.item(movie_id)["position"] == 0, "sync setting off -> nothing sent")
xbmcaddon.SETTINGS["sync_progress"] = True

# ---- connection problems
print("\n=== error handling ===")
good = xbmcaddon.SETTINGS["server_url"]
xbmcaddon.SETTINGS["server_url"] = "http://127.0.0.1:1"
st = run("")
check(st["ended"] is False and any(k == "ok" and "Could not reach" in m for k, m in xbmcgui.DIALOGS), "server down -> friendly dialog + settings")
xbmcaddon.SETTINGS["server_url"] = good
xbmcaddon.SETTINGS["password"] = "wrong"
os.remove(os.path.join(xbmcvfs.ROOT, "token.json"))
st = run("")
check(st["ended"] is False and any("Sign-in failed" in m for k, m in xbmcgui.DIALOGS), "wrong password -> sign-in failed dialog")
xbmcaddon.SETTINGS["password"] = "secret123"

print("\nRESULT:", "ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)

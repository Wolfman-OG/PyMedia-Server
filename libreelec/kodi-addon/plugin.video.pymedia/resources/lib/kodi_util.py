"""Kodi helpers: settings, API construction, ListItem building (works on Kodi 19, 20 and 21)."""
import json
import os
import urllib.parse

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from .api import Api

ADDON_ID = "plugin.video.pymedia"
PLAY_PROP = "pymedia.play"      # Home-window property used to tell the background service what is starting


def addon():
    return xbmcaddon.Addon(ADDON_ID)


def L(string_id, *fmt):
    text = addon().getLocalizedString(string_id)
    return text.format(*fmt) if fmt else text


def profile_dir():
    path = xbmcvfs.translatePath(addon().getAddonInfo("profile"))
    os.makedirs(path, exist_ok=True)
    return path


def make_api():
    a = addon()
    return Api(a.getSetting("server_url"), a.getSetting("username"), a.getSetting("password"),
               token_file=os.path.join(profile_dir(), "token.json"))


def log(msg, level=xbmc.LOGINFO):
    xbmc.log(f"[PyMedia] {msg}", level)


def plugin_url(**params):
    return f"plugin://{ADDON_ID}/?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})


def fmt_time(seconds):
    s = int(seconds or 0)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


# ---------------------------------------------------------------- ListItem metadata
def _video_tag(li):
    try:
        return li.getVideoInfoTag()          # Kodi 20+
    except AttributeError:
        return None


def set_video_info(li, it, media_type, show_name=None, position=0, watched=False):
    """`it` is an item (movie / episode) as returned by the PyMedia API."""
    title = it.get("title") or ""
    duration = int(it.get("duration") or 0)
    year = it.get("year") or None
    rating = float(it["rating"]) if it.get("rating") else None
    genres = it.get("genres") or []
    directors = [d.strip() for d in (it.get("director") or "").split(",") if d.strip()]
    cast = [(c.get("name"), c.get("character") or "") for c in (it.get("cast") or []) if c.get("name")]
    tag = _video_tag(li)
    if tag is not None:
        tag.setMediaType(media_type)
        tag.setTitle(title)
        if it.get("overview"):
            tag.setPlot(it["overview"])
        if year:
            tag.setYear(int(year))
        if rating:
            tag.setRating(rating)
        if genres:
            tag.setGenres(genres)
        if directors:
            tag.setDirectors(directors)
        if it.get("content_rating"):
            tag.setMpaa(it["content_rating"])
        if it.get("tagline"):
            tag.setTagLine(it["tagline"])
        if duration:
            tag.setDuration(duration)
        tag.setPlaycount(1 if watched else 0)
        if media_type == "episode":
            if show_name:
                tag.setTvShowTitle(show_name)
            if it.get("season") is not None:
                tag.setSeason(int(it["season"]))
            if it.get("episode") is not None:
                tag.setEpisode(int(it["episode"]))
            if it.get("airdate"):
                tag.setFirstAired(it["airdate"])
        if cast:
            tag.setCast([xbmc.Actor(n, r, i) for i, (n, r) in enumerate(cast)])
        if position and duration and not watched:
            tag.setResumePoint(float(position), float(duration))
        return
    info = {"mediatype": media_type, "title": title, "plot": it.get("overview") or "", "duration": duration,
            "playcount": 1 if watched else 0}
    if year:
        info["year"] = int(year)
    if rating:
        info["rating"] = rating
    if genres:
        info["genre"] = genres
    if directors:
        info["director"] = directors
    if it.get("content_rating"):
        info["mpaa"] = it["content_rating"]
    if it.get("tagline"):
        info["tagline"] = it["tagline"]
    if media_type == "episode":
        info.update(tvshowtitle=show_name or "", season=it.get("season") or 0, episode=it.get("episode") or 0,
                    aired=it.get("airdate") or "")
    li.setInfo("video", info)
    if cast:
        li.setCast([{"name": n, "role": r} for n, r in cast])
    if position and duration and not watched:
        li.setProperty("ResumeTime", str(position))
        li.setProperty("TotalTime", str(duration))


def set_music_info(li, it, album=None):
    info = {"mediatype": "song", "title": it.get("title") or "", "artist": it.get("artist") or "",
            "album": album or "", "duration": int(it.get("duration") or 0)}
    if it.get("track_no"):
        info["tracknumber"] = int(it["track_no"])
    if it.get("disc_no"):
        info["discnumber"] = int(it["disc_no"])
    if it.get("year"):
        info["year"] = int(it["year"])
    tag = None
    try:
        tag = li.getMusicInfoTag()           # Kodi 20+
    except AttributeError:
        pass
    if tag is not None:
        tag.setMediaType("song")
        tag.setTitle(info["title"])
        tag.setArtist(info["artist"])
        tag.setAlbum(info["album"])
        tag.setDuration(info["duration"])
        if "tracknumber" in info:
            tag.setTrack(info["tracknumber"])
        if "discnumber" in info:
            tag.setDisc(info["discnumber"])
        if "year" in info:
            tag.setYear(info["year"])
    else:
        li.setInfo("music", info)


def set_art(li, **art):
    li.setArt({k: v for k, v in art.items() if v})


def dialog():
    return xbmcgui.Dialog()


def set_show_info(li, s):
    """TV show tile (from the library listing)."""
    eps, watched = int(s.get("episodes") or 0), int(s.get("watched_count") or 0)
    li.setProperty("TotalEpisodes", str(eps))
    li.setProperty("WatchedEpisodes", str(watched))
    li.setProperty("UnWatchedEpisodes", str(max(eps - watched, 0)))
    tag = _video_tag(li)
    if tag is not None:
        tag.setMediaType("tvshow")
        tag.setTitle(s["title"])
        if s.get("overview"):
            tag.setPlot(s["overview"])
        if s.get("year"):
            tag.setYear(int(s["year"]))
        if s.get("rating"):
            tag.setRating(float(s["rating"]))
        tag.setPlaycount(1 if eps and watched >= eps else 0)
    else:
        info = {"mediatype": "tvshow", "title": s["title"], "plot": s.get("overview") or "",
                "playcount": 1 if eps and watched >= eps else 0}
        if s.get("year"):
            info["year"] = int(s["year"])
        if s.get("rating"):
            info["rating"] = float(s["rating"])
        li.setInfo("video", info)


def set_season_info(li, show_name, s):
    tag = _video_tag(li)
    eps = s.get("episodes") or []
    if tag is not None:
        tag.setMediaType("season")
        tag.setTitle(s.get("name") or "")
        tag.setTvShowTitle(show_name)
        tag.setSeason(int(s["season"]))
        if s.get("overview"):
            tag.setPlot(s["overview"])
    else:
        li.setInfo("video", {"mediatype": "season", "title": s.get("name") or "", "tvshowtitle": show_name,
                             "season": int(s["season"]), "plot": s.get("overview") or ""})
    li.setProperty("TotalEpisodes", str(len(eps)))
    li.setProperty("WatchedEpisodes", str(s.get("watched") or 0))

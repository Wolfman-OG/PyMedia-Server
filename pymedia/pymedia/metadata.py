"""Posters, backgrounds, summaries, genres and cast for movies, TV shows and albums.

Sources, in order of preference:
  * artwork files in your folders (poster.jpg, fanart.jpg, folder.jpg …)
  * TMDB (themoviedb.org) when an API key is set in Settings: movies and TV
  * TVmaze (tvmaze.com, no key): TV shows and episodes
  * iTunes Search (Apple, no key): movies and album covers
  * Wikipedia (no key): movies the others don't have

Every function that talks to a website takes the provider's own id, so a
"Fix match" choice made by the user can be re-applied later without searching.
"""
from __future__ import annotations

import difflib
import json
import logging
import re
import shutil
import threading
import time
from pathlib import Path
from urllib.parse import quote

import httpx

from . import __version__, db
from .config import config, data_dir
from .media import VIDEO_EXT, cache_file

log = logging.getLogger("pymedia.metadata")
USER_AGENT = f"PyMedia/{__version__} (self-hosted media server)"
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp")


# --------------------------------------------------------------------------- helpers

def _norm(s: str | None) -> str:
    s = (s or "").lower().replace("'", "").replace("\u2019", "")
    s = re.sub(r"&", " and ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"^(the|a|an) ", "", s).strip()


def similarity(a: str | None, b: str | None) -> float:
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def strip_html(s: str | None) -> str | None:
    if not s:
        return None
    s = re.sub(r"<br\s*/?>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"[ \t]+", " ", s).replace("&amp;", "&").replace("&quot;", '"').replace("&#39;", "'").strip() or None


def _year(s: str | None) -> int | None:
    m = re.match(r"(\d{4})", s or "")
    return int(m.group(1)) if m else None


_client_lock = threading.Lock()
_client: httpx.Client | None = None


def client() -> httpx.Client:
    global _client
    with _client_lock:
        if _client is None:
            _client = httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": USER_AGENT})
        return _client


def get_json(url: str, **kw):
    for attempt in range(3):
        r = client().get(url, **kw)
        if r.status_code == 429 and attempt < 2:  # rate limited: TVmaze/iTunes ask clients to back off
            time.sleep(2 + attempt * 3)
            continue
        r.raise_for_status()
        return r.json()


def download_image(url: str | None) -> str | None:
    """Fetch an image into the cache; returns its path (or None)."""
    if not url:
        return None
    if not url.startswith(("http://", "https://")):
        return url if Path(url).exists() else None
    out = cache_file("art:" + url, ".jpg")
    if out.exists() and out.stat().st_size > 0:
        return str(out)
    try:
        r = client().get(url)
        r.raise_for_status()
        if not r.headers.get("content-type", "image/").startswith("image/") or len(r.content) < 200:
            return None
        out.write_bytes(r.content)
        return str(out)
    except httpx.HTTPError as e:
        log.warning("image download failed %s: %s", url, e)
        return None


def save_uploaded_image(data: bytes) -> str:
    """Store an image the user uploaded; returns its path."""
    from PIL import Image
    import io
    with Image.open(io.BytesIO(data)) as im:
        im.verify()
    d = data_dir() / "artwork"
    d.mkdir(exist_ok=True)
    out = d / f"upload-{int(time.time() * 1000)}.jpg"
    with Image.open(io.BytesIO(data)) as im:
        im.convert("RGB").save(out, "JPEG", quality=90)
    return str(out)


# --------------------------------------------------------------------------- local artwork

def _first(folder: Path, names: list[str]) -> str | None:
    try:
        files = {p.name.lower(): p for p in folder.iterdir() if p.is_file()}
    except OSError:
        return None
    for n in names:
        for ext in IMG_EXT:
            p = files.get((n + ext).lower())
            if p:
                return str(p)
    return None


def _videos_in(folder: Path) -> int:
    try:
        return sum(1 for p in folder.iterdir() if p.suffix.lower() in VIDEO_EXT)
    except OSError:
        return 0


def local_movie_art(path: str) -> tuple[str | None, str | None]:
    """poster/backdrop images saved next to a movie (Kodi/Plex naming)."""
    p = Path(path)
    own_folder = _videos_in(p.parent) == 1
    poster_names = [f"{p.stem}-poster", f"{p.stem}.poster", f"{p.stem}"]
    fan_names = [f"{p.stem}-fanart", f"{p.stem}-backdrop", f"{p.stem}.fanart"]
    if own_folder:  # generic names only count when the movie has its own folder
        poster_names += ["poster", "folder", "cover", "movie"]
        fan_names += ["fanart", "backdrop", "background", "art"]
    return _first(p.parent, poster_names), _first(p.parent, fan_names)


def show_folder(show_id: int) -> Path | None:
    """The show's own folder (the one above 'Season N'), if the files are organised that way."""
    ep = db.q1("SELECT i.path, l.paths FROM items i JOIN libraries l ON l.id=i.library_id WHERE i.show_id=? LIMIT 1", (show_id,))
    if not ep:
        return None
    roots = [Path(r) for r in json.loads(ep["paths"])]
    p = Path(ep["path"]).parent
    while p.parent != p:
        if p in roots:
            return None
        if p.parent in roots:
            return p
        p = p.parent
    return None


def local_show_art(show_id: int) -> tuple[str | None, str | None]:
    d = show_folder(show_id)
    if not d:
        return None, None
    return _first(d, ["poster", "folder", "show", "cover"]), _first(d, ["fanart", "backdrop", "background"])


def local_episode_thumb(path: str) -> str | None:
    p = Path(path)
    return _first(p.parent, [f"{p.stem}-thumb", f"{p.stem}"])


# --------------------------------------------------------------------------- providers
#
# Every provider returns the same shapes:
#   search_*  -> [{source, id, title, year, overview, poster}]
#   movie/show -> {source, id, title, year, overview, rating, genres, cast, poster, backdrop, imdb_id, tmdb_id,
#                  web_url, ... movie: director, tagline, runtime, content_rating
#                           show: network, status, premiered, ended, runtime, creators, seasons}
#   cast       -> [{name, character, photo}]   (photo = image URL)
#   seasons    -> {number: {name, overview, year, poster}}
#   episodes() -> {(season, episode): {title, overview, rating, thumb, airdate, runtime}}

class TMDB:
    name = "tmdb"
    label = "TMDB"
    api = "https://api.themoviedb.org/3"
    img = "https://image.tmdb.org/t/p/"

    def __init__(self) -> None:
        self.key = (config["tmdb_api_key"] or "").strip()

    @property
    def enabled(self) -> bool:
        return bool(self.key)

    def get(self, path: str, **params):
        if len(self.key) > 40:  # v4 read-access token
            return get_json(self.api + path, params=params, headers={"Authorization": f"Bearer {self.key}"})
        return get_json(self.api + path, params={"api_key": self.key, **params})

    def url(self, path, size="w780"):
        return self.img + size + path if path else None

    def _cast(self, credits: dict | None) -> list[dict]:
        return [{"name": c.get("name"), "character": c.get("character") or ((c.get("roles") or [{}])[0].get("character")),
                 "photo": self.url(c.get("profile_path"), "w185")} for c in ((credits or {}).get("cast") or [])[:15]]

    def search_movie(self, title, year=None) -> list[dict]:
        params = {"query": title}
        if year:
            params["year"] = year
        res = self.get("/search/movie", **params).get("results") or []
        if not res and year:
            res = self.get("/search/movie", query=title).get("results") or []
        return [{"source": self.name, "id": str(m["id"]), "title": m.get("title"), "year": _year(m.get("release_date")),
                 "overview": m.get("overview"), "poster": self.url(m.get("poster_path"), "w342")} for m in res[:15]]

    def movie(self, mid) -> dict:
        m = self.get(f"/movie/{mid}", append_to_response="credits,release_dates")
        crew = (m.get("credits") or {}).get("crew") or []
        cert = None
        for r in (m.get("release_dates") or {}).get("results", []):
            if r.get("iso_3166_1") == "US":
                cert = next((d.get("certification") for d in r.get("release_dates", []) if d.get("certification")), None)
        return {"source": self.name, "id": str(m["id"]), "title": m.get("title"), "year": _year(m.get("release_date")),
                "overview": m.get("overview"), "rating": m.get("vote_average"),
                "genres": [g["name"] for g in m.get("genres") or []], "cast": self._cast(m.get("credits")),
                "director": ", ".join(c["name"] for c in crew if c.get("job") == "Director") or None,
                "tagline": m.get("tagline"), "runtime": m.get("runtime"), "content_rating": cert,
                "poster": self.url(m.get("poster_path")), "backdrop": self.url(m.get("backdrop_path"), "w1280"),
                "imdb_id": m.get("imdb_id"), "tmdb_id": m["id"], "web_url": f"https://www.themoviedb.org/movie/{m['id']}"}

    def movie_images(self, mid) -> dict:
        d = self.get(f"/movie/{mid}/images", include_image_language="en,null")
        return {"poster": [self.url(x["file_path"]) for x in d.get("posters", [])[:30]],
                "backdrop": [self.url(x["file_path"], "w1280") for x in d.get("backdrops", [])[:30]]}

    def search_show(self, title, year=None) -> list[dict]:
        params = {"query": title}
        if year:
            params["first_air_date_year"] = year
        res = self.get("/search/tv", **params).get("results") or []
        if not res and year:
            res = self.get("/search/tv", query=title).get("results") or []
        return [{"source": self.name, "id": str(s["id"]), "title": s.get("name"), "year": _year(s.get("first_air_date")),
                 "overview": s.get("overview"), "poster": self.url(s.get("poster_path"), "w342")} for s in res[:15]]

    def show(self, sid) -> dict:
        s = self.get(f"/tv/{sid}", append_to_response="aggregate_credits,external_ids,content_ratings")
        cert = next((r.get("rating") for r in (s.get("content_ratings") or {}).get("results", []) if r.get("iso_3166_1") == "US"), None)
        seasons = {x["season_number"]: {"name": x.get("name"), "overview": x.get("overview") or None,
                                        "year": _year(x.get("air_date")), "poster": self.url(x.get("poster_path"), "w342")}
                   for x in s.get("seasons") or []}
        return {"source": self.name, "id": str(s["id"]), "title": s.get("name"), "year": _year(s.get("first_air_date")),
                "overview": s.get("overview"), "rating": s.get("vote_average"),
                "genres": [g["name"] for g in s.get("genres") or []], "cast": self._cast(s.get("aggregate_credits")),
                "network": ", ".join(n["name"] for n in s.get("networks") or []) or None, "status": s.get("status"),
                "premiered": s.get("first_air_date"), "ended": s.get("last_air_date") if s.get("status") in ("Ended", "Canceled") else None,
                "runtime": (s.get("episode_run_time") or [None])[0], "content_rating": cert,
                "creators": [c["name"] for c in s.get("created_by") or []], "seasons": seasons,
                "poster": self.url(s.get("poster_path")), "backdrop": self.url(s.get("backdrop_path"), "w1280"),
                "imdb_id": (s.get("external_ids") or {}).get("imdb_id"), "tmdb_id": s["id"],
                "web_url": f"https://www.themoviedb.org/tv/{s['id']}"}

    def episodes(self, sid, seasons: list[int]) -> dict:
        eps = {}
        for n in seasons:
            try:
                d = self.get(f"/tv/{sid}/season/{n}")
            except httpx.HTTPError:
                continue
            for e in d.get("episodes", []):
                eps[(n, e.get("episode_number"))] = {"title": e.get("name"), "overview": e.get("overview"),
                                                     "rating": e.get("vote_average"), "thumb": self.url(e.get("still_path"), "w780"),
                                                     "airdate": e.get("air_date"), "runtime": e.get("runtime")}
        return eps

    def show_images(self, sid) -> dict:
        d = self.get(f"/tv/{sid}/images", include_image_language="en,null")
        return {"poster": [self.url(x["file_path"]) for x in d.get("posters", [])[:30]],
                "backdrop": [self.url(x["file_path"], "w1280") for x in d.get("backdrops", [])[:30]]}


class TVmaze:
    """Free TV database, no key needed (data licensed CC BY-SA, credit: tvmaze.com)."""
    name = "tvmaze"
    label = "TVmaze"
    api = "https://api.tvmaze.com"
    enabled = True

    @staticmethod
    def _img(i):
        return (i or {}).get("original") or (i or {}).get("medium")

    def search_show(self, title, year=None) -> list[dict]:
        res = get_json(self.api + "/search/shows", params={"q": title}) or []
        out = []
        for r in res[:15]:
            s = r["show"]
            out.append({"source": self.name, "id": str(s["id"]), "title": s.get("name"), "year": _year(s.get("premiered")),
                        "overview": strip_html(s.get("summary")), "poster": ((s.get("image") or {}).get("medium")),
                        "score": r.get("score")})
        if year:  # prefer the right year when several shows share a name
            out.sort(key=lambda x: 0 if x["year"] and abs(x["year"] - year) <= 1 else 1)
        return out

    def _optional(self, path):
        try:
            return get_json(self.api + path)
        except (httpx.HTTPError, ValueError):
            return None

    def show(self, sid) -> dict:
        s = get_json(f"{self.api}/shows/{sid}")
        cast = [{"name": (c.get("person") or {}).get("name"), "character": (c.get("character") or {}).get("name"),
                 "photo": self._img((c.get("person") or {}).get("image"))} for c in (self._optional(f"/shows/{sid}/cast") or [])[:15]]
        creators = [c["person"]["name"] for c in (self._optional(f"/shows/{sid}/crew") or [])
                    if c.get("type") == "Creator" and c.get("person")]
        backdrop = None
        imgs = self._optional(f"/shows/{sid}/images") or []
        bgs = [i for i in imgs if i.get("type") == "background"]
        bgs.sort(key=lambda i: not i.get("main"))
        if bgs:
            backdrop = ((bgs[0].get("resolutions") or {}).get("original") or {}).get("url")
        seasons = {}
        for x in self._optional(f"/shows/{sid}/seasons") or []:
            if x.get("number") is not None:
                seasons[x["number"]] = {"name": x.get("name") or None, "overview": strip_html(x.get("summary")),
                                        "year": _year(x.get("premiereDate")), "poster": self._img(x.get("image"))}
        net = (s.get("network") or {}).get("name") or (s.get("webChannel") or {}).get("name")
        return {"source": self.name, "id": str(s["id"]), "title": s.get("name"), "year": _year(s.get("premiered")),
                "overview": strip_html(s.get("summary")), "rating": (s.get("rating") or {}).get("average"),
                "genres": s.get("genres") or [], "cast": cast, "network": net, "status": s.get("status"),
                "premiered": s.get("premiered"), "ended": s.get("ended"),
                "runtime": s.get("runtime") or s.get("averageRuntime"), "creators": creators, "seasons": seasons,
                "poster": self._img(s.get("image")), "backdrop": backdrop,
                "imdb_id": (s.get("externals") or {}).get("imdb"), "tmdb_id": None, "web_url": s.get("url")}

    def episodes(self, sid, seasons: list[int]) -> dict:
        eps = {}
        for e in get_json(f"{self.api}/shows/{sid}/episodes", params={"specials": 1}) or []:
            if e.get("season") is None or e.get("number") is None:
                continue
            eps[(e["season"], e["number"])] = {"title": e.get("name"), "overview": strip_html(e.get("summary")),
                                               "rating": (e.get("rating") or {}).get("average"),
                                               "thumb": self._img(e.get("image")), "airdate": e.get("airdate"),
                                               "runtime": e.get("runtime")}
        return eps

    def show_images(self, sid) -> dict:
        out = {"poster": [], "backdrop": []}
        for i in get_json(f"{self.api}/shows/{sid}/images") or []:
            url = ((i.get("resolutions") or {}).get("original") or {}).get("url")
            if not url:
                continue
            if i.get("type") == "poster":
                out["poster"].append(url)
            elif i.get("type") == "background":
                out["backdrop"].append(url)
        return out


class ITunes:
    """Apple's public catalogue search, no key needed: movie posters and album covers."""
    name = "itunes"
    label = "iTunes"
    api = "https://itunes.apple.com"
    enabled = True

    @staticmethod
    def big(url: str | None, size="600x900") -> str | None:
        return re.sub(r"/\d+x\d+(bb|-\d+)?\.(jpg|png)$", f"/{size}bb.jpg", url) if url else None

    def _search(self, **params) -> list[dict]:
        return (get_json(self.api + "/search", params={"country": "us", "limit": 15, **params}) or {}).get("results") or []

    def _movie(self, m) -> dict:
        return {"source": self.name, "id": str(m.get("trackId")), "title": m.get("trackName"),
                "year": _year(m.get("releaseDate")), "overview": m.get("longDescription") or m.get("shortDescription"),
                "rating": None, "genres": [m["primaryGenreName"]] if m.get("primaryGenreName") else [], "cast": [],
                "director": m.get("artistName"), "poster": self.big(m.get("artworkUrl100")), "backdrop": None,
                "runtime": round(m["trackTimeMillis"] / 60000) if m.get("trackTimeMillis") else None,
                "content_rating": m.get("contentAdvisoryRating"), "imdb_id": None, "tmdb_id": None,
                "web_url": m.get("trackViewUrl")}

    def search_movie(self, title, year=None) -> list[dict]:
        out = []
        for m in self._search(term=title, media="movie", entity="movie"):
            r = self._movie(m)
            out.append({**r, "poster": self.big(m.get("artworkUrl100"), "200x300")})
        if year:
            out.sort(key=lambda x: 0 if x["year"] and abs(x["year"] - year) <= 1 else 1)
        return out

    def movie(self, mid) -> dict:
        res = (get_json(self.api + "/lookup", params={"id": mid, "country": "us"}) or {}).get("results") or []
        if not res:
            raise LookupError("iTunes item not found")
        return self._movie(res[0])

    def movie_images(self, mid) -> dict:
        m = self.movie(mid)
        return {"poster": [m["poster"]] if m["poster"] else [], "backdrop": []}

    def search_album(self, artist: str, album: str) -> list[dict]:
        out = []
        for a in self._search(term=f"{artist} {album}", media="music", entity="album"):
            out.append({"source": self.name, "id": str(a.get("collectionId")), "title": a.get("collectionName"),
                        "artist": a.get("artistName"), "year": _year(a.get("releaseDate")),
                        "cover": self.big(a.get("artworkUrl100"), "1000x1000"),
                        "thumb": self.big(a.get("artworkUrl100"), "300x300")})
        return out


class Wikipedia:
    """English Wikipedia (no key): a summary and the lead image, which for a film is
    normally its poster. Used for movies the other sources don't have."""
    name = "wikipedia"
    label = "Wikipedia"
    api = "https://en.wikipedia.org"
    enabled = True

    def _summary(self, title: str) -> dict:
        return get_json(f"{self.api}/api/rest_v1/page/summary/{quote(title.replace(' ', '_'), safe='')}")

    @staticmethod
    def _is_film(d: dict) -> bool:
        desc = (d.get("description") or "").lower()
        return d.get("type") != "disambiguation" and ("film" in desc or "movie" in desc)

    @staticmethod
    def _clean_title(t: str) -> str:
        return re.sub(r"\s*\((?:\d{4} )?(?:[a-z ]+ )?film\)$", "", t or "", flags=re.I)

    def _result(self, d: dict) -> dict:
        desc = d.get("description") or ""
        img = (d.get("originalimage") or {}).get("source") or (d.get("thumbnail") or {}).get("source")
        director = None
        m = re.search(r"film (?:directed )?by (.+)$", desc)
        if m:
            director = m.group(1).strip()
        return {"source": self.name, "id": d.get("title"), "title": self._clean_title(d.get("title")),
                "year": _year(re.search(r"\b(19|20)\d{2}\b", desc).group(0)) if re.search(r"\b(19|20)\d{2}\b", desc) else None,
                "overview": d.get("extract"), "rating": None, "genres": [], "cast": [], "director": director,
                "poster": img, "backdrop": None, "imdb_id": None, "tmdb_id": None,
                "web_url": ((d.get("content_urls") or {}).get("desktop") or {}).get("page")}

    def search_movie(self, title, year=None) -> list[dict]:
        q = f"{title} {year} film" if year else f"{title} film"
        hits = (get_json(f"{self.api}/w/api.php", params={"action": "query", "list": "search", "srsearch": q,
                                                          "srlimit": 6, "format": "json"}) or {}).get("query", {}).get("search", [])
        out = []
        for h in hits:
            try:
                d = self._summary(h["title"])
            except httpx.HTTPError:
                continue
            if self._is_film(d):
                r = self._result(d)
                out.append({k: r[k] for k in ("source", "id", "title", "year", "overview", "poster")})
        if year:
            out.sort(key=lambda x: 0 if x["year"] and abs(x["year"] - year) <= 1 else 1)
        return out

    def movie(self, mid) -> dict:
        return self._result(self._summary(mid))

    def movie_images(self, mid) -> dict:
        m = self.movie(mid)
        return {"poster": [m["poster"]] if m["poster"] else [], "backdrop": []}


def movie_providers() -> list:
    return [p for p in (TMDB(), ITunes(), Wikipedia()) if p.enabled]


def show_providers() -> list:
    return [p for p in (TMDB(), TVmaze()) if p.enabled]


def provider(name: str):
    return {"tmdb": TMDB, "tvmaze": TVmaze, "itunes": ITunes, "wikipedia": Wikipedia}[name]()


def best_match(results: list[dict], title: str, year: int | None) -> dict | None:
    """Pick the result whose title is close enough (and year, when known)."""
    best, best_score = None, 0.0
    for i, r in enumerate(results):
        s = similarity(r.get("title"), title)
        if year and r.get("year"):
            s += 0.15 if abs(r["year"] - year) <= 1 else -0.25
        s -= i * 0.01  # the provider's own ranking breaks ties
        if s > best_score:
            best, best_score = r, s
    return best if best_score >= 0.72 else None


# --------------------------------------------------------------------------- applying results

def _j(v):
    return json.dumps(v) if v else None


def _cast_with_photos(cast: list | None) -> list[dict]:
    """Download cast photos into the cache so pages load fast and work offline."""
    out = []
    for c in (cast or [])[:15]:
        if isinstance(c, str):
            c = {"name": c}
        if not c.get("name"):
            continue
        out.append({"name": c["name"], "character": c.get("character"), "photo": download_image(c.get("photo"))})
    return out


def apply_movie(item: dict, info: dict) -> None:
    lp, lb = local_movie_art(item["path"])
    poster = item["poster"] if item.get("poster_locked") else (lp or download_image(info.get("poster")) or item.get("poster"))
    backdrop = item["backdrop"] if item.get("backdrop_locked") else (lb or download_image(info.get("backdrop")) or item.get("backdrop"))
    db.run("""UPDATE items SET title=?, year=COALESCE(?,year), overview=?, rating=?, genres=?, cast_list=?, director=?,
              tagline=?, content_rating=?, runtime=?, poster=?, backdrop=?, imdb_id=COALESCE(?,imdb_id),
              tmdb_id=COALESCE(?,tmdb_id), web_url=?, meta_source=?, meta_id=?, meta_error=NULL, meta_done=1 WHERE id=?""",
           (info.get("title") or item["title"], info.get("year"), info.get("overview"), info.get("rating"),
            _j(info.get("genres")), _j(_cast_with_photos(info.get("cast"))), info.get("director"), info.get("tagline"),
            info.get("content_rating"), info.get("runtime"), poster, backdrop, info.get("imdb_id"), info.get("tmdb_id"),
            info.get("web_url"), info["source"], info["id"], item["id"]))


def apply_show(show: dict, info: dict, prov) -> None:
    lp, lb = local_show_art(show["id"])
    poster = show["poster"] if show.get("poster_locked") else (lp or download_image(info.get("poster")) or show.get("poster"))
    backdrop = show["backdrop"] if show.get("backdrop_locked") else (lb or download_image(info.get("backdrop")) or show.get("backdrop"))
    db.run("""UPDATE shows SET year=COALESCE(?,year), overview=?, rating=?, genres=?, cast_list=?, network=?, status=?,
              premiered=?, ended=?, runtime=?, creators=?, web_url=?,
              poster=?, backdrop=?, imdb_id=COALESCE(?,imdb_id), tmdb_id=COALESCE(?,tmdb_id),
              meta_source=?, meta_id=?, display_name=?, meta_error=NULL, meta_done=1 WHERE id=?""",
           (info.get("year"), info.get("overview"), info.get("rating"), _j(info.get("genres")),
            _j(_cast_with_photos(info.get("cast"))), info.get("network"), info.get("status"),
            info.get("premiered"), info.get("ended"), info.get("runtime"), _j(info.get("creators")), info.get("web_url"),
            poster, backdrop, info.get("imdb_id"), info.get("tmdb_id"),
            info["source"], info["id"], info.get("title"), show["id"]))
    have = [r["season"] for r in db.q("SELECT DISTINCT season FROM items WHERE show_id=? AND season IS NOT NULL", (show["id"],))]
    seasons = info.get("seasons") or {}
    for n in have:
        se = seasons.get(n) or {}
        db.run("""INSERT INTO seasons(show_id, season, name, overview, year, poster) VALUES(?,?,?,?,?,?)
                  ON CONFLICT(show_id, season) DO UPDATE SET name=excluded.name, overview=excluded.overview,
                  year=excluded.year, poster=COALESCE(excluded.poster, seasons.poster)""",
               (show["id"], n, se.get("name"), se.get("overview"), se.get("year"), download_image(se.get("poster"))))
    try:
        eps = prov.episodes(info["id"], have)
    except httpx.HTTPError as e:
        log.warning("episode list failed for %s: %s", show["name"], e)
        eps = {}
    for it in db.q("SELECT * FROM items WHERE show_id=?", (show["id"],)):
        e = eps.get((it["season"], it["episode"]))
        local = local_episode_thumb(it["path"])
        thumb = it["poster"] if it.get("poster_locked") else (local or (download_image(e["thumb"]) if e and e.get("thumb") else None) or it.get("poster"))
        if e:
            db.run("""UPDATE items SET title=COALESCE(?,title), overview=?, rating=?, airdate=?, runtime=?, poster=?,
                      meta_error=NULL, meta_done=1 WHERE id=?""",
                   (e.get("title"), e.get("overview"), e.get("rating"), e.get("airdate"), e.get("runtime"), thumb, it["id"]))
        else:
            db.run("UPDATE items SET poster=?, meta_done=1 WHERE id=?", (thumb, it["id"]))


# Outcome of a lookup: "ok", "notfound" (searched fine, no good match) or "error" (couldn't reach the sites)

def _search_and_apply_movie(item: dict) -> tuple[str, str | None]:
    errors = []
    queries = [item["title"]]
    for prov in movie_providers():
        for q in queries:
            try:
                m = best_match(prov.search_movie(q, item.get("year")), q, item.get("year"))
                if m:
                    apply_movie(item, prov.movie(m["id"]))
                    return "ok", None
            except (httpx.HTTPError, LookupError, ValueError) as e:
                errors.append(f"{prov.label}: {e}")
                log.warning("%s movie lookup failed for %s: %s", prov.label, item["title"], e)
    if errors and len(errors) == len(movie_providers()) * len(queries):
        return "error", "; ".join(errors)
    return "notfound", "No match found online" + (f" ({'; '.join(errors)})" if errors else "")


def _search_and_apply_show(show: dict) -> tuple[str, str | None]:
    errors = []
    queries = [q for q in dict.fromkeys([show["name"], show.get("alt_name")]) if q]
    for prov in show_providers():
        for q in queries:
            try:
                m = best_match(prov.search_show(q, show.get("year")), q, show.get("year"))
                if m:
                    apply_show(show, prov.show(m["id"]), prov)
                    return "ok", None
            except (httpx.HTTPError, LookupError, ValueError) as e:
                errors.append(f"{prov.label}: {e}")
                log.warning("%s show lookup failed for %s: %s", prov.label, q, e)
    if errors and len(errors) == len(show_providers()) * len(queries):
        return "error", "; ".join(errors)
    return "notfound", "No match found online" + (f" ({'; '.join(errors)})" if errors else "")


def refresh_movie(item: dict) -> bool:
    """(Re)load a movie's info: the match found before (or chosen with Fix match), else search."""
    if item.get("meta_source") and item.get("meta_id"):
        try:
            apply_movie(item, provider(item["meta_source"]).movie(item["meta_id"]))
            return True
        except (httpx.HTTPError, LookupError, KeyError) as e:
            log.warning("refresh failed for %s: %s", item["title"], e)
            db.run("UPDATE items SET meta_error=? WHERE id=?", (str(e), item["id"]))
            return False
    outcome, err = _search_and_apply_movie(item)
    if outcome == "ok":
        return True
    lp, lb = local_movie_art(item["path"])
    # "error": the sites couldn't be reached, so try again on the next scan instead of waiting a week
    db.run("UPDATE items SET poster=COALESCE(?,poster), backdrop=COALESCE(?,backdrop), meta_done=?, meta_error=? WHERE id=?",
           (None if item.get("poster_locked") else lp, None if item.get("backdrop_locked") else lb,
            0 if outcome == "error" else 2, err, item["id"]))
    return False


def refresh_show(show: dict) -> bool:
    if show.get("meta_source") and show.get("meta_id"):
        try:
            prov = provider(show["meta_source"])
            apply_show(show, prov.show(show["meta_id"]), prov)
            return True
        except (httpx.HTTPError, LookupError, KeyError) as e:
            log.warning("refresh failed for %s: %s", show["name"], e)
            db.run("UPDATE shows SET meta_error=? WHERE id=?", (str(e), show["id"]))
            return False
    outcome, err = _search_and_apply_show(show)
    if outcome == "ok":
        return True
    lp, lb = local_show_art(show["id"])
    db.run("UPDATE shows SET poster=COALESCE(?,poster), backdrop=COALESCE(?,backdrop), meta_done=?, meta_error=? WHERE id=?",
           (None if show.get("poster_locked") else lp, None if show.get("backdrop_locked") else lb,
            0 if outcome == "error" else 2, err, show["id"]))
    for it in db.q("SELECT id, path, poster_locked FROM items WHERE show_id=? AND meta_done=0", (show["id"],)):
        t = None if it["poster_locked"] else local_episode_thumb(it["path"])
        db.run("UPDATE items SET poster=COALESCE(?,poster), meta_done=? WHERE id=?", (t, 0 if outcome == "error" else 2, it["id"]))
    return False


def refresh_album(album: dict) -> bool:
    if album.get("cover_locked") or (album.get("cover") and Path(album["cover"]).exists()):
        db.run("UPDATE albums SET meta_done=1 WHERE id=?", (album["id"],))
        return True
    try:
        res = ITunes().search_album(album["artist"], album["title"])
    except httpx.HTTPError as e:
        log.warning("album cover lookup failed for %s: %s", album["title"], e)
        db.run("UPDATE albums SET meta_error=? WHERE id=?", (str(e), album["id"]))
        return False
    best = None
    for r in res:
        s = similarity(r["title"], album["title"]) * 0.7 + similarity(r["artist"], album["artist"]) * 0.3
        if s >= 0.75 and (best is None or s > best[0]):
            best = (s, r)
    if best:
        path = download_image(best[1]["cover"])
        if path:
            db.run("UPDATE albums SET cover=?, year=COALESCE(year,?), meta_done=1, meta_error=NULL WHERE id=?",
                   (path, best[1]["year"], album["id"]))
            return True
    db.run("UPDATE albums SET meta_done=2, meta_error='No cover found online' WHERE id=?", (album["id"],))
    return False


RETRY_AFTER = 86400 * 7  # items nothing was found for are searched again after a week


def enrich_library(library_id: int) -> None:
    """Fill in missing info for a library (called after every scan)."""
    old = time.time() - RETRY_AFTER
    for item in db.q("""SELECT * FROM items WHERE library_id=? AND kind='movie'
                        AND (meta_done=0 OR (meta_done=2 AND COALESCE(meta_tried,0)<?))""", (library_id, old)):
        db.run("UPDATE items SET meta_tried=? WHERE id=?", (time.time(), item["id"]))
        refresh_movie(item)
    for show in db.q("""SELECT s.* FROM shows s WHERE s.library_id=? AND (s.meta_done=0
                        OR (s.meta_done=2 AND COALESCE(s.meta_tried,0)<?)
                        OR EXISTS (SELECT 1 FROM items i WHERE i.show_id=s.id AND i.meta_done=0))""", (library_id, old)):
        db.run("UPDATE shows SET meta_tried=? WHERE id=?", (time.time(), show["id"]))
        refresh_show(show)
    for album in db.q("""SELECT * FROM albums WHERE library_id=? AND (meta_done=0
                         OR (meta_done=2 AND COALESCE(meta_tried,0)<?))""", (library_id, old)):
        db.run("UPDATE albums SET meta_tried=? WHERE id=?", (time.time(), album["id"]))
        refresh_album(album)


# --------------------------------------------------------------------------- user choices

def search_matches(kind: str, query: str, year: int | None) -> tuple[list[dict], list[str]]:
    """Candidates for "Fix match"; kind is 'movie' or 'show'."""
    provs = movie_providers() if kind == "movie" else show_providers()
    out, errors = [], []
    for p in provs:
        try:
            res = p.search_movie(query, year) if kind == "movie" else p.search_show(query, year)
            for r in res:
                r["source_label"] = p.label
            out += res
        except (httpx.HTTPError, ValueError) as e:
            errors.append(f"{p.label}: {e}")
    return out, errors


def artwork_candidates(target: str, row: dict, art: str) -> tuple[list[dict], list[str]]:
    """Possible posters/backgrounds for an item, show or album.
    Returns [{url, source}] where url is an http(s) URL or 'local:<cache key>'."""
    out: list[dict] = []
    errors: list[str] = []
    seen = set()

    def add(url, source):
        if url and url not in seen:
            seen.add(url)
            out.append({"url": url, "source": source})

    def add_local(path, source):
        if path and Path(path).exists():
            add("local:" + register_local(path), source)

    try:
        if target == "album":
            if row.get("cover"):
                add_local(row["cover"], "Current")
            ep = db.q1("SELECT path FROM items WHERE album_id=? LIMIT 1", (row["id"],))
            if ep:
                folder = Path(ep["path"]).parent
                for p in sorted(folder.iterdir()):
                    if p.suffix.lower() in IMG_EXT:
                        add_local(str(p), "In folder")
            for r in ITunes().search_album(row["artist"], row["title"]):
                add(r["cover"], f"iTunes: {r['title']}")
            return out, errors

        if target == "show":
            lp, lb = local_show_art(row["id"])
            add_local(lp if art == "poster" else lb, "In folder")
            if row.get(art):
                add_local(row[art], "Current")
            ids = {}
            if row.get("meta_source"):
                ids[row["meta_source"]] = row["meta_id"]
            if row.get("tmdb_id"):
                ids["tmdb"] = str(row["tmdb_id"])
            for p in show_providers():
                sid = ids.get(p.name)
                if not sid:
                    m = best_match(p.search_show(row["name"], row.get("year")), row.get("display_name") or row["name"], row.get("year"))
                    sid = m["id"] if m else None
                if sid:
                    for u in p.show_images(sid)[art]:
                        add(u, p.label)
            return out, errors

        # item: movie or episode
        if row["kind"] == "movie":
            lp, lb = local_movie_art(row["path"])
            add_local(lp if art == "poster" else lb, "In folder")
        if row.get(art):
            add_local(row[art], "Current")
        if row["kind"] == "movie":
            ids = {}
            if row.get("meta_source"):
                ids[row["meta_source"]] = row["meta_id"]
            if row.get("tmdb_id"):
                ids["tmdb"] = str(row["tmdb_id"])
            for p in movie_providers():
                mid = ids.get(p.name)
                if not mid:
                    m = best_match(p.search_movie(row["title"], row.get("year")), row["title"], row.get("year"))
                    mid = m["id"] if m else None
                if mid:
                    for u in p.movie_images(mid)[art]:
                        add(u, p.label)
        if art == "poster":  # frames from the video itself
            from .media import video_frame
            dur = row.get("duration") or 0
            for frac in (0.1, 0.25, 0.4, 0.55, 0.7, 0.85):
                f = video_frame(row["path"], dur * frac if dur else frac * 60)
                if f:
                    t = int(dur * frac)
                    add_local(str(f), f"Video frame at {t // 60}:{t % 60:02d}")
    except (httpx.HTTPError, ValueError, LookupError, OSError) as e:
        errors.append(str(e))
    return out, errors


# A short-lived map from random keys to local image paths, so the server can show
# local candidates to the browser without exposing file paths.
_local_keys: dict[str, str] = {}


def register_local(path: str) -> str:
    import hashlib
    key = hashlib.sha1(path.encode()).hexdigest()[:20]
    _local_keys[key] = path
    return key


def local_path(key: str) -> str | None:
    return _local_keys.get(key)


def resolve_choice(url: str) -> str | None:
    """Turn a chosen candidate into a stored image path."""
    if url.startswith("local:"):
        p = local_path(url[6:])
        if not p:
            return None
        # copy frames/cached files somewhere permanent so cache clean-ups can't lose them
        if str(data_dir() / "cache") in p:
            d = data_dir() / "artwork"
            d.mkdir(exist_ok=True)
            dst = d / Path(p).name
            shutil.copyfile(p, dst)
            return str(dst)
        return p
    if url.startswith(("http://", "https://")):
        return download_image(url)
    return None

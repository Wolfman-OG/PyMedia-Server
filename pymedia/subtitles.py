"""Subtitles: files next to videos, tracks inside videos, and downloads from
OpenSubtitles.com (official REST API) and Podnapisi.net (its JSON search API)."""
from __future__ import annotations

import io
import json
import logging
import os
import re
import struct
import subprocess
import threading
import time
import zipfile
from pathlib import Path

import httpx

from . import __version__, db
from .config import config, data_dir
from .media import NO_WINDOW, cache_file, ffmpeg_bin, probe

log = logging.getLogger("pymedia.subtitles")

SUB_EXT = {".srt", ".ass", ".ssa", ".vtt"}
TEXT_CODECS = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"}
USER_AGENT = f"PyMedia v{__version__}"

# ISO 639 (2-letter <-> 3-letter, including the "bibliographic" variants) and English names
LANGS = {
    "en": ("eng", "English"), "es": ("spa", "Spanish"), "fr": ("fre", "French"), "de": ("ger", "German"),
    "it": ("ita", "Italian"), "pt": ("por", "Portuguese"), "nl": ("dut", "Dutch"), "sv": ("swe", "Swedish"),
    "no": ("nor", "Norwegian"), "da": ("dan", "Danish"), "fi": ("fin", "Finnish"), "pl": ("pol", "Polish"),
    "cs": ("cze", "Czech"), "sk": ("slo", "Slovak"), "sl": ("slv", "Slovenian"), "hr": ("hrv", "Croatian"),
    "sr": ("srp", "Serbian"), "bs": ("bos", "Bosnian"), "hu": ("hun", "Hungarian"), "ro": ("rum", "Romanian"),
    "bg": ("bul", "Bulgarian"), "el": ("gre", "Greek"), "tr": ("tur", "Turkish"), "ru": ("rus", "Russian"),
    "uk": ("ukr", "Ukrainian"), "ar": ("ara", "Arabic"), "he": ("heb", "Hebrew"), "fa": ("per", "Persian"),
    "hi": ("hin", "Hindi"), "zh": ("chi", "Chinese"), "ja": ("jpn", "Japanese"), "ko": ("kor", "Korean"),
    "th": ("tha", "Thai"), "vi": ("vie", "Vietnamese"), "id": ("ind", "Indonesian"), "ms": ("may", "Malay"),
    "et": ("est", "Estonian"), "lv": ("lav", "Latvian"), "lt": ("lit", "Lithuanian"), "is": ("ice", "Icelandic"),
}
_ALT3 = {"fra": "fr", "deu": "de", "nld": "nl", "ces": "cs", "slk": "sk", "ron": "ro", "ell": "el",
         "fas": "fa", "zho": "zh", "msa": "ms", "isl": "is", "nob": "no", "nno": "no", "pob": "pt"}
_BY3 = {v[0]: k for k, v in LANGS.items()} | _ALT3
_BYNAME = {v[1].lower(): k for k, v in LANGS.items()} | {"brazilian": "pt", "portuguese-br": "pt", "castilian": "es",
                                                         "latino": "es", "farsi": "fa", "chinese-simplified": "zh"}


def norm_lang(code: str | None) -> str:
    """Normalise a language tag to a 2-letter code ('und' if unknown)."""
    if not code:
        return "und"
    c = code.strip().lower().replace("_", "-")
    if c in LANGS:
        return c
    base = c.split("-")[0]
    if base in LANGS:
        return base
    if c in _BY3:
        return _BY3[c]
    if c in _BYNAME:
        return _BYNAME[c]
    return "und"


def lang_name(code: str) -> str:
    return LANGS.get(code, (None, code.upper() if code != "und" else "Unknown"))[1]


# ---------------------------------------------------------------- text helpers

# legacy Windows code page most subtitle files in each language were written in
_CP = {**{l: "cp1252" for l in ("en", "es", "fr", "de", "it", "pt", "nl", "sv", "no", "da", "fi", "is", "id", "ms")},
       **{l: "cp1250" for l in ("pl", "cs", "sk", "sl", "hr", "hu", "ro", "bs")},
       **{l: "cp1251" for l in ("ru", "uk", "bg", "sr")},
       "el": "cp1253", "tr": "cp1254", "he": "cp1255", "ar": "cp1256", "fa": "cp1256",
       "et": "cp1257", "lv": "cp1257", "lt": "cp1257", "vi": "cp1258", "th": "cp874",
       "zh": "gb18030", "ja": "cp932", "ko": "cp949"}


def decode_bytes(raw: bytes, lang: str | None = None) -> str:
    """Decode subtitle bytes, fixing old 8-bit encodings (Windows-1252, -1250, -1251 ...).
    The language, when known, picks the right legacy code page; otherwise it is detected."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    if lang in _CP:
        try:
            return raw.decode(_CP[lang])
        except UnicodeDecodeError:
            pass
    try:
        from charset_normalizer import from_bytes
        best = from_bytes(raw).best()
        if best is not None:
            return str(best)
    except ImportError:
        pass
    return raw.decode("cp1252", errors="replace")


_TS = re.compile(r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})")


def srt_to_vtt(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    out = ["WEBVTT", ""]
    for block in re.split(r"\n\s*\n", text):
        lines = [l for l in block.split("\n")]
        while lines and not lines[0].strip():
            lines.pop(0)
        if not lines:
            continue
        if "-->" not in lines[0] and len(lines) > 1 and "-->" in lines[1]:
            lines = lines[1:]
        if "-->" not in lines[0]:
            continue
        timing = _TS.sub(lambda m: f"{int(m[1]):02d}:{m[2]}:{m[3]}.{m[4].ljust(3, '0')}", lines[0])
        timing = re.sub(r"\s+(?:X1|Y1|X2|Y2):\S+", "", timing)
        body = "\n".join(lines[1:])
        body = re.sub(r"\{\\[^}]*\}", "", body)  # ASS-style overrides some SRTs carry
        out += [timing, body, ""]
    return "\n".join(out) + "\n"


def _vtt_ts(t: float) -> str:
    t = max(0.0, t)
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}"


def shift_vtt(vtt: str, offset: float) -> str:
    """Move all cues `offset` seconds earlier (for transcodes that start mid-file)."""
    if not offset:
        return vtt
    def conv(m):
        a, b = m.group(1), m.group(2)
        def secs(x):
            parts = x.split(":")
            if len(parts) == 2:
                parts = ["0"] + parts
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        ta, tb = secs(a) - offset, secs(b) - offset
        if tb <= 0:
            return "00:00:00.000 --> 00:00:00.000"
        return f"{_vtt_ts(ta)} --> {_vtt_ts(tb)}"
    return re.sub(r"(\d+:\d{2}(?::\d{2})?\.\d{3})\s*-->\s*(\d+:\d{2}(?::\d{2})?\.\d{3})", conv, vtt)


def _ffmpeg_to_vtt(args: list[str]) -> str | None:
    r = subprocess.run([ffmpeg_bin(), "-hide_banner", "-v", "error", "-nostdin", *args, "-f", "webvtt", "pipe:1"],
                       capture_output=True, timeout=300, check=False, **NO_WINDOW)
    if r.returncode != 0 or not r.stdout:
        log.warning("ffmpeg subtitle conversion failed: %s", r.stderr.decode(errors="replace")[:300])
        return None
    return r.stdout.decode("utf-8", errors="replace")


def subtitle_vtt(sub: dict) -> str | None:
    """WebVTT text for any text-based subtitle row (cached)."""
    item = db.q1("SELECT path, mtime FROM items WHERE id=?", (sub["item_id"],))
    if not item:
        return None
    if sub["source"] == "embedded":
        key = f"vtt:{item['path']}:{item['mtime']}:{sub['stream_index']}"
    else:
        try:
            key = f"vtt:{sub['path']}:{os.path.getmtime(sub['path'])}"
        except OSError:
            return None
    out = cache_file(key, ".vtt")
    if out.exists():
        return out.read_text("utf-8")
    vtt = None
    if sub["source"] == "embedded":
        vtt = _ffmpeg_to_vtt(["-i", item["path"], "-map", f"0:s:{sub['stream_index']}"])
    else:
        text = decode_bytes(Path(sub["path"]).read_bytes(), sub["lang"])
        ext = Path(sub["path"]).suffix.lower()
        if ext == ".srt":
            vtt = srt_to_vtt(text)
        elif ext == ".vtt":
            vtt = text if text.lstrip().startswith("WEBVTT") else "WEBVTT\n\n" + text
        else:  # .ass / .ssa via ffmpeg, from a UTF-8 copy
            tmp = cache_file("utf8:" + sub["path"], ext)
            tmp.write_text(text, "utf-8")
            vtt = _ffmpeg_to_vtt(["-i", str(tmp)])
    if vtt:
        out.write_text(vtt, "utf-8")
    return vtt


def subtitle_raw(sub: dict) -> tuple[bytes, str]:
    """Original-format subtitle as UTF-8 (for the desktop player)."""
    if sub["source"] == "embedded":
        vtt = subtitle_vtt(sub) or "WEBVTT\n"
        return vtt.encode(), ".vtt"
    text = decode_bytes(Path(sub["path"]).read_bytes(), sub["lang"])
    return text.encode("utf-8"), Path(sub["path"]).suffix.lower()


# ---------------------------------------------------------------- local + embedded

def _lang_from_name(name: str, video_stem: str) -> tuple[str, bool]:
    rest = name[len(video_stem):] if name.startswith(video_stem) else name
    tokens = [t for t in re.split(r"[\s._\-\[\]()]+", rest.lower()) if t]
    forced = "forced" in tokens
    for t in reversed(tokens):
        lang = norm_lang(t)
        if lang != "und":
            return lang, forced
    return "und", forced


def find_local_files(video: Path) -> list[tuple[Path, str, bool]]:
    found = []
    stem = video.stem
    try:
        siblings = list(video.parent.iterdir())
    except OSError:
        return found
    for p in siblings:
        if p.suffix.lower() in SUB_EXT and p.is_file() and p.stem.startswith(stem):
            lang, forced = _lang_from_name(p.stem, stem)
            found.append((p, lang, forced))
    for sub_dir in ("Subs", "subs", "Subtitles", "subtitles"):
        d = video.parent / sub_dir
        if not d.is_dir():
            continue
        # either Subs/<video name>/*.srt (common for TV) or Subs/*.srt
        target = d / stem if (d / stem).is_dir() else d
        for p in target.iterdir():
            if p.suffix.lower() in SUB_EXT and p.is_file():
                if target == d and not p.stem.startswith(stem) and len([x for x in video.parent.iterdir() if x.suffix.lower() in {'.mkv', '.mp4', '.avi'}]) > 1:
                    continue  # shared Subs folder with several videos: only take matching names
                lang, forced = _lang_from_name(p.stem, stem)
                found.append((p, lang, forced))
    return found


def index_local(item: dict) -> None:
    """Register subtitle files beside a video and subtitle tracks inside it."""
    now = time.time()
    with db.tx() as c:
        c.execute("DELETE FROM subtitles WHERE item_id=? AND source IN ('local','embedded')", (item["id"],))
        known = {r[0] for r in c.execute("SELECT path FROM subtitles WHERE item_id=? AND path IS NOT NULL", (item["id"],))}
        for p, lang, forced in find_local_files(Path(item["path"])):
            if str(p) in known:
                continue  # one we downloaded and saved next to the video
            c.execute("INSERT INTO subtitles(item_id,source,lang,label,path,codec,forced,text_based,created) VALUES(?,?,?,?,?,?,?,?,?)",
                      (item["id"], "local", lang, p.name, str(p), p.suffix.lower().lstrip("."), int(forced), 1, now))
        for s in probe(item["path"]).get("subtitle_streams", []):
            c.execute("INSERT INTO subtitles(item_id,source,lang,label,stream_index,codec,forced,text_based,created) VALUES(?,?,?,?,?,?,?,?,?)",
                      (item["id"], "embedded", norm_lang(s["lang"]), s["title"] or None, s["index"], s["codec"],
                       int(s["forced"]), int((s["codec"] or "") in TEXT_CODECS), now))
        c.execute("UPDATE items SET subs_scanned=1 WHERE id=?", (item["id"],))


def index_local_for_library(library_id: int) -> None:
    for item in db.q("SELECT id, path FROM items WHERE library_id=? AND kind IN ('movie','episode') AND subs_scanned=0", (library_id,)):
        try:
            index_local(item)
        except Exception as e:
            log.warning("subtitle scan failed for %s: %s", item["path"], e)


# ---------------------------------------------------------------- online providers

def opensubtitles_hash(path: str) -> str | None:
    """The OpenSubtitles 'moviehash': file size + 64-bit sums of the first and last 64 KiB."""
    try:
        size = os.path.getsize(path)
        if size < 131072:
            return None
        h = size
        with open(path, "rb") as f:
            for pos in (0, size - 65536):
                f.seek(pos)
                buf = f.read(65536)
                for (v,) in struct.iter_unpack("<Q", buf):
                    h = (h + v) & 0xFFFFFFFFFFFFFFFF
        return f"{h:016x}"
    except OSError:
        return None


class QuotaReached(Exception):
    pass


def video_query(item: dict) -> dict:
    q = {"title": item.get("title"), "year": item.get("year"), "season": None, "episode": None,
         "imdb_id": item.get("imdb_id"), "tmdb_id": item.get("tmdb_id"), "show_imdb": None, "show_tmdb": None}
    if item["kind"] == "episode" and item.get("show_id"):
        show = db.q1("SELECT * FROM shows WHERE id=?", (item["show_id"],)) or {}
        q.update(title=show.get("name"), year=show.get("year"), season=item.get("season"), episode=item.get("episode"),
                 show_imdb=show.get("imdb_id"), show_tmdb=show.get("tmdb_id"), imdb_id=None, tmdb_id=None)
    return q


def _release_score(names: list[str], video_path: str) -> int:
    stem_tokens = set(re.split(r"[\s._\-\[\]()]+", Path(video_path).stem.lower()))
    best = 0
    for n in names:
        toks = set(re.split(r"[\s._\-\[\]()]+", (n or "").lower()))
        best = max(best, len(stem_tokens & toks))
    return best


class OpenSubtitlesCom:
    name = "opensubtitles"
    base = "https://api.opensubtitles.com/api/v1/"

    def __init__(self) -> None:
        self.key = config["opensubtitles_api_key"]
        self.token: str | None = None
        self.client = httpx.Client(timeout=30, follow_redirects=True)

    @property
    def enabled(self) -> bool:
        return bool(self.key)

    def _headers(self, auth=False) -> dict:
        h = {"Api-Key": self.key, "User-Agent": USER_AGENT, "Accept": "application/json",
             "Content-Type": "application/json"}
        if auth and self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def login(self) -> None:
        user, pw = config["opensubtitles_username"], config["opensubtitles_password"]
        if not user or not pw or self.token:
            return
        r = self.client.post(self.base + "login", json={"username": user, "password": pw}, headers=self._headers())
        if r.status_code == 200:
            data = r.json()
            self.token = data.get("token")
            if data.get("base_url"):
                self.base = f"https://{data['base_url']}/api/v1/"
        else:
            log.warning("OpenSubtitles login failed (%s); continuing without an account", r.status_code)

    def search(self, item: dict, langs: list[str]) -> list[dict]:
        q = video_query(item)
        params: dict = {"languages": ",".join(sorted(langs))}
        h = opensubtitles_hash(item["path"])
        criteria = []
        if h:
            criteria.append({"moviehash": h})
        if q["season"] is not None and q["episode"] is not None:
            base = {"season_number": q["season"], "episode_number": q["episode"], "type": "episode"}
            if q["show_imdb"]:
                criteria.append({**base, "parent_imdb_id": int(str(q["show_imdb"]).lstrip("t"))})
            if q["show_tmdb"]:
                criteria.append({**base, "parent_tmdb_id": q["show_tmdb"]})
            criteria.append({**base, "query": q["title"]})
        else:
            if q["imdb_id"]:
                criteria.append({"imdb_id": int(str(q["imdb_id"]).lstrip("t")), "type": "movie"})
            if q["tmdb_id"]:
                criteria.append({"tmdb_id": q["tmdb_id"], "type": "movie"})
            criteria.append({"query": q["title"], "type": "movie", **({"year": q["year"]} if q["year"] else {})})
        seen, results = set(), []
        for crit in criteria:
            r = self.client.get(self.base + "subtitles", params={**params, **crit}, headers=self._headers())
            if r.status_code == 429:
                time.sleep(1.5)
                r = self.client.get(self.base + "subtitles", params={**params, **crit}, headers=self._headers())
            r.raise_for_status()
            for d in r.json().get("data", []):
                a = d.get("attributes", {})
                files = a.get("files") or []
                if not files or a.get("machine_translated") or a.get("ai_translated"):
                    continue
                fid = files[0]["file_id"]
                if fid in seen:
                    continue
                seen.add(fid)
                results.append({
                    "provider": self.name, "id": str(fid), "lang": norm_lang(a.get("language")),
                    "name": a.get("release") or files[0].get("file_name") or "",
                    "downloads": int(a.get("download_count") or 0),
                    "hash_match": bool(a.get("moviehash_match")),
                    "hearing_impaired": bool(a.get("hearing_impaired")),
                    "score": (100 if a.get("moviehash_match") else 0) + _release_score([a.get("release") or ""], item["path"]) * 5
                             + min(20, int(a.get("download_count") or 0) // 500) - (10 if a.get("foreign_parts_only") else 0),
                })
            if results and crit.get("moviehash"):
                break  # exact file matches are the best we can get
        return results

    def download(self, result: dict) -> bytes:
        self.login()
        r = self.client.post(self.base + "download", json={"file_id": int(result["id"])}, headers=self._headers(auth=True))
        if r.status_code in (406, 429) or (r.status_code == 200 and int(r.json().get("remaining", 1)) < 0):
            raise QuotaReached(r.json().get("message", "OpenSubtitles download quota reached") if r.content else "quota")
        r.raise_for_status()
        link = r.json().get("link")
        if not link:
            raise httpx.HTTPError("no download link returned")
        f = self.client.get(link, headers={"User-Agent": USER_AGENT})
        f.raise_for_status()
        return f.content


class Podnapisi:
    name = "podnapisi"
    base = "https://www.podnapisi.net/subtitles"

    def __init__(self) -> None:
        self.client = httpx.Client(timeout=30, follow_redirects=True,
                                   headers={"User-Agent": USER_AGENT, "Accept": "application/json"})

    @property
    def enabled(self) -> bool:
        return bool(config["podnapisi_enabled"])

    def search(self, item: dict, langs: list[str]) -> list[dict]:
        q = video_query(item)
        if not q["title"]:
            return []
        results, seen = [], set()
        for lang in langs:
            params: dict = {"keywords": q["title"], "language": lang}
            if q["season"] is not None and q["episode"] is not None:
                params.update(seasons=q["season"], episodes=q["episode"], movie_type=["tv-series", "mini-series"])
            else:
                params["movie_type"] = "movie"
            if q["year"]:
                params["year"] = q["year"]
            page = 1
            while page <= 3:
                params["page"] = page
                r = self.client.get(self.base + "/search/advanced", params=params)
                r.raise_for_status()
                data = r.json()
                for d in data.get("data", []):
                    pid = d.get("id")
                    if not pid or pid in seen:
                        continue
                    seen.add(pid)
                    releases = (d.get("releases") or []) + (d.get("custom_releases") or [])
                    results.append({
                        "provider": self.name, "id": pid, "lang": norm_lang(d.get("language")),
                        "name": releases[0] if releases else (d.get("movie") or {}).get("title", ""),
                        "downloads": int((d.get("stats") or {}).get("downloads") or 0),
                        "hash_match": False,
                        "hearing_impaired": "hearing_impaired" in (d.get("flags") or []),
                        "score": _release_score(releases, item["path"]) * 5 + 1,
                    })
                if int(data.get("page") or 1) >= int(data.get("all_pages") or 1):
                    break
                page += 1
        return results

    def download(self, result: dict) -> bytes:
        r = self.client.get(f"{self.base}/{result['id']}/download", params={"container": "zip"})
        r.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            names = [n for n in z.namelist() if Path(n).suffix.lower() in SUB_EXT]
            if not names:
                raise ValueError("no subtitle file in the Podnapisi download")
            return z.read(names[0])


def providers() -> list:
    out = []
    o = OpenSubtitlesCom()
    if o.enabled:
        out.append(o)
    p = Podnapisi()
    if p.enabled:
        out.append(p)
    return out


def search_online(item: dict, langs: list[str]) -> tuple[list[dict], list[str]]:
    results, errors = [], []
    provs = providers()
    if not provs:
        errors.append("No subtitle sources enabled. Add an OpenSubtitles API key or turn on Podnapisi in Settings.")
    for p in provs:
        try:
            results += p.search(item, langs)
        except Exception as e:
            log.warning("%s search failed: %s", p.name, e)
            errors.append(f"{p.name}: {e}")
    results.sort(key=lambda r: (r["score"], r["downloads"]), reverse=True)
    return results, errors


def _guess_ext(raw: bytes) -> str:
    head = decode_bytes(raw[:2000]).lstrip()
    if head.startswith("WEBVTT"):
        return ".vtt"
    if head.startswith("[Script Info]"):
        return ".ass"
    return ".srt"


def save_download(item: dict, result: dict, raw: bytes) -> int:
    text = decode_bytes(raw, result["lang"])
    ext = _guess_ext(raw)
    lang = result["lang"] if result["lang"] != "und" else "en"
    data = text.encode("utf-8")
    target = None
    if config["save_subtitles_next_to_video"]:
        video = Path(item["path"])
        cand = video.with_name(f"{video.stem}.{lang}{ext}")
        n = 2
        while cand.exists():
            cand = video.with_name(f"{video.stem}.{lang}.{n}{ext}")
            n += 1
        try:
            cand.write_bytes(data)
            target = cand
        except OSError:
            target = None  # read-only media folder
    if target is None:
        d = data_dir() / "subtitles" / str(item["id"])
        d.mkdir(parents=True, exist_ok=True)
        target = d / f"{lang}.{result['provider']}.{result['id']}{ext}"
        target.write_bytes(data)
    return db.run(
        "INSERT INTO subtitles(item_id,source,lang,label,path,codec,forced,text_based,created) VALUES(?,?,?,?,?,?,?,?,?)",
        (item["id"], result["provider"], lang, result.get("name") or target.name, str(target), ext.lstrip("."), 0, 1, time.time()),
    )


def download_result(item: dict, result: dict) -> int:
    prov = {"opensubtitles": OpenSubtitlesCom, "podnapisi": Podnapisi}[result["provider"]]()
    raw = prov.download(result)
    if not raw.strip():
        raise ValueError("empty subtitle file")
    return save_download(item, result, raw)


def auto_fetch(item: dict, langs: list[str] | None = None, force=False) -> dict:
    """Download the best subtitle for each wanted language the video lacks."""
    langs = langs or config["subtitle_languages"]
    have = {r["lang"] for r in db.q("SELECT lang FROM subtitles WHERE item_id=? AND (forced=0)", (item["id"],))}
    want = [l for l in langs if l not in have]
    if not force:
        recent = {r["lang"] for r in db.q("SELECT lang FROM sub_attempts WHERE item_id=? AND last_attempt>?",
                                           (item["id"], time.time() - 86400 * 3))}
        want = [l for l in want if l not in recent]
    report = {"downloaded": [], "missing": [], "errors": []}
    if not want:
        return report
    results, errors = search_online(item, want)
    report["errors"] += errors
    if errors and not results:
        return report  # sources unreachable: try again later instead of marking as "not found"
    for lang in want:
        ok = False
        for r in [r for r in results if r["lang"] == lang][:3]:
            try:
                download_result(item, r)
                report["downloaded"].append(lang)
                ok = True
                break
            except QuotaReached:
                raise
            except Exception as e:
                report["errors"].append(f"{r['provider']}: {e}")
        if not ok:
            report["missing"].append(lang)
        db.run("INSERT OR REPLACE INTO sub_attempts(item_id,lang,last_attempt,result) VALUES(?,?,?,?)",
               (item["id"], lang, time.time(), "ok" if ok else "not found"))
    return report


class AutoWorker:
    """Background thread that fills in missing subtitles for every video in the libraries."""

    def __init__(self) -> None:
        self.event = threading.Event()
        self.status = {"running": False, "current": None, "done": 0, "queued": 0, "paused_until": 0, "last_error": None}
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        if self.thread is None:
            self.thread = threading.Thread(target=self.loop, daemon=True, name="subtitles")
            self.thread.start()

    def wake(self) -> None:
        self.event.set()

    def pending(self) -> list[dict]:
        langs = config["subtitle_languages"]
        if not langs:
            return []
        return db.q(
            """SELECT i.* FROM items i WHERE i.kind IN ('movie','episode') AND i.subs_scanned=1
                AND EXISTS (SELECT 1 FROM (SELECT value AS l FROM json_each(?)) w
                    WHERE w.l NOT IN (SELECT lang FROM subtitles s WHERE s.item_id=i.id AND s.forced=0)
                    AND w.l NOT IN (SELECT lang FROM sub_attempts a WHERE a.item_id=i.id AND a.last_attempt>?))
                ORDER BY i.added_at DESC""",
            (json.dumps(langs), time.time() - 86400 * 3),
        )

    def loop(self) -> None:
        db.init()
        while True:
            self.event.wait(timeout=1800)
            self.event.clear()
            if not config["auto_download_subtitles"] or not providers():
                continue
            if time.time() < self.status["paused_until"]:
                continue
            items = self.pending()
            self.status.update(running=True, queued=len(items), done=0)
            try:
                for item in items:
                    self.status["current"] = item["title"]
                    try:
                        auto_fetch(item)
                    except QuotaReached as e:
                        self.status.update(paused_until=time.time() + 6 * 3600, last_error=f"Download quota reached: {e}")
                        log.warning("Subtitle download quota reached; pausing 6 hours")
                        break
                    except Exception as e:
                        self.status["last_error"] = str(e)
                        log.warning("auto subtitles failed for %s: %s", item["path"], e)
                    self.status["done"] += 1
                    time.sleep(1)  # be polite to the providers
            finally:
                self.status.update(running=False, current=None)


worker = AutoWorker()

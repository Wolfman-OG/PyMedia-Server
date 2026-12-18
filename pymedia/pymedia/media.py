"""FFmpeg helpers: probing, thumbnails, direct-play decisions, transcoding."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from .config import config, data_dir

VIDEO_EXT = {".mp4", ".m4v", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".mpg", ".mpeg", ".ts", ".m2ts", ".flv", ".3gp", ".ogv", ".divx", ".vob"}
AUDIO_EXT = {".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".wma", ".alac", ".aiff", ".aif", ".ape", ".wv", ".mka"}
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic"}

BROWSER_VIDEO_CONTAINERS = {"mp4", "m4v", "mov", "webm"}
BROWSER_VCODECS = {"h264", "vp8", "vp9", "av1"}
BROWSER_ACODECS = {"aac", "mp3", "opus", "vorbis", "flac", None}
BROWSER_AUDIO_EXT = {".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wav"}

QUALITIES = {"original": None, "1080p": 1080, "720p": 720, "480p": 480}


# On Windows, stop every ffmpeg/ffprobe call from flashing a console window
NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}

_ffmpeg: str | None = None


def ffmpeg_bin() -> str:
    """ffmpeg from PATH (Linux packages), else the copy bundled with the imageio-ffmpeg
    library (used by the Windows and macOS builds)."""
    global _ffmpeg
    if _ffmpeg is None:
        _ffmpeg = shutil.which("ffmpeg") or ""
        if not _ffmpeg:
            try:
                import imageio_ffmpeg
                _ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
            except Exception:
                _ffmpeg = ""
    return _ffmpeg or "ffmpeg"


def ffprobe_bin() -> str | None:
    p = shutil.which("ffprobe")
    if p:
        return p
    # next to ffmpeg?
    f = Path(ffmpeg_bin())
    for name in ("ffprobe.exe" if os.name == "nt" else "ffprobe",):
        if (f.parent / name).exists():
            return str(f.parent / name)
    return None


def have_ffmpeg() -> bool:
    f = ffmpeg_bin()
    return bool(shutil.which(f) or Path(f).exists())


def probe(path: str) -> dict:
    """Return duration, codecs, size and the subtitle streams of a media file."""
    fp = ffprobe_bin()
    if not fp:
        return probe_with_ffmpeg(path)
    try:
        out = subprocess.run(
            [fp, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
            capture_output=True, timeout=60, check=False, **NO_WINDOW,
        ).stdout
        data = json.loads(out or b"{}")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}
    fmt = data.get("format", {})
    info: dict = {
        "duration": float(fmt.get("duration") or 0) or None,
        "container": (fmt.get("format_name") or "").split(",")[0],
        "vcodec": None, "acodec": None, "width": None, "height": None,
        "subtitle_streams": [], "tags": fmt.get("tags", {}),
    }
    names = fmt.get("format_name") or ""
    ext = Path(path).suffix.lower().lstrip(".")
    if ext in ("mp4", "m4v", "mov") and "mp4" in names:
        info["container"] = ext
    elif "webm" in names and ext == "webm":
        info["container"] = "webm"
    elif "matroska" in names:
        info["container"] = "mkv"
    sub_no = 0
    for s in data.get("streams", []):
        t = s.get("codec_type")
        if t == "video" and info["vcodec"] is None and not s.get("disposition", {}).get("attached_pic"):
            info["vcodec"] = s.get("codec_name")
            info["width"], info["height"] = s.get("width"), s.get("height")
        elif t == "audio" and info["acodec"] is None:
            info["acodec"] = s.get("codec_name")
        elif t == "subtitle":
            tags = s.get("tags", {})
            info["subtitle_streams"].append({
                "index": sub_no,
                "codec": s.get("codec_name"),
                "lang": (tags.get("language") or "und").lower(),
                "title": tags.get("title") or "",
                "forced": bool(s.get("disposition", {}).get("forced")),
            })
            sub_no += 1
    return info


_STREAM = re.compile(r"^\s*Stream #\d+:(\d+)(?:\[[^\]]*\])?(?:\((\w+)\))?: (Video|Audio|Subtitle|Data|Attachment): (\w+)(.*)$")


def probe_with_ffmpeg(path: str) -> dict:
    """The same information as probe(), read from `ffmpeg -i` (for systems without ffprobe)."""
    try:
        err = subprocess.run([ffmpeg_bin(), "-hide_banner", "-nostdin", "-i", path], capture_output=True,
                             timeout=60, check=False, **NO_WINDOW).stderr.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        return {}
    info: dict = {"duration": None, "container": "", "vcodec": None, "acodec": None, "width": None,
                  "height": None, "subtitle_streams": [], "tags": {}}
    m = re.search(r"Input #0, ([^,\s]+)", err)
    if m:
        names = m.group(1)
        ext = Path(path).suffix.lower().lstrip(".")
        info["container"] = names
        if names in ("mov", "mp4", "m4a", "3gp", "3g2", "mj2") and ext in ("mp4", "m4v", "mov"):
            info["container"] = ext
        elif names == "matroska":
            info["container"] = "webm" if ext == "webm" else "mkv"
    m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if m:
        info["duration"] = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) or None
    lines = err.splitlines()
    sub_no = 0
    for i, line in enumerate(lines):
        m = _STREAM.match(line)
        if not m:
            continue
        _, lang, kind, codec, rest = m.groups()
        if kind == "Video" and info["vcodec"] is None and "attached pic" not in rest:
            info["vcodec"] = codec
            d = re.search(r", (\d{2,5})x(\d{2,5})", rest)
            if d:
                info["width"], info["height"] = int(d.group(1)), int(d.group(2))
        elif kind == "Audio" and info["acodec"] is None:
            info["acodec"] = codec
        elif kind == "Subtitle":
            title = ""
            for meta in lines[i + 1:i + 8]:  # the stream's own "Metadata:" block follows it
                if _STREAM.match(meta) or not meta.startswith("      "):
                    break
                t = re.match(r"\s+title\s*: (.*)$", meta)
                if t:
                    title = t.group(1).strip()
            info["subtitle_streams"].append({"index": sub_no, "codec": codec, "lang": (lang or "und").lower(),
                                             "title": title, "forced": "(forced)" in rest})
            sub_no += 1
    return info


def can_direct_play_video(item: dict) -> bool:
    return (
        (item.get("container") or "") in BROWSER_VIDEO_CONTAINERS
        and (item.get("vcodec") or "") in BROWSER_VCODECS
        and item.get("acodec") in BROWSER_ACODECS
    )


def can_direct_play_audio(item: dict) -> bool:
    return Path(item["path"]).suffix.lower() in BROWSER_AUDIO_EXT and item.get("acodec") not in ("alac",)


def cache_file(key: str, ext: str) -> Path:
    h = hashlib.sha1(key.encode()).hexdigest()
    d = data_dir() / "cache" / h[:2]
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{h}{ext}"


def video_thumbnail(path: str, duration: float | None) -> Path | None:
    out = cache_file("thumb:" + path, ".jpg")
    if out.exists() and out.stat().st_size > 0:
        return out
    at = max(1.0, (duration or 60) * 0.1)
    for t in (at, 1.0, 0.0):
        subprocess.run(
            [ffmpeg_bin(), "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", path, "-frames:v", "1",
             "-vf", "scale=480:-2", "-q:v", "4", str(out)],
            capture_output=True, timeout=60, check=False, **NO_WINDOW,
        )
        if out.exists() and out.stat().st_size > 0:
            return out
    return None


def video_frame(path: str, at: float) -> Path | None:
    """A full-size still from the video (for choosing as a poster)."""
    out = cache_file(f"frame{int(at)}:" + path, ".jpg")
    if out.exists() and out.stat().st_size > 0:
        return out
    subprocess.run([ffmpeg_bin(), "-y", "-v", "error", "-ss", f"{max(0, at):.1f}", "-i", path, "-frames:v", "1",
                    "-vf", "scale='min(1280,iw)':-2", "-q:v", "3", str(out)], capture_output=True, timeout=60, check=False, **NO_WINDOW)
    return out if out.exists() and out.stat().st_size > 0 else None


def image_thumbnail(path: str, size: int = 400) -> Path | None:
    out = cache_file(f"img{size}:" + path, ".jpg")
    if out.exists() and out.stat().st_size > 0:
        return out
    try:
        from PIL import Image, ImageOps
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im)
            im.thumbnail((size, size))
            im.convert("RGB").save(out, "JPEG", quality=82)
        return out
    except Exception:
        # formats Pillow can't open (e.g. HEIC) -> ffmpeg
        subprocess.run([ffmpeg_bin(), "-y", "-v", "error", "-i", path, "-vf", f"scale='min({size},iw)':-2",
                        "-frames:v", "1", str(out)], capture_output=True, timeout=60, check=False, **NO_WINDOW)
        return out if out.exists() and out.stat().st_size > 0 else None


def video_transcode_cmd(item: dict, start: float, quality: str, audio_index: int = 0) -> list[str]:
    """Fragmented MP4 (H.264 + AAC) on stdout, starting at `start` seconds."""
    height = QUALITIES.get(quality)
    src_h = item.get("height") or 0
    copy_video = (item.get("vcodec") == "h264" and (height is None or (src_h and src_h <= height)))
    hw = config["hwaccel"]
    cmd = [ffmpeg_bin(), "-hide_banner", "-v", "error", "-nostdin"]
    if hw == "vaapi" and not copy_video:
        cmd += ["-vaapi_device", config["vaapi_device"]]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", item["path"], "-map", "0:v:0", "-map", f"0:a:{audio_index}?", "-sn", "-dn"]
    if copy_video:
        cmd += ["-c:v", "copy"]
    else:
        h = height or 0
        if hw == "vaapi":
            scale = f",scale_vaapi=w=-2:h={h}" if h and src_h > h else ""
            cmd += ["-vf", f"format=nv12,hwupload{scale}", "-c:v", "h264_vaapi", "-qp", "24"]
        else:
            vf = f"scale=-2:'min({h},ih)'" if h else "scale=trunc(iw/2)*2:trunc(ih/2)*2"
            cmd += ["-vf", vf + ",format=yuv420p"]
            if hw == "nvenc":
                cmd += ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23"]
            elif hw == "qsv":
                cmd += ["-c:v", "h264_qsv", "-global_quality", "23"]
            else:
                cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-tune", "zerolatency"]
        cmd += ["-g", "48"]
    cmd += ["-c:a", "aac", "-ac", "2", "-b:a", "192k",
            "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1"]
    return cmd


def audio_transcode_cmd(item: dict, start: float) -> list[str]:
    cmd = [ffmpeg_bin(), "-hide_banner", "-v", "error", "-nostdin"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    return cmd + ["-i", item["path"], "-map", "0:a:0", "-c:a", "libmp3lame", "-b:a", "256k", "-f", "mp3", "pipe:1"]


def extract_cover(path: str) -> Path | None:
    """Album art embedded in an audio file."""
    out = cache_file("cover:" + path, ".jpg")
    if out.exists() and out.stat().st_size > 0:
        return out
    subprocess.run([ffmpeg_bin(), "-y", "-v", "error", "-i", path, "-an", "-map", "0:v:0?", "-frames:v", "1",
                    "-vf", "scale='min(600,iw)':-2", str(out)], capture_output=True, timeout=60, check=False, **NO_WINDOW)
    return out if out.exists() and out.stat().st_size > 0 else None

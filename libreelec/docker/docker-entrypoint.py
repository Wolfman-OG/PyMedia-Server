#!/usr/bin/env python3
"""Container start-up: copy settings given as environment variables into config.json, then run the server.

Environment variables (all optional; a variable that is set wins over the saved value every time the
container starts, so remove it from your `docker run` command if you want to change the setting in the app):

  PYMEDIA_PORT                 web / API port                              (default 8420)
  PYMEDIA_HWACCEL              none | vaapi                                (default none)
  PYMEDIA_VAAPI_DEVICE         /dev/dri/renderD128
  PYMEDIA_TMDB_API_KEY         TMDB key for posters
  PYMEDIA_SUBTITLE_LANGUAGES   comma separated, e.g. en,es
  PYMEDIA_OPENSUBTITLES_API_KEY / PYMEDIA_OPENSUBTITLES_USERNAME / PYMEDIA_OPENSUBTITLES_PASSWORD
  PYMEDIA_DLNA_NAME            name shown on TVs and in Kodi's UPnP list
  PYMEDIA_DLNA_ENABLED         true | false
  PYMEDIA_RESCAN_MINUTES       0 = off
  TZ                           time zone, e.g. America/Jamaica
"""
import json
import os
import sys
from pathlib import Path

MAP = {
    "PYMEDIA_HWACCEL": ("hwaccel", str),
    "PYMEDIA_VAAPI_DEVICE": ("vaapi_device", str),
    "PYMEDIA_TMDB_API_KEY": ("tmdb_api_key", str),
    "PYMEDIA_SUBTITLE_LANGUAGES": ("subtitle_languages", lambda v: [x.strip().lower() for x in v.split(",") if x.strip()]),
    "PYMEDIA_OPENSUBTITLES_API_KEY": ("opensubtitles_api_key", str),
    "PYMEDIA_OPENSUBTITLES_USERNAME": ("opensubtitles_username", str),
    "PYMEDIA_OPENSUBTITLES_PASSWORD": ("opensubtitles_password", str),
    "PYMEDIA_DLNA_NAME": ("dlna_name", str),
    "PYMEDIA_DLNA_ENABLED": ("dlna_enabled", lambda v: v.strip().lower() in ("1", "true", "yes", "on")),
    "PYMEDIA_RESCAN_MINUTES": ("rescan_interval_minutes", int),
}


def seed_config() -> None:
    data = Path(os.environ.get("PYMEDIA_DATA", "/data"))
    data.mkdir(parents=True, exist_ok=True)
    path = data / "config.json"
    values = {}
    if path.exists():
        try:
            values = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            print("warning: config.json unreadable, starting from defaults", file=sys.stderr)
    changed = False
    for env, (key, conv) in MAP.items():
        raw = os.environ.get(env)
        if raw is None or raw == "":
            continue
        try:
            val = conv(raw)
        except ValueError:
            print(f"warning: ignoring invalid {env}={raw!r}", file=sys.stderr)
            continue
        if values.get(key) != val:
            values[key] = val
            changed = True
    values["host"] = "0.0.0.0"  # inside a container the server must listen on every interface
    if changed or not path.exists():
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(values, indent=2), "utf-8")
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def main() -> None:
    seed_config()
    os.chdir("/opt/pymedia")
    os.execv(sys.executable, [sys.executable, "/opt/pymedia/run.py", *sys.argv[1:]])


if __name__ == "__main__":
    main()

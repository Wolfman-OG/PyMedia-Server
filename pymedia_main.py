#!/usr/bin/env python3
"""Single entry point used by the packaged Windows and macOS apps (PyInstaller):

    PyMedia                      -> the desktop app
    PyMedia --server [--log-file] -> the media server (started at sign-in, and by the app if it isn't running)
    PyMedia --self-test FILE     -> checks the packaged app works (used by the GitHub build); writes JSON to FILE
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "desktop"))


def self_test(out_file: str) -> int:
    """Start Qt without a screen, find ffmpeg, make a small MKV with it, read it back the way the
    server does, and open it with the desktop app's player engine."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    r: dict = {"platform": sys.platform, "ok": False}
    try:
        import subprocess
        import time

        from PySide6.QtCore import QUrl
        from PySide6.QtWidgets import QApplication

        import pymedia_desktop
        import importlib

        from pymedia import media
        importlib.import_module("pymedia.server")  # the whole server must import

        app = QApplication([])
        r["engine"] = pymedia_desktop.engine_kind()
        r["ffmpeg"] = media.ffmpeg_bin()
        r["ffmpeg_ok"] = media.have_ffmpeg()
        sample = os.path.join(tempfile.mkdtemp(), "sample.mkv")
        subprocess.run([media.ffmpeg_bin(), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10",
                        "-f", "lavfi", "-i", "sine", "-t", "3", "-c:v", "mpeg4", "-c:a", "aac", sample],
                       check=True, capture_output=True, **media.NO_WINDOW)
        info = media.probe(sample)
        r["probe"] = {k: info.get(k) for k in ("container", "vcodec", "acodec", "width", "height", "duration")}
        from PySide6.QtMultimedia import QMediaPlayer
        p = QMediaPlayer()
        p.setSource(QUrl.fromLocalFile(sample))
        end = time.time() + 15
        while time.time() < end and p.mediaStatus() not in (QMediaPlayer.LoadedMedia, QMediaPlayer.InvalidMedia):
            app.processEvents()
            time.sleep(0.05)
        r["player_status"] = str(p.mediaStatus())
        r["player_duration_ms"] = p.duration()
        r["ok"] = bool(r["ffmpeg_ok"] and info.get("vcodec") == "mpeg4" and p.mediaStatus() == QMediaPlayer.LoadedMedia)
    except Exception as e:  # report, don't crash
        import traceback
        r["error"] = traceback.format_exc()
        r["error_short"] = repr(e)
    with open(out_file, "w") as f:
        json.dump(r, f, indent=2)
    return 0 if r["ok"] else 1


def main() -> None:
    if "--self-test" in sys.argv:
        i = sys.argv.index("--self-test")
        out = sys.argv[i + 1] if len(sys.argv) > i + 1 else "pymedia-self-test.json"
        sys.exit(self_test(out))
    if "--server" in sys.argv:
        sys.argv.remove("--server")
        import run
        run.main()
    else:
        import pymedia_desktop
        pymedia_desktop.main()


if __name__ == "__main__":
    main()

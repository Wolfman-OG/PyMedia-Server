"""Background service: reports what you watch back to PyMedia (resume points, watched marks)."""
import json
import os
import time

import xbmc
import xbmcgui

from resources.lib import kodi_util as ku
from resources.lib.api import PyMediaError


def _clean_old_subtitles(max_age_days=14):
    folder = os.path.join(ku.profile_dir(), "subs")
    if not os.path.isdir(folder):
        return
    cutoff = time.time() - max_age_days * 86400
    for name in os.listdir(folder):
        p = os.path.join(folder, name)
        try:
            if os.path.getmtime(p) < cutoff:
                os.remove(p)
        except OSError:
            pass


class Tracker(xbmc.Player):
    def __init__(self):
        super().__init__()
        self.current = None      # {"id": int, "total": float}
        self.last_pos = 0.0
        self.api = None

    def _api(self):
        if self.api is None:
            self.api = ku.make_api()
        return self.api

    def _send(self, position, total, watched=False):
        if not ku.addon().getSettingBool("sync_progress") or not self.current:
            return
        try:
            if watched:
                self._api().progress(self.current["id"], total or position, total or position)
            else:
                self._api().progress(self.current["id"], position, total)
        except PyMediaError as e:
            ku.log(f"could not save progress: {e}", xbmc.LOGWARNING)
            self.api = None  # re-read settings next time

    # ---- Kodi callbacks
    def onAVStarted(self):
        win = xbmcgui.Window(10000)
        raw = win.getProperty(ku.PLAY_PROP)
        self.current = None
        if not raw:
            return
        win.clearProperty(ku.PLAY_PROP)
        try:
            info = json.loads(raw)
            if time.time() - float(info.get("t", 0)) > 120:   # stale: something else is playing
                return
            self.current = {"id": int(info["id"]), "total": float(self.getTotalTime() or 0)}
            self.last_pos = float(self.getTime() or 0)
        except (ValueError, TypeError, RuntimeError):
            self.current = None

    def tick(self):
        if self.current and self.isPlaying():
            try:
                self.last_pos = float(self.getTime())
                self._send(self.last_pos, self.current["total"])
            except RuntimeError:
                pass

    def onPlayBackStopped(self):
        if self.current:
            self._send(self.last_pos, self.current["total"])
            self.current = None

    def onPlayBackEnded(self):
        if self.current:
            self._send(self.current["total"], self.current["total"], watched=True)
            self.current = None
            xbmc.executebuiltin("Container.Refresh")


def main():
    _clean_old_subtitles()
    monitor = xbmc.Monitor()
    tracker = Tracker()
    while not monitor.waitForAbort(10):
        tracker.tick()


if __name__ == "__main__":
    main()

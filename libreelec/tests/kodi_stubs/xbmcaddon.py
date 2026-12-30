import os
import re

SETTINGS = {"server_url": "http://127.0.0.1:8466", "username": "admin", "password": "secret123",
            "sync_progress": True, "resume_ask": False, "external_subs": True, "photo_size": 2560}
PO = os.path.join(os.path.dirname(__file__), "..", "..", "kodi-addon", "plugin.video.pymedia", "resources",
                  "language", "resource.language.en_gb", "strings.po")


def _strings():
    out, cur = {}, None
    for line in open(PO, encoding="utf-8"):
        m = re.match(r'msgctxt "#(\d+)"', line)
        if m:
            cur = int(m.group(1))
        m = re.match(r'msgid "(.*)"', line)
        if m and cur:
            out[cur] = m.group(1).replace("[CR]", "\n")
            cur = None
    return out


STRINGS = _strings()


class Addon:
    def __init__(self, addon_id=None):
        pass

    def getSetting(self, k):
        return str(SETTINGS.get(k, ""))

    def getSettingBool(self, k):
        return bool(SETTINGS.get(k))

    def getSettingInt(self, k):
        return int(SETTINGS.get(k) or 0)

    def getLocalizedString(self, i):
        return STRINGS.get(i, f"#{i}")

    def getAddonInfo(self, k):
        return "profile" if k == "profile" else ""

    def openSettings(self):
        SETTINGS["_opened"] = True

"""Minimal stand-in for Kodi's xbmc module, just enough to run the add-on in tests."""
LOGDEBUG, LOGINFO, LOGWARNING, LOGERROR = 0, 1, 2, 3
PLAYLIST_MUSIC, PLAYLIST_VIDEO = 0, 1
LOG, BUILTINS = [], []


def log(msg, level=LOGINFO):
    LOG.append((level, msg))


def executebuiltin(cmd, wait=False):
    BUILTINS.append(cmd)


class Actor:
    def __init__(self, name="", role="", order=0, thumbnail=""):
        self.name, self.role, self.order = name, role, order


class Keyboard:
    TEXT = ""

    def __init__(self, default="", heading=""):
        pass

    def doModal(self):
        pass

    def isConfirmed(self):
        return bool(Keyboard.TEXT)

    def getText(self):
        return Keyboard.TEXT


class PlayList:
    LISTS = {}

    def __init__(self, kind):
        self.kind = kind
        self.items = PlayList.LISTS.setdefault(kind, [])

    def clear(self):
        self.items.clear()

    def add(self, url, listitem=None):
        self.items.append((url, listitem))


class Player:
    PLAYED = []
    POS, TOTAL, PLAYING = 0.0, 0.0, False

    def play(self, item=None, *a, **k):
        Player.PLAYED.append(item)

    def isPlaying(self):
        return Player.PLAYING

    def getTime(self):
        return Player.POS

    def getTotalTime(self):
        return Player.TOTAL


class Monitor:
    def waitForAbort(self, t=0):
        return True

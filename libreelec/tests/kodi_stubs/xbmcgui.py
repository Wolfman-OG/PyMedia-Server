NOTIFICATION_INFO = "info"
DIALOGS = []


class _InfoTag:
    """Records every setX call made on a Kodi 20+ info tag."""
    def __init__(self):
        self.data = {}

    def __getattr__(self, name):
        if name.startswith("set"):
            return lambda *a: self.data.__setitem__(name[3:], a[0] if len(a) == 1 else a)
        raise AttributeError(name)


class ListItem:
    # Flip to False to exercise the Kodi 19 code path (no getVideoInfoTag)
    MODERN = True

    def __init__(self, label="", label2="", path=""):
        self._label, self.path = label, path
        self.props, self.art, self.info, self.subs, self.ctx = {}, {}, {}, [], []
        self.vtag, self.mtag = _InfoTag(), _InfoTag()
        self.content_lookup = True

    def getLabel(self):
        return self._label

    def setLabel(self, v):
        self._label = v

    def setLabel2(self, v):
        pass

    def setProperty(self, k, v):
        self.props[k] = v

    def setArt(self, d):
        self.art.update(d)

    def setInfo(self, kind, d):
        self.info.setdefault(kind, {}).update(d)

    def setCast(self, c):
        self.info["cast"] = c

    def setSubtitles(self, s):
        self.subs = list(s)

    def setContentLookup(self, v):
        self.content_lookup = v

    def addContextMenuItems(self, items):
        self.ctx = items

    def getVideoInfoTag(self):
        if not ListItem.MODERN:
            raise AttributeError("getVideoInfoTag")
        return self.vtag

    def getMusicInfoTag(self):
        if not ListItem.MODERN:
            raise AttributeError("getMusicInfoTag")
        return self.mtag


class Dialog:
    ANSWERS = {"yesno": True, "contextmenu": 0}

    def ok(self, h, m):
        DIALOGS.append(("ok", m))

    def yesno(self, h, m, *a, **k):
        DIALOGS.append(("yesno", m))
        return Dialog.ANSWERS["yesno"]

    def notification(self, h, m, *a, **k):
        DIALOGS.append(("notify", m))

    def contextmenu(self, items):
        DIALOGS.append(("contextmenu", items))
        return Dialog.ANSWERS["contextmenu"]


class Window:
    PROPS = {}

    def __init__(self, wid):
        pass

    def getProperty(self, k):
        return Window.PROPS.get(k, "")

    def setProperty(self, k, v):
        Window.PROPS[k] = v

    def clearProperty(self, k):
        Window.PROPS.pop(k, None)

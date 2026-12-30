import os
import tempfile

ROOT = os.path.join(tempfile.gettempdir(), "kodi-stub-profile")


def translatePath(p):
    return ROOT if "profile" in p else p

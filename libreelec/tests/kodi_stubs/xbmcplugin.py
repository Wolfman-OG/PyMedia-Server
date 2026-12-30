SORT_METHOD_UNSORTED, SORT_METHOD_LABEL_IGNORE_THE = 0, 1
STATE = {"items": [], "content": None, "ended": None, "resolved": None}


def reset():
    STATE.update(items=[], content=None, ended=None, resolved=None)


def addDirectoryItem(handle, url, listitem, isFolder=False, totalItems=0):
    STATE["items"].append((url, listitem, isFolder))
    return True


def setContent(handle, content):
    STATE["content"] = content


def addSortMethod(handle, m):
    pass


def endOfDirectory(handle, succeeded=True, updateListing=False, cacheToDisc=True):
    STATE["ended"] = succeeded


def setResolvedUrl(handle, succeeded, listitem):
    STATE["resolved"] = (succeeded, listitem)

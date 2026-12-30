"""Small PyMedia API client (standard library only, so the add-on needs nothing installed)."""
import json
import os
import urllib.error
import urllib.parse
import urllib.request


class PyMediaError(Exception):
    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


class Api:
    def __init__(self, base_url, username, password, token_file=None, timeout=20):
        self.base = (base_url or "").strip().rstrip("/")
        if self.base and "://" not in self.base:
            self.base = "http://" + self.base
        self.username = username or ""
        self.password = password or ""
        self.token_file = token_file
        self.timeout = timeout
        self.token = self._load_token()

    # ---------------------------------------------------------------- token cache
    def _key(self):
        return f"{self.base}|{self.username}"

    def _load_token(self):
        try:
            with open(self.token_file, encoding="utf-8") as f:
                data = json.load(f)
            return data.get("token") if data.get("key") == self._key() else None
        except (OSError, ValueError, TypeError):
            return None

    def _save_token(self):
        if not self.token_file:
            return
        try:
            os.makedirs(os.path.dirname(self.token_file), exist_ok=True)
            with open(self.token_file, "w", encoding="utf-8") as f:
                json.dump({"key": self._key(), "token": self.token}, f)
            os.chmod(self.token_file, 0o600)
        except OSError:
            pass

    # ---------------------------------------------------------------- HTTP
    def _open(self, method, path, params=None, body=None, auth=True):
        if not self.base:
            raise PyMediaError("No server address set")
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if auth and self.token:
            headers["Authorization"] = "Bearer " + self.token
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = json.loads(e.read().decode("utf-8", "replace")).get("detail", "")
            except Exception:
                pass
            raise PyMediaError(str(detail) or f"HTTP {e.code}", e.code)
        except (urllib.error.URLError, OSError) as e:
            raise PyMediaError(str(getattr(e, "reason", e)))
        return json.loads(raw.decode("utf-8")) if raw else {}

    def request(self, method, path, params=None, body=None):
        """Signs in on demand; one automatic retry when the saved token has expired."""
        if not self.token:
            self.login()
        try:
            return self._open(method, path, params, body)
        except PyMediaError as e:
            if e.status != 401:
                raise
            self.token = None
            self.login()
            return self._open(method, path, params, body)

    def get(self, path, **params):
        return self.request("GET", path, params)

    def post(self, path, body=None):
        return self.request("POST", path, body=body or {})

    # ---------------------------------------------------------------- auth
    def status(self):
        return self._open("GET", "/api/status", auth=False)

    def login(self):
        if not self.username:
            raise PyMediaError("No username set", 401)
        r = self._open("POST", "/api/auth/login", body={"username": self.username, "password": self.password}, auth=False)
        self.token = r["token"]
        self._save_token()
        return r["user"]

    def setup_admin(self):
        r = self._open("POST", "/api/auth/setup", body={"username": self.username, "password": self.password}, auth=False)
        self.token = r["token"]
        self._save_token()
        return r["user"]

    # ---------------------------------------------------------------- data
    def home(self):
        return self.get("/api/home")

    def libraries(self):
        return self.get("/api/libraries")

    def library_items(self, lid):
        return self.get(f"/api/libraries/{int(lid)}/items")

    def show(self, sid):
        return self.get(f"/api/shows/{int(sid)}")

    def album(self, aid):
        return self.get(f"/api/albums/{int(aid)}")

    def item(self, item_id):
        return self.get(f"/api/items/{int(item_id)}")

    def search(self, q):
        return self.get("/api/search", q=q)

    def progress(self, item_id, position, duration):
        return self.post("/api/progress", {"item_id": int(item_id), "position": float(position), "duration": float(duration or 0)})

    def set_watched(self, item_id, watched):
        return self.post(f"/api/items/{int(item_id)}/watched", {"watched": bool(watched)})

    # ---------------------------------------------------------------- URLs handed to Kodi (token in the query string)
    def url(self, path, **params):
        params["token"] = self.token or ""
        return self.base + path + "?" + urllib.parse.urlencode(params)

    def file_url(self, item_id):
        return self.url(f"/api/items/{int(item_id)}/file")

    def poster(self, item_id):
        return self.url(f"/api/items/{int(item_id)}/poster")

    def backdrop(self, item_id):
        return self.url(f"/api/items/{int(item_id)}/backdrop")

    def show_poster(self, sid):
        return self.url(f"/api/shows/{int(sid)}/poster")

    def show_backdrop(self, sid):
        return self.url(f"/api/shows/{int(sid)}/backdrop")

    def season_poster(self, sid, n):
        return self.url(f"/api/shows/{int(sid)}/seasons/{int(n)}/poster")

    def album_cover(self, aid):
        return self.url(f"/api/albums/{int(aid)}/cover")

    def photo_url(self, item_id, size):
        return self.url(f"/api/items/{int(item_id)}/image", size=int(size))

    def download_subtitle(self, sid):
        """Original subtitle file (srt/ass/...). Returns (bytes, suggested file name)."""
        if not self.token:
            self.login()
        req = urllib.request.Request(self.base + f"/api/subtitles/{int(sid)}/raw",
                                     headers={"Authorization": "Bearer " + self.token})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                disp = r.headers.get("Content-Disposition", "")
                data = r.read()
        except (urllib.error.URLError, OSError) as e:
            raise PyMediaError(str(getattr(e, "reason", e)))
        name = ""
        if 'filename="' in disp:
            name = disp.split('filename="', 1)[1].split('"', 1)[0]
        return data, os.path.basename(name)

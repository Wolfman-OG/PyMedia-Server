# PyMedia Developer Guide

This guide explains how PyMedia's code is organised and what each Python file does, so you can find your way around and change it safely. For installing and using PyMedia, see `README.md`.

---

## 1. The big picture

PyMedia has three parts that talk to each other:

```
 ┌────────────────────┐        ┌────────────────────┐
 │  Web browser       │        │  Desktop app       │
 │  (static/app.js)   │        │  (PySide6 + mpv)   │
 └─────────┬──────────┘        └─────────┬──────────┘
           │   HTTP + JSON  (/api/...)   │
           └──────────────┬──────────────┘
                          ▼
              ┌───────────────────────┐
              │  Server  (FastAPI)    │  server.py
              │  auth · libraries ·   │
              │  streaming · subtitles│
              └───┬─────────┬─────────┘
                  │         │
     ┌────────────┘         └─────────────┐
     ▼                                    ▼
 SQLite database                  Your media files
 (db.py, pymedia.db)              read by scanner.py,
                                  played/converted by media.py (FFmpeg)
```

- The **server** is the only part that touches the database and your media files. It runs in the background (the `pymedia@USER` service).
- The **web interface** and the **desktop app** are both *clients*. They never read files directly: they ask the server for lists, artwork and video streams over HTTP.
- Because both clients use the same API, a feature added to the server can be used by both.

---

## 2. Folder road map

```
pymedia/                      ← project root
├── run.py                    Starts the server
├── pymedia_main.py           Entry point of the packaged Windows/Mac app (desktop, --server, --self-test)
├── requirements.txt          Python libraries needed
├── README.md                 User guide
├── DEVELOPER_GUIDE.md        This file
│
├── pymedia/                  The server (a Python package)
│   ├── __init__.py           Version number
│   ├── config.py             Settings (config.json)
│   ├── db.py                 SQLite database and tables
│   ├── auth.py               Users, passwords, sign-in tokens
│   ├── scanner.py            Finds media files and reads their details
│   ├── metadata.py           Posters and info (TMDB, TVmaze, iTunes, local files)
│   ├── media.py              FFmpeg: probing, thumbnails, conversion
│   ├── subtitles.py          Local, embedded and online subtitles
│   ├── server.py             All web API endpoints
│   ├── dlna.py               DLNA/UPnP sharing with TVs and apps
│   └── static/               The web interface
│       ├── index.html        Page skeleton (player, music bar, dialogs)
│       ├── style.css         Look and layout
│       ├── app.js            All browser-side logic
│       └── icon.svg          App icon
│
├── desktop/
│   └── pymedia_desktop.py    The whole desktop app
│
├── .github/workflows/build.yml   GitHub build of the Windows, macOS and Linux packages
├── packaging/                Packaging files
│   ├── pymedia.spec          PyInstaller recipe (Windows/macOS app)
│   ├── windows/pymedia.iss   Inno Setup script (Windows installer)
│   ├── macos/make_dmg.sh     Signs the Mac app and makes the .dmg
│   ├── icons/                pymedia.ico / .icns / .png (remake: python tools/make_icons.py)
│   ├── pymedia               Launcher for the desktop app (/usr/bin/pymedia)
│   ├── pymedia-server        Runs the server in a terminal
│   ├── pymedia-open-web      Opens the web interface in a browser
│   ├── pymedia@.service      systemd service (starts the server at boot)
│   ├── *.desktop             Menu entries
│   └── debian/               control, postinst, prerm, postrm
│
└── tools/
    └── build_deb.sh          Builds pymedia_<version>_all.deb
```

**Where your data lives (not in the project):** `~/.local/share/pymedia/`

| File / folder | Contents |
|---|---|
| `config.json` | Settings saved from the Settings page |
| `pymedia.db` | The database (libraries, items, users, progress, subtitles) |
| `cache/` | Thumbnails, downloaded posters, converted subtitles |
| `artwork/` | Posters you uploaded or chose from video frames |
| `subtitles/` | Downloaded subtitles, when they can't be saved next to the video |

Set the environment variable `PYMEDIA_DATA=/some/folder` to use a different data folder (handy for testing without touching your real library).

---

## 3. How a typical action flows

**Adding a library and scanning**

1. Settings page → `POST /api/libraries` (`server.add_library`)
2. The library is saved in the `libraries` table, then `scanner.scan([id])` starts a background thread.
3. `scanner.scan_library` walks the folders and calls `index_file` for each new or changed file, which reads details with `media.probe` (FFmpeg), mutagen (music tags) or Pillow (photo dates).
4. After scanning: `metadata.enrich_library` (posters and info), then `subtitles.index_local_for_library` (subtitle files and tracks), then `subtitles.worker.wake()` starts downloading missing subtitles.

**Pressing Play in the browser**

1. `app.js` → `GET /api/items/{id}` returns the item, including `direct_play` and the subtitle list.
2. If `direct_play` is true, the video tag loads `/api/items/{id}/file` (the original file, with seeking via HTTP Range requests).
3. Otherwise it loads `/api/items/{id}/stream?start=…&quality=…`, which runs FFmpeg (`media.video_transcode_cmd`) and pipes the converted video to the browser.
4. Every 10 seconds `app.js` sends `POST /api/progress`, which stores the resume point.

**Pressing Play in the desktop app**

mpv plays `/api/items/{id}/file` directly (mpv understands every format, so no conversion), then adds the server's subtitle files with mpv's `sub-add` command.

---

## 4. The server files, one by one

### `run.py`
Starts the server. It reads the host and port from the settings (or `--host` / `--port` on the command line) and launches uvicorn with `pymedia.server:app`. This is what the systemd service runs.

### `pymedia/__init__.py`
Contains only `__version__`. **Change the version here**; the .deb build script reads it from this file.

### `pymedia/config.py` — settings
- `DEFAULTS`: every setting PyMedia knows about, with its default value. **A setting must be listed here or it is ignored.**
- `data_dir()`: works out the data folder (`PYMEDIA_DATA`, or `~/.local/share/pymedia`) and creates it.
- `Config`: loads `config.json`, merges it over the defaults, and saves changes.
  - `config["key"]` reads a setting.
  - `update(dict)` validates and saves changes (for example it turns `"en, es"` into `["en", "es"]`).
  - `public()` returns the settings with the OpenSubtitles password hidden as `********`, for sending to the browser.
- `config` at the bottom is the single shared instance that every other file imports.

### `pymedia/db.py` — database
- `SCHEMA`: the SQL that creates all tables. The main ones:

| Table | One row per |
|---|---|
| `users`, `sessions` | account / signed-in device (token) |
| `libraries` | library (name, type, folders as JSON) |
| `items` | media file: movie, episode, track or photo |
| `shows`, `albums` | TV show / music album (items point to them) |
| `seasons` | a show's season: name, summary, year, poster |
| `app_meta` | one-time upgrade steps that have been done |
| `progress` | user + item: resume position, watched |
| `subtitles` | subtitle available for a video |
| `sub_attempts` | when each language was last searched online |

- `connect()`: one SQLite connection per thread (the server uses several threads).
- `init()`: creates the tables if they don't exist.
- Helpers used everywhere:
  - `q(sql, args)` → list of rows as dicts
  - `q1(sql, args)` → one row or `None`
  - `run(sql, args)` → executes and commits, returns the new row id
  - `tx()` → `with db.tx() as c:` groups several statements into one transaction

- `MIGRATIONS`: columns added after version 2.0 (genres, cast, chosen-artwork locks, match ids …). `init()` adds any that an existing database is missing, so upgrades keep your data.

> **Adding a column:** add it to `MIGRATIONS` (not only to `SCHEMA`), because `CREATE TABLE IF NOT EXISTS` doesn't change tables that already exist.

### `pymedia/auth.py` — users and sign-in
- `hash_password` / `check_password`: PBKDF2-SHA256 with a random salt; passwords are never stored in plain text.
- `create_user`, `login`: login creates a random token saved in `sessions`.
- `token_from_request`: accepts the token from an `Authorization: Bearer …` header **or** a `?token=` in the URL. The URL form is needed because `<video>` tags and mpv can't send headers.
- `current_user` and `admin_user`: FastAPI *dependencies*. Adding `user=Depends(current_user)` to an endpoint makes it require sign-in; `Depends(admin_user)` makes it admin-only.

### `pymedia/scanner.py` — finding and reading media
- Regular expressions at the top decide how file names are understood:
  - `EP_PATTERNS`: `S01E02`, `1x02`, `Season 1 Episode 2`
  - `SEASON_DIR`: folders like `Season 1`, `S01`
  - `YEAR`: a year such as `(2010)` or `.2010.`
  - `JUNK`: release tags removed from titles (`1080p`, `BluRay`, `x264` …)
- `parse_movie(path)` → `(title, year)`; `parse_episode(path, root)` → `(show, season, episode, episode title)`. The show name comes from the folder when there is one.
- `read_audio_tags`: title/artist/album/track via mutagen, with fallbacks from the file and folder names.
- `read_photo`: size and the date the photo was taken (EXIF).
- `index_file`: builds the database row for one file and inserts or updates it.
- `scan_library`: walks the folders, compares each file's size and modified time with the database, indexes new/changed files, and deletes rows for files that are gone.
- `scan(ids)`: runs everything in a background thread (only one scan at a time) and updates the `status` dict that the clients show ("Scanning Movies: 12/40").

- `split_year()` / `YEAR_GROUP` remove years and year ranges such as `(2002 - 2015)` from folder names (and keep the first year as the show's year). `parse_episode()` also returns `alt_name`, the show name as written in the file name, which is used as a second search term.
- `repair_names()` runs once on libraries scanned by older versions, fixing show names and retrying failed lookups (recorded in the `app_meta` table).

**To recognise a new naming style**, add a pattern to `EP_PATTERNS` or adjust `JUNK`, then rescan.

### `pymedia/metadata.py` — posters, backgrounds and information
Organised in five sections:

1. **Helpers**: `similarity()` compares titles, `download_image()` saves an online picture into the cache, `save_uploaded_image()` stores a picture the user uploaded (in `~/.local/share/pymedia/artwork/`).
2. **Local artwork**: `local_movie_art()`, `local_show_art()` and `local_episode_thumb()` look for `poster.jpg`, `fanart.jpg`, `Movie-poster.jpg` and similar files. Generic names (`poster.jpg`) only count for a movie when it has a folder of its own, so one `poster.jpg` in a shared folder isn't used for every movie.
3. **Providers**: one class per website, all with the same methods so they're interchangeable:

| Class | Covers | Key? | Methods |
|---|---|---|---|
| `TMDB` | movies, TV | yes (Settings) | `search_movie`, `movie`, `movie_images`, `search_show`, `show`, `episodes`, `show_images` |
| `TVmaze` | TV | no | `search_show`, `show`, `episodes`, `show_images` |
| `ITunes` | movies, albums | no | `search_movie`, `movie`, `movie_images`, `search_album` |
| `Wikipedia` | movies (last resort) | no | `search_movie`, `movie`, `movie_images` |

   `movie_providers()` and `show_providers()` return them in order of preference (TMDB first when a key is set). Shows also return `seasons` (season posters and summaries), `creators`, `premiered`/`ended`; `episodes()` returns each episode's title, synopsis, still picture, air date and length. Cast is a list of `{name, character, photo}`; `_cast_with_photos()` downloads the photos. Each provider turns its website's answer into the same dict shape: `title, year, overview, rating, genres, cast, director, poster, backdrop, imdb_id …`.

4. **Applying results**:
   - `best_match()` picks the search result whose title (and year) is close enough; below 72 % similarity nothing is used, to avoid wrong matches.
   - `apply_movie()` and `apply_show()` write the information to the database and download the artwork. A picture the user chose (`poster_locked` / `backdrop_locked`) is never replaced; local artwork files beat online ones.
   - `refresh_movie()`, `refresh_show()`, `refresh_album()`: if the item already has a match (`meta_source` + `meta_id`), it's reloaded by id; otherwise it's searched for.
   - Each lookup ends as **ok**, **notfound** (searched fine, nothing close enough: retried after a week) or **error** (sites unreachable: retried at the next scan). The reason is stored in `meta_error` and shown to admins.
   - `enrich_library()`: called after every scan. Handles items with `meta_done = 0` (new) and retries ones that found nothing (`meta_done = 2`) after a week (`RETRY_AFTER`).

5. **User choices**:
   - `search_matches()` lists candidates for **Fix match**.
   - `artwork_candidates()` gathers poster/background choices: the current picture, pictures in the folder, every online image the providers have, and (for videos) six frames from the video via `media.video_frame()`.
   - Local candidates are never sent to clients as file paths: `register_local()` gives each one a random key, served by `/api/art/local/{key}`. `resolve_choice()` turns the chosen key or URL back into a stored file.

**To add another information source:** write a class with the same methods as `TVmaze` or `ITunes`, add it to `movie_providers()` / `show_providers()` and to `provider()`, and add a label for it in `infoBlock()` (`app.js`) and `info_facts()` (desktop).

### `pymedia/media.py` — FFmpeg helpers
- `VIDEO_EXT`, `AUDIO_EXT`, `PHOTO_EXT`: file types each library picks up. **Add an extension here** to include more formats.
- `probe(path)`: runs `ffprobe` and returns duration, container, codecs, size and the list of subtitle tracks.
- `can_direct_play_video` / `can_direct_play_audio`: decide whether a browser can play the file as-is (e.g. MP4 + H.264 + AAC). Everything else is converted.
- `video_thumbnail`, `image_thumbnail`, `extract_cover`: make cached JPEGs.
- `video_transcode_cmd(item, start, quality)`: builds the FFmpeg command for browser playback:
  - output is fragmented MP4 (H.264 + AAC) so it can be streamed while it's being made;
  - if the video is already H.264 and no downscaling is needed, the video is **copied** (fast) and only the audio is converted;
  - the `hwaccel` setting switches to VA-API, NVENC or Quick Sync.
- `audio_transcode_cmd`: converts unusual audio (WMA, APE …) to MP3.

### `pymedia/subtitles.py` — subtitles
Organised in four sections:

1. **Languages and text**
   - `norm_lang`: turns `eng`, `English`, `en-US` … into `en`.
   - `decode_bytes`: reads subtitle files in any encoding. It tries UTF-8 first, then the old Windows code page typical for that language (`_CP` table: Spanish → cp1252, Polish → cp1250, Russian → cp1251 …), then auto-detection.
   - `srt_to_vtt`, `shift_vtt`: browsers need WebVTT; `shift_vtt` moves the timings when a converted stream starts mid-film.
   - `subtitle_vtt` (for browsers) and `subtitle_raw` (for mpv) produce the cached output for a subtitle row.

2. **Local and embedded**
   - `find_local_files`: `Movie.en.srt`, `Movie.forced.es.srt`, `Subs/` folders …
   - `index_local(item)`: refreshes an item's `local` and `embedded` subtitle rows.

3. **Online providers**
   - `opensubtitles_hash`: the file fingerprint OpenSubtitles uses to find subtitles made for exactly that release.
   - `OpenSubtitlesCom`: official REST API. `search` tries the file hash first, then IMDb/TMDB ids, then the title; `download` logs in (if a username is set) and raises `QuotaReached` when the daily limit is hit.
   - `Podnapisi`: JSON search API, downloads come as ZIP files.
   - `search_online` asks every enabled provider and sorts by `score` (exact file match first, then release-name similarity, then popularity).
   - `save_download`: saves next to the video (`Movie.en.srt`) or in the data folder, as UTF-8.

4. **Automatic downloading**
   - `auto_fetch(item)`: for each wanted language the video lacks, downloads the best match and records the attempt in `sub_attempts`, so a missing language is retried only after 3 days. If the providers are unreachable, nothing is recorded, so it tries again next time.
   - `AutoWorker`: a background thread that wakes after each scan (or every 30 minutes), finds videos missing languages (`pending()`), and fetches them one by one. On `QuotaReached` it pauses for 6 hours.

**To add another subtitle site:** write a class with `name`, `enabled`, `search(item, langs)` and `download(result)` (copy `Podnapisi` as a template), add it to `providers()` and to the dictionary in `download_result()`, and add a settings switch for it in `config.py`.

### `pymedia/dlna.py` — sharing with TVs (DLNA / UPnP)
Makes PyMedia a standard UPnP *MediaServer*, so TVs and apps find it and browse it themselves.

- **`SSDP` class (discovery):** listens on UDP `239.255.255.250:1900`. It answers `M-SEARCH` requests and sends `NOTIFY ssdp:alive` announcements at start-up and every 10 minutes, plus `ssdp:byebye` when stopping. `interface_ips()` lists the computer's network addresses; each announcement carries the address of the network it's sent on.
- **Description documents:** `/dlna/description.xml` (the device: name, icons, services) and the two service descriptions `/dlna/cds.xml` (ContentDirectory) and `/dlna/cms.xml` (ConnectionManager).
- **`/dlna/control/{cds|cms}` (SOAP):** the actions devices call, mainly `Browse`. The library is presented as a folder tree with these object ids:

| Id | What |
|---|---|
| `0` | root: one folder per library |
| `lib-N` | a library: movies directly, or shows / albums / photo months |
| `show-N` → `sea-N-S` | a show, then its seasons |
| `alb-N` | an album |
| `ph-L-YYYY-MM` | photos from one month |
| `i-N` | any playable item (movie, episode, track, photo) |

  `browse_children()` and `browse_metadata()` build the answers as DIDL-Lite XML (`_item_xml()`, `_container()`).
- **Media endpoints:** `/dlna/media/{id}/file.ext` (the original file, with seeking), `/dlna/stream/{id}.ts|.mp3` (converted on the fly by `tv_transcode_cmd()`), `/dlna/art/...jpg` (160×160 JPEG thumbnails) and `/dlna/sub/{id}.srt`. Each item lists the original first when `tv_friendly()` thinks TVs can play it, otherwise the converted stream first.
- **Security:** devices can't sign in, so `check_access()` only allows private/local addresses and refuses anything that came through a proxy (any `X-Forwarded-For` / `Forwarded` / `CF-Connecting-IP` header), and everything returns 404 while sharing is off.
- `start()`, `restart()` and `ssdp.stop()` are called from `server.py` at start-up, after the DLNA settings change, and at shut-down.

### `pymedia/server.py` — the web API
Built with FastAPI. Each function decorated with `@app.get(...)`, `@app.post(...)` etc. is one URL.

- **Startup** (`_startup`): creates the database, starts the subtitle worker and the automatic rescan loop (`_rescan_loop`).
- **Helpers**:
  - `item_out`: decides which fields of an item are sent to clients.
  - `_send_file`: serves a file with HTTP Range support (needed for seeking).
  - `_pipe`: streams FFmpeg's output to the client and kills FFmpeg if the viewer disconnects.
- **Endpoint groups** (search the file for the URL to find the code):

| URLs | Purpose |
|---|---|
| `/api/status`, `/api/auth/*`, `/api/me`, `/api/users` | setup, sign-in, accounts |
| `/api/settings`, `/api/browse` | settings; folder browser for adding libraries |
| `/api/libraries…`, `/api/scan…` | manage libraries, start scans, scan status |
| `/api/home`, `/api/search`, `/api/shows/{id}`, `/api/albums/{id}` | what the browsing pages show |
| `/api/items/{id}` (+ `/file`, `/stream`, `/poster`, `/backdrop`, `/image`) | item details, playback, artwork |
| `/api/progress`, `/api/items/{id}/watched` | resume points and watched status |
| `/api/art/{item\|show\|album}/{id}…` | poster/background choices (`/candidates`), choose, `/upload`, reset (DELETE); `/api/art/remote` and `/api/art/local/{key}` serve previews |
| `/api/match/{item\|show}/{id}` | Fix match: search (GET) and choose (POST) |
| `/api/refresh/{target}/{id}`, `/api/libraries/{id}/refresh-metadata` | look information up again |
| `/api/cast/{item\|show}/{id}/{n}`, `/api/shows/{id}/seasons/{n}/poster` | cast photos and season posters |
| `/api/subtitles/…`, `/api/items/{id}/subtitles/…` | list, convert, search, download, delete subtitles |
| `/` and `/static/…` | the web interface files |

**To add an endpoint:** write a function with the right decorator and `Depends(current_user)` or `Depends(admin_user)`, return a dict (it becomes JSON), then call it from `app.js` with `api("/api/…")` and/or from the desktop app with `self.api.get("/api/…")`.

---

## 5. The web interface (`pymedia/static/`)

Not Python, but you'll likely edit it, so here's the layout of `app.js`:

| Section (search for the comment) | What it does |
|---|---|
| `api()`, `url()` | send requests with the sign-in token |
| `auth` | sign-in / first-run setup screen |
| `routing` | the `#/library/3`, `#/item/12` addresses → `view…` functions |
| `cards`, `views` | `viewHome`, `viewLibrary`, `viewAlbum`, `viewSearch` build each page |
| `Plex/IMDb-style detail pages` | `viewShow` and `viewItem` (movies and episodes), with helpers `hero`, `castRow`, `chips`, `linksRow` |
| `subtitles search dialog` | the "Find subtitles" window |
| `video player` | direct vs converted playback, seeking, subtitle menu, saving progress, keyboard shortcuts |
| `music` | the `Music` object: queue, next/previous, music bar |
| `photos` | the photo viewer (`LB`) |
| `settings` | `viewSettings`, `libraryDialog`, `viewAccount` |

Changes to these files take effect when you reload the browser page (no server restart needed when running from source).

---

## 6. The desktop app (`desktop/pymedia_desktop.py`)

One file, top to bottom:

| Part | What it is |
|---|---|
| `STYLE` | the app's colours and look (Qt style sheet, like CSS) |
| `Api` | talks to the server (`get`, `post`, `put`, `delete`, `media_url`) |
| `Task`, `run_bg` | runs server calls in the background so the window never freezes; results come back to a callback on the main thread |
| `Images` | loads and caches artwork |
| `LoginDialog` | server address, sign-in or first-run admin creation |
| `FolderListWidget`, `LibraryDialog` | add/edit a library with a folder picker |
| `SubtitleSearchDialog` | search and download subtitles |
| `ArtworkDialog` | choose a poster, background or album cover, or upload one |
| `MatchDialog` | Fix match for movies and shows |
| `PhotoViewer` | full-size photos with arrow-key navigation |
| `engine_kind`, `Engine`, `MpvEngine`, `QtEngine`, `make_engine` | the two playback engines behind one interface (see below) |
| `PlayerPage` | the video player: controls, audio/subtitle menus, full screen, progress saving, next episode |
| `MusicBar` | music player with its own audio-only engine and a queue |
| `server_command`, `start_local_server`, `ensure_mac_login_item` | start the server if it isn't running; macOS login item |
| `Hero` | page header with the darkened backdrop picture |
| `Card`, `FlowGrid`, `ScrollPage`, `h_row` | poster cards, wrapping grids, horizontal rows |
| `MainWindow` | the window: top bar, sidebar, pages, navigation history, and the `render_…` methods; `info_facts()` shows genres/cast/director, `admin_art()` adds the Change poster / Fix match / Refresh info buttons |

**Playback engines:** the player and music bar only call an engine's `load`, `set_paused`, `seek`, `set_sub`, `set_audio`, `add_sub`, `set_volume`, `stop`, and listen to its `time`, `duration`, `paused`, `tracks`, `ended` signals.
- `MpvEngine` (Linux): libmpv, drawing into a native window.
- `QtEngine` (Windows, macOS, or Linux without libmpv): Qt Multimedia's `QMediaPlayer` (FFmpeg inside) drawing into a `QGraphicsView`. Subtitle tracks inside the file are shown by Qt; subtitle files from the server are fetched as WebVTT (`parse_vtt`) and drawn as text on top of the picture.
- `engine_kind()` picks one; set `PYMEDIA_PLAYER=qt` or `mpv` to force it when testing.

**How pages work:** `MainWindow.open(("item", 12))` fetches data in the background, then calls the matching `render_item(route, data)`. Every page has a pair: an entry in the `fetch` dictionary inside `open()` and a `render_<name>` method.

**To add a page:** add a `fetch` entry and a `render_<name>` method, then link to it with `self.open(("<name>", …))`, or add it to the sidebar in `load_nav()`.

Rule of thumb: never call the server directly from a button handler. Wrap it in `run_bg(lambda: self.api.…, on_done)` so the window stays responsive.

---

## 7. Common changes: where to look

| I want to… | Edit |
|---|---|
| Change the default port or any default setting | `config.py` → `DEFAULTS` |
| Add a new setting | `config.py` (`DEFAULTS`, and `update()` if it needs converting) → settings form in `app.js` `viewSettings` and desktop `render_settings` |
| Recognise a new file-name pattern | `scanner.py` → `EP_PATTERNS`, `YEAR`, `JUNK` |
| Support another file type | `media.py` → `VIDEO_EXT` / `AUDIO_EXT` / `PHOTO_EXT` |
| Change browser conversion quality or speed | `media.py` → `video_transcode_cmd` (`-crf`, `-preset`) |
| Change which files play without conversion | `media.py` → `BROWSER_*` sets |
| Add a subtitle website | `subtitles.py` (see section 4) |
| Change how often missing subtitles are retried | `subtitles.py` → `86400 * 3` in `auto_fetch` and `pending` |
| Change when something counts as "watched" | `server.py` → `progress()` (`0.92` = 92 %) |
| Make matching stricter or looser | `metadata.py` → `best_match()` (`0.72` threshold) |
| Recognise more artwork file names | `metadata.py` → `local_movie_art()` / `local_show_art()` |
| Change how often "not found" items are retried | `metadata.py` → `RETRY_AFTER` |
| Add a source for posters and info | `metadata.py` (see its section above) |
| Change how things look on TVs (folders, titles) | `dlna.py` → `browse_children()`, `_item_xml()` |
| Change which files TVs get converted | `dlna.py` → `TV_CONTAINERS`, `TV_VCODECS`, `TV_ACODECS` |
| Change colours | `static/style.css` (`:root` variables) and `STYLE` in the desktop app |
| Change the menu entries or icon | `packaging/*.desktop`, `pymedia/static/icon.svg` |

---

## 8. Packaging for Windows and macOS

The Windows and Mac apps are made with **PyInstaller**, which bundles Python, Qt, FFmpeg (from the `imageio-ffmpeg` package) and PyMedia into one program, `PyMedia` (`PyMedia.exe` / `PyMedia.app`). `pymedia_main.py` decides what it does:

| Command | Does |
|---|---|
| `PyMedia` | opens the desktop app |
| `PyMedia --server --log-file` | runs the server (started at sign-in, and by the app when needed) |
| `PyMedia --self-test result.json` | checks the packaged app: Qt, ffmpeg, reading a file, opening it in the player |

Code that behaves differently when packaged or on Windows/macOS:
- `config.data_dir()`: the data folder for each system.
- `media.ffmpeg_bin()` / `probe_with_ffmpeg()`: the packaged ffmpeg, and file details read from `ffmpeg -i` because there is no `ffprobe`.
- `media.NO_WINDOW`: stops ffmpeg calls flashing console windows on Windows.
- `run.py --log-file`: logs to `pymedia.log` when there's no console.
- `dlna.interface_ips()`: finds the network addresses on Linux (`ip`), macOS (`ifconfig`) and Windows.

**The GitHub workflow** (`.github/workflows/build.yml`) has four jobs: `windows` (PyInstaller → self-test → Inno Setup), `macos` (run twice: Apple Silicon on `macos-15`, Intel on `macos-15-intel`; PyInstaller → self-test → `make_dmg.sh`), `linux` (`tools/build_deb.sh`) and `release` (only for `v*` tags: collects the files into a GitHub Release). If GitHub retires a runner name (for example the Intel Mac one), change `os:` in the `macos` job's matrix.

To try a packaged build on your own computer:
```bash
pip install -r requirements.txt pyinstaller
pyinstaller packaging/pymedia.spec --noconfirm
dist/PyMedia/PyMedia --self-test check.json     # Windows: dist\PyMedia\PyMedia.exe
```

## 9. Running, testing and rebuilding

**Run from source with a separate test data folder** (keeps your real library untouched):

```bash
cd pymedia
pip install -r requirements.txt
PYMEDIA_DATA=/tmp/pymedia-test python run.py --port 8500
python desktop/pymedia_desktop.py      # then sign in to http://localhost:8500
```

If the installed service is running on 8420, use another port as above so the two don't clash.

**Check your Python for mistakes before building:**

```bash
python -m pyflakes pymedia desktop     # pip install pyflakes
```

**Build and install a new .deb:**

1. Raise the version in `pymedia/__init__.py` (e.g. `2.4.1`).
2. `bash tools/build_deb.sh`
3. `sudo apt install ./pymedia_2.4.1_all.deb` (this restarts the service with the new code)

**See what the service is doing:** `journalctl -u pymedia@$USER -f`

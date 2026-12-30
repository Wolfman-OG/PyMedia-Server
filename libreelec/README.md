# PyMedia for LibreELEC

LibreELEC turns a PC into a Kodi media centre. Its system is read-only (no `apt`, no `pip`), so PyMedia comes in two parts:

| Part | What it is | Where it runs |
|---|---|---|
| **PyMedia server** | The same server as the rest of this repository (scanner, posters, subtitles, web interface, DLNA), packaged as a Docker image | LibreELEC's **Docker add-on** |
| **PyMedia add-on for Kodi** | `plugin.video.pymedia`: browse and play your movies, TV shows, music and photos inside Kodi, with resume points, watched marks and subtitles | Kodi itself |

Everything is managed from the TV: the add-on is the screen on the LibreELEC box, and you add libraries and change settings from the PyMedia web page on any phone or computer on your network.

> **Tested so far:** the Kodi add-on (every screen, playback, resume, subtitles, watched sync) runs in an automated test against a real PyMedia server, using stand-ins for Kodi's Python modules. The Docker image is built and smoke-tested by GitHub Actions. It has **not yet been tried on a real LibreELEC box**, so please report anything odd.

## What you need
- A PC / NUC running **LibreELEC 11 or 12 (x86_64)**. The add-on supports Kodi 19, 20 and 21.
- Internet access on the box (to download the image and, later, subtitles and posters).
- Another device with a browser for managing PyMedia.

## 1. Install Docker on LibreELEC
1. In Kodi: **Add-ons → Install from repository → LibreELEC Add-ons → Services → Docker** → install and let it enable itself.
2. Turn on SSH: **Settings → LibreELEC → Services → Enable SSH**. (Default login: user `root`, password `libreelec`. Change it in the same screen.)

## 2. Install the server
From a computer on the same network:

```sh
ssh root@libreelec            # or use the box's IP address
curl -L -o install-pymedia.sh https://raw.githubusercontent.com/Wolfman-OG/PyMedia-Server/libreelec/libreelec/install-pymedia.sh
sh install-pymedia.sh
```

The script downloads the image, mounts your media folders and starts the server so that it comes back after every reboot. When it finishes it prints the address to open, for example `http://192.168.1.50:8420`.

| On the LibreELEC box | Inside PyMedia (use this when adding a library) |
|---|---|
| `/storage/videos` | `/media/videos` |
| `/storage/music` | `/media/music` |
| `/storage/pictures` | `/media/pictures` |
| `/storage/movies`, `/storage/tvshows` (if they exist) | `/media/movies`, `/media/tvshows` |
| USB drives and network shares, `/media/DRIVE-NAME` | `/mnt/external/DRIVE-NAME` |

Open the address in a browser, **create the administrator account**, then **add your libraries** using the paths above. Scanning starts straight away; posters and subtitles follow in the background.

Useful options (put them in front of the command, e.g. `PYMEDIA_HWACCEL=vaapi sh install-pymedia.sh`):

| Variable | Meaning |
|---|---|
| `PYMEDIA_PORT` | web port (default 8420) |
| `PYMEDIA_SUBTITLE_LANGUAGES` | e.g. `en,es` (default `en`) |
| `PYMEDIA_TMDB_API_KEY` | TMDB key for better posters (optional) |
| `PYMEDIA_OPENSUBTITLES_API_KEY` | OpenSubtitles.com key (optional; Podnapisi works without one) |
| `PYMEDIA_HWACCEL` | `vaapi` to let the Intel/AMD graphics chip do web transcoding (Kodi itself never needs transcoding) |
| `PYMEDIA_EXTRA` | more folders, e.g. `"/storage/anime:/media/anime"` |
| `PYMEDIA_DATA_DIR` | where the database and settings live (default `/storage/pymedia`) |
| `TZ` | time zone, e.g. `America/Jamaica` |

A variable you set always wins over what you saved in the app when the container restarts, so leave it out if you'd rather change that setting in the web page.

**Update:** run `sh install-pymedia.sh` again (your libraries and settings are kept in `/storage/pymedia`). **Remove:** `sh install-pymedia.sh --uninstall`. **No access to the image?** Copy this repository to the box and run `sh libreelec/install-pymedia.sh --build`. If you use Portainer or `docker compose`, `libreelec/docker/docker-compose.yml` is the same setup.

## 3. Install the Kodi add-on
1. Get `plugin.video.pymedia-2.4.0.zip` from the repository's **Releases** page (or from the *Build LibreELEC edition* run under **Actions → kodi-addon**). Put it on a USB stick, or on the box with  
   `curl -L -o /storage/plugin.video.pymedia.zip <link to the zip>`.
2. In Kodi: **Settings → Add-ons → Install from zip file** (allow *Unknown sources* when asked) → pick the zip.
3. Open **Add-ons → Video add-ons → PyMedia → Configure** and fill in:
   - **Server address**: `http://127.0.0.1:8420` when the server runs on this same box, otherwise `http://<server-ip>:8420`
   - **Username / Password**: the account you created in the web page. (If the server has no account yet, the **Test connection** button offers to create the administrator.)
4. Open PyMedia from **Video add-ons** (it also shows under **Music add-ons** and **Pictures add-ons**). Right-click or long-press the add-on to add it to your favourites or home-screen widgets.

### What you get in Kodi
- **Movies, TV shows (seasons and episodes), music albums, photos** exactly as PyMedia has them, with posters, backdrops, cast, ratings and synopses.
- **Continue watching**, **Search**, and **Play album**.
- **Resume anywhere**: stop on the TV, pick it up later in the web page, the desktop app or Kodi. Watched marks sync both ways. Context menu: *Mark as watched/unwatched*, *Play from beginning*.
- **Subtitles**: subtitle tracks inside the video are used by Kodi directly. Subtitle files that PyMedia found or downloaded are handed to Kodi with the right language, so Kodi's normal subtitle language preference picks them.
- **Direct play**: Kodi plays the original file with its own decoders, so there is no transcoding, 4K and surround sound work, and seeking is instant.

## Troubleshooting
| Problem | What to check |
|---|---|
| "Could not reach the PyMedia server" | `docker ps` should list `pymedia`; `docker logs pymedia`. Make sure the add-on's server address and port match. |
| Library shows 0 items | Use the `/media/...` or `/mnt/external/...` paths from the table, not the `/storage/...` ones. Check the folder is listed by `docker exec pymedia ls /media/videos`. |
| Plugged-in USB drive isn't there | Restart the container (`sh install-pymedia.sh`) after the drive is mounted. |
| Phones and TVs can't find the server | It uses the host network so DLNA discovery works; make sure no firewall blocks port 8420 on your network. |
| `docker: command not found` | Install the **Docker** add-on from the LibreELEC repository (step 1) and reboot once. |
| Image download is denied | The package may still be private: on GitHub open *Packages → pymedia-server → Package settings* and make it public, or use `--build`. |
| Posters/subtitles missing | They need internet access from the box; see *Settings → Subtitles* in the PyMedia web page and add the optional API keys. |

Kodi's own log (`/storage/.kodi/temp/kodi.log`) lines starting with `[PyMedia]` show add-on messages.

## For developers
```sh
sh libreelec/tests/ci_addon_test.sh     # starts a temporary server with generated media and runs the add-on tests
sh libreelec/tools/build_addon.sh       # -> dist/plugin.video.pymedia-<version>.zip
docker build -f libreelec/docker/Dockerfile -t pymedia .
```
GitHub Actions (`.github/workflows/libreelec.yml`) does all three on every push to the `libreelec` branch. Pushing a tag like `libreelec-v2.4.0` also publishes `ghcr.io/wolfman-og/pymedia-server` and creates a Release with the add-on zip and the install script.

How the pieces fit: the Docker image contains the unchanged `pymedia/` server package plus FFmpeg; `docker-entrypoint.py` copies `PYMEDIA_*` environment variables into `config.json`. The add-on talks to the server's normal HTTP API with a saved session token, plays `/api/items/<id>/file` (supports HTTP Range), and a small background service reports playback position every 10 seconds.

Not included on LibreELEC: the PySide6 desktop app (Kodi is the screen), Windows and macOS installers. ARM boxes (Raspberry Pi and others) are not built yet; the same Dockerfile works there with `docker buildx --platform linux/arm64`.

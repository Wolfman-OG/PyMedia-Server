# PyMedia 2.4

A Plex-style media server written in Python. It scans your movie, TV, music and photo folders, adds posters and subtitles, and plays everything in a web browser or in the PyMedia desktop app.

## What's new in 2.4

- **Windows and macOS versions**: a Windows installer and Mac disk images (Apple Silicon and Intel), built automatically on GitHub. See *Install on Windows*, *Install on macOS* and *Building the Windows, Mac and Linux packages with GitHub* below.
- On Windows and macOS the desktop app plays video with Qt's built-in player (FFmpeg inside), so nothing else needs installing. Linux keeps using mpv.
- The desktop app starts the PyMedia server by itself if it isn't running on this computer.

## What's new in 2.3

- **DLNA / UPnP sharing.** Smart TVs, game consoles, VLC, Kodi and phone apps on your home network find PyMedia by themselves and can browse and play your shows, movies, music and photos, with posters. See *Watching on a TV (DLNA)* below.

## What's new in 2.2

- **Plex-style pages.** Each show has a home page like IMDb's: backdrop, poster, years, rating, genres, creators, network, cast with photos, season posters, and every episode with its picture, air date, length and synopsis. Movie pages show the synopsis, tagline, director, cast and rating, with links to IMDb.
- **Better matching.** Folder names with a year range, like `Foyles War (2002 - 2015)`, are now understood, and the show name from the file name (`Foyle's War`) is tried too. Libraries scanned by older versions are repaired automatically.
- **Wikipedia** is used for movies the other sources don't have.
- If the websites can't be reached, PyMedia tries again at the next scan instead of waiting a week, and admins see the reason on the page.

## What's new in 2.1

- **Posters and show info with no setup**, like Plex: TVmaze and iTunes are used when no TMDB key is set, plus artwork files in your folders.
- **Choose any poster, background or album cover**, or upload your own.
- **Fix match** for movies and shows that were identified wrongly.
- Genres, cast, director, network and content rating on the detail pages.

## What's new in 2.0

- **Subtitles for every video.** PyMedia finds `.srt`/`.ass`/`.vtt` files next to your videos (and in `Subs/` folders), reads subtitle tracks inside MKV/MP4 files, and downloads missing ones in your languages from **OpenSubtitles.com** (official API) and **Podnapisi.net**. Old text encodings (Windows-1252, -1250, -1251 …) are fixed automatically.
- **Desktop app** (PySide6 + mpv): browse, play any format with no conversion, switch audio/subtitle tracks, search for subtitles while watching, manage libraries, users and settings.
- **Linux Mint package** (`.deb`) with menu entries and a background service that starts at boot.

## Install on LibreELEC (Kodi media centre)

A Docker image of the server plus a PyMedia add-on for Kodi (movies, TV, music, photos, resume, subtitles). See [libreelec/README.md](libreelec/README.md).

## Install on Linux Mint (21 or 22) / Ubuntu

```bash
sudo apt install ./pymedia_2.4.0_all.deb
```

You can also double-click the `.deb` file to open it in the package installer.

Installing needs an internet connection: it downloads the Python libraries (about 120 MB) into `/opt/pymedia/venv`. It also:

- starts the server as a background service (`pymedia@YOURNAME`), now and at every boot, running as your user so it can read your media folders;
- adds **PyMedia** (the desktop app) and **PyMedia Server (web)** to the menu under *Sound & Video*.

Then open **PyMedia** from the menu, create the admin account, and click **+ Add a library**.

To uninstall: `sudo apt remove pymedia`. Your libraries and settings stay in `~/.local/share/pymedia` until you delete that folder.

### Managing the service

```bash
systemctl status 'pymedia@*'          # is it running?
sudo systemctl restart pymedia@$USER  # after changing the port
journalctl -u pymedia@$USER -f        # live log
```

## Install on Windows (10 or 11)

1. Download `PyMedia-Setup-2.4.0-Windows-x64.exe` (from your GitHub repository's **Releases** page) and run it. No administrator password is needed.
2. Windows may say **"Windows protected your PC"**, because the installer isn't signed with a paid certificate. Click **More info → Run anyway**.
3. Leave **"Start the PyMedia server when I sign in"** ticked. When the server first starts, Windows Firewall asks whether PyMedia may use the network: tick **Private networks** and click **Allow** (needed for phones, tablets and TVs).
4. Open **PyMedia** from the Start menu, create the admin account, and add your libraries (for example `C:\Users\you\Videos`).

The Start menu also gets **PyMedia web interface** and **Start PyMedia server**. Your settings and library database are in `%LOCALAPPDATA%\PyMedia` (the server's log is `pymedia.log` there). Uninstall from *Settings → Apps*; your libraries and settings are kept.

## Install on macOS (11 Big Sur or newer)

1. Download the disk image for your Mac: `…-macOS-AppleSilicon.dmg` for M1 and later, `…-macOS-Intel.dmg` for older Intel Macs (Apple menu → About This Mac shows which you have).
2. Open it and drag **PyMedia** into **Applications**. (Run it from Applications, not from the disk image or Downloads.)
3. The first time, macOS says it can't check the app for malicious software, because it isn't notarised by Apple. Open **System Settings → Privacy & Security**, scroll down and click **Open Anyway** (on older macOS: right-click the app → **Open**).
4. Allow **Local Network** access when asked; it's needed for TVs and other devices.

Opening PyMedia once also sets the server to start each time you log in. Settings and the library database are in `~/Library/Application Support/PyMedia`. To stop the server starting at login:
```bash
launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.pymedia.server.plist
rm ~/Library/LaunchAgents/com.pymedia.server.plist
```

## Setting up subtitles

1. Create a free account at [opensubtitles.com](https://www.opensubtitles.com), then go to *API consumers* and create an API key.
2. In PyMedia, open **Settings** and fill in:
   - **Languages**: two-letter codes in order of preference, for example `en, es`.
   - **OpenSubtitles API key**, plus your username and password. The account is optional, but it raises the daily download limit from about 5 to 20.
   - **Podnapisi** is on by default and needs no key.
3. Save. PyMedia now works through your libraries in the background and fills in any missing languages. Videos added later get subtitles automatically after each scan.

Downloaded subtitles are saved next to the video as `Movie Name.en.srt` (so other players find them too). If the folder is read-only, or you untick that setting, they go to `~/.local/share/pymedia/subtitles` instead.

If a video has no subtitle in a language, PyMedia waits 3 days before trying again. When the daily download limit is reached it pauses for 6 hours. You can also search by hand: **Find subtitles online…** on any movie or episode, or the **Find online…** entry in the player's subtitle menu.

Subtitles that are pictures (PGS from Blu-rays, VobSub from DVDs) show in the desktop app; browsers can only show text subtitles.

## Adding libraries

Choose the type (Movies, TV shows, Music, Photos), give it a name, and add one or more folders. Name files like this for the best results:

```
Movies/The Matrix (1999).mkv
Movies/Inception (2010)/Inception.2010.1080p.BluRay.mkv
TV/Breaking Bad/Season 1/Breaking.Bad.S01E01.mkv      (also 1x01, "Season 1 Episode 1")
TV/Foyle's War (2002 - 2015)/Season 03/Foyle's War S03E01 - The French Drop.mp4
Music/Artist/Album/01 Song.flac                       (tags are read when present)
Photos/anything.jpg                                   (sorted by the date the photo was taken)
```

## Posters and information

PyMedia downloads posters, backgrounds, summaries, ratings, genres, cast, episode titles and episode pictures automatically after each scan. **No setup is needed.** It uses these sources:

| What | Source |
|---|---|
| Pictures already in your folders | `poster.jpg`, `folder.jpg`, `fanart.jpg`, `Movie Name-poster.jpg`, `cover.jpg` … (always used first) |
| TV shows and episodes | [TVmaze](https://www.tvmaze.com), free, no key |
| Movies and album covers | Apple's iTunes catalogue, free, no key |
| Movies not found elsewhere | Wikipedia, free, no key |
| Movies and TV (best quality, most choice) | [TMDB](https://www.themoviedb.org/settings/api), when you add a free API key under Settings |

A free TMDB key is recommended for movies: it adds cast, director, taglines and many more posters to choose from.

**Choosing a poster** (admins): open a movie, show or album and click **Change poster…** (or **Change background…** / **Change cover…**). You can pick from the online choices, pictures in the folder, frames from the video, or **Upload an image…** of your own. Your choice is kept until you click **Use automatic**.

**Wrong movie or show?** Click **Fix match…**, search for the right title (add the year if there are several), and pick it. Its poster and information replace the wrong ones, and PyMedia remembers the choice.

**Refresh info** on a page looks that item up again, and **Refresh info** on a library page redoes the whole library. Neither changes posters you chose or matches you fixed. Items that nothing was found for are tried again automatically after a week.

## Playback

- **Desktop app:** plays every format directly through mpv, with seeking, all audio tracks and all subtitles. Keys: Space pause, ←/→ 10 s, F full screen, S next subtitle, Esc exit.
- **Browser:** MP4/H.264, WebM, MP3, FLAC and similar files play directly. Everything else (AVI, MKV with AC3/DTS, WMA …) is converted on the fly by FFmpeg. Pick 1080p/720p/480p in the player to save bandwidth. Under Settings you can turn on hardware conversion (Intel/AMD VA-API, NVIDIA NVENC, Intel Quick Sync).
- Resume points, watched status and *Continue Watching* are kept per user.

## Watching on a TV (DLNA)

PyMedia announces itself on your home network as a DLNA media server, so devices find it without typing an address. It's on by default; you can switch it off or rename it under **Settings → Sharing with TVs and other devices**.

- **Smart TVs** (Samsung, LG, Sony, Panasonic, Philips …): open *Sources*, *Media* or the media-player app and choose **PyMedia on your computer**. Folders show your libraries, shows → seasons → episodes, albums and photos by month.
- **Xbox / PlayStation**: use the *Media Player* app.
- **VLC** (computer or phone): *View → Playlist → Local Network → Universal Plug'n'Play*, or *Browse → Local network* on phones.
- **Kodi**: *Videos → Files → Add videos → Browse → UPnP devices*.

**Playback on TVs:** files TVs usually handle (MP4/MKV with H.264/HEVC) are sent as they are, with seeking. Others (AVI, WMV, old DivX …) are converted on the fly to a format every TV plays; seeking inside a converted file isn't possible on most TVs. If the TV still refuses a file, use the web interface in the TV's browser instead. Samsung and LG TVs also get the subtitles in your first subtitle language.

**Privacy:** DLNA has no passwords, so PyMedia only answers devices on your own network, and never through Tailscale Funnel, a reverse proxy or a Cloudflare tunnel. Resume points aren't saved for TV playback, because the TV doesn't say who's watching.

**PyMedia doesn't show up?** The TV and the computer must be on the same network (some routers keep a "guest" Wi-Fi separate). If your firewall is on, open the two ports: `sudo ufw allow 8420/tcp && sudo ufw allow 1900/udp`. Then wait a minute or restart the TV's media app.

## Watching from other devices

On your home network, open `http://<this computer's IP>:8420` on a phone, tablet or TV browser. The desktop app can connect to a server on another computer too: user menu → *Switch server or user*.

**Over the internet:** don't forward port 8420 on your router, because passwords would travel unencrypted. Safer options:

1. **Tailscale** (easiest): install it on the server and on your phone/laptop, then open `http://<server's tailscale name>:8420`.
2. **Caddy reverse proxy** with automatic HTTPS, if you have a domain:
   ```
   media.example.com {
       reverse_proxy localhost:8420
   }
   ```
3. **Cloudflare Tunnel**: `cloudflared tunnel --url http://localhost:8420`, then attach it to your domain in the Cloudflare dashboard.

## Running from source (any OS, including Windows)

```bash
# install FFmpeg (and on Linux, libmpv for the desktop app), then:
pip install -r requirements.txt
python run.py                       # server on http://localhost:8420
python desktop/pymedia_desktop.py   # desktop app
```

On Windows and macOS, `pip install -r requirements.txt` also installs Qt's video player and a copy of FFmpeg, so nothing else is needed. On Linux, install FFmpeg and libmpv from your package manager.

Data lives in `~/.local/share/pymedia` (Linux), `%LOCALAPPDATA%\PyMedia` (Windows) or `~/Library/Application Support/PyMedia` (macOS): `config.json`, the database and the artwork cache. Set `PYMEDIA_DATA` to use another folder.

## Rebuilding the .deb

```bash
bash tools/build_deb.sh
```

## Building the Windows, Mac and Linux packages with GitHub

The project includes a GitHub Actions workflow (`.github/workflows/build.yml`) that builds all of them on GitHub's own Windows, macOS and Linux machines, checks each one, and publishes them. Using it is free for public repositories; private repositories use your account's included build minutes, and macOS minutes count ten times.

**First time:**
1. Create a repository on GitHub (it can be private) and upload the project: everything in this folder, including the hidden `.github` folder, `.gitignore` and `.gitattributes`.
   ```bash
   cd pymedia
   git init && git add . && git commit -m "PyMedia 2.4.0"
   git branch -M main
   git remote add origin https://github.com/YOUR-NAME/pymedia.git
   git push -u origin main
   ```
2. In the repository, open **Settings → Actions → General** and check that Actions are allowed.

**Making a release:** set the version in `pymedia/__init__.py`, commit, then push a tag with the same number:
```bash
git tag v2.4.0
git push origin v2.4.0
```
The workflow takes about 15–25 minutes. When it finishes, the repository's **Releases** page has:

| File | For |
|---|---|
| `PyMedia-Setup-2.4.0-Windows-x64.exe` | Windows 10/11 |
| `PyMedia-2.4.0-macOS-AppleSilicon.dmg` | Macs with M1 or later |
| `PyMedia-2.4.0-macOS-Intel.dmg` | Intel Macs |
| `pymedia_2.4.0_all.deb` | Linux Mint, Ubuntu, Debian |

**A test build without a release:** **Actions** tab → **Build PyMedia** → **Run workflow**. The files appear at the bottom of the run's page under **Artifacts**.

If a step fails, click it in the run's log to see why. The *Check the built app* steps start each app on its own system and show a short report (`self-test.json`), so packaging problems show up before anything is published.

**Optional: signing.** Without paid certificates, Windows and macOS show a warning the first time (see the install steps above). With an Apple Developer ID certificate in the build machine's keychain and a repository secret `APPLE_SIGN_ID` naming it, `packaging/macos/make_dmg.sh` signs the app properly; notarisation and Windows signing would need further steps.

## Limits

- Seeking in a *converted* browser stream restarts the conversion at the new spot, so there is a short pause. Direct play and the desktop app seek instantly.
- Subtitle downloads are limited by OpenSubtitles' daily quota.
- The desktop app needs X11 (Linux Mint's default). On Wayland it runs through XWayland automatically.

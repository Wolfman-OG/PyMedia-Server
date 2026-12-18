# PyMedia — Complete Build Guide

How to turn the PyMedia source code into installable packages for **Windows**, **macOS** and **Linux**, using GitHub to do the building. It also covers building on your own computer, fixing failed builds, and a checklist for every release.

---

## Contents

1. [What gets built](#1-what-gets-built)
2. [What you need](#2-what-you-need)
3. [First-time setup: put the project on GitHub](#3-first-time-setup-put-the-project-on-github)
4. [Making a release](#4-making-a-release)
5. [A test build without a release](#5-a-test-build-without-a-release)
6. [What the build does, step by step](#6-what-the-build-does-step-by-step)
7. [Building on your own computer](#7-building-on-your-own-computer)
8. [When a build fails](#8-when-a-build-fails)
9. [Release checklist](#9-release-checklist)
10. [Optional: signing the apps](#10-optional-signing-the-apps)
11. [Build files reference](#11-build-files-reference)
12. [GitHub build minutes and costs](#12-github-build-minutes-and-costs)

---

## 1. What gets built

| File | For | Built on |
|---|---|---|
| `PyMedia-Setup-<version>-Windows-x64.exe` | Windows 10 and 11 (64-bit) | GitHub's Windows machine |
| `PyMedia-<version>-macOS-AppleSilicon.dmg` | Macs with M1, M2, M3, M4 … chips | GitHub's Apple Silicon Mac |
| `PyMedia-<version>-macOS-Intel.dmg` | Older Intel Macs | GitHub's Intel Mac |
| `pymedia_<version>_all.deb` | Linux Mint, Ubuntu, Debian | GitHub's Ubuntu machine (or your own Linux computer) |

**How the Windows and Mac apps are made:** PyInstaller bundles Python, Qt (the window toolkit and video player, with FFmpeg built in), a copy of the `ffmpeg` program and PyMedia into one self-contained app, so the person installing it needs nothing else. The same program does three jobs:

| Command | Does |
|---|---|
| `PyMedia` | opens the desktop app |
| `PyMedia --server --log-file` | runs the media server in the background |
| `PyMedia --self-test result.json` | checks the app works (used by the build) |

**How the Linux package is made:** the `.deb` contains the source code. During installation it downloads the Python libraries into `/opt/pymedia/venv` and uses the system's FFmpeg and mpv.

`<version>` always comes from one place: the `__version__` line in `pymedia/__init__.py`.

---

## 2. What you need

- A **GitHub account** (free is fine).
- **Git** on your computer:
  - Linux Mint: `sudo apt install git`
  - Windows: install *Git for Windows* or *GitHub Desktop*
  - macOS: run `git --version` in Terminal and accept the offer to install the developer tools
- The PyMedia project folder (unzip `PyMedia-2.4-source.zip`).

You do **not** need a Windows PC or a Mac: GitHub builds those packages on its own machines.

---

## 3. First-time setup: put the project on GitHub

### 3.1 Create the repository

1. On github.com, click **+ → New repository**.
2. Name it, for example `pymedia`. It can be **Private**.
3. Leave *Add a README*, *.gitignore* and *license* **unticked** (the project already has them).
4. Click **Create repository** and copy its address, e.g. `https://github.com/YOUR-NAME/pymedia.git`.

### 3.2 Sign Git in to GitHub (once per computer)

The easiest way is the GitHub command-line tool:

```bash
sudo apt install gh        # Linux Mint (Windows/macOS: see cli.github.com)
gh auth login              # choose GitHub.com → HTTPS → log in with a web browser
```

(Alternatively create a *personal access token* under GitHub → Settings → Developer settings, and paste it when Git asks for a password.)

### 3.3 Upload the project

In a terminal, inside the unzipped `pymedia` folder:

```bash
git init
git add .
git commit -m "PyMedia 2.4.0"
git branch -M main
git remote add origin https://github.com/YOUR-NAME/pymedia.git
git push -u origin main
```

> **Important:** the build instructions live in a hidden folder, `.github`. `git add .` includes it. If you upload through the GitHub website instead, check that `.github/workflows/build.yml`, `.gitignore` and `.gitattributes` appear in the repository; some file browsers skip hidden files when dragging folders.

### 3.4 Check Actions are allowed

In the repository: **Settings → Actions → General → Actions permissions** must allow actions. Under **Workflow permissions**, *Read and write permissions* is not required (the workflow asks for what it needs), but if your organisation restricts it, the *Publish release* step needs `contents: write`.

---

## 4. Making a release

1. **Set the version** in `pymedia/__init__.py`:
   ```python
   __version__ = "2.4.1"
   ```
2. **Commit and push** your changes:
   ```bash
   git add .
   git commit -m "PyMedia 2.4.1"
   git push
   ```
3. **Tag the version and push the tag.** The tag must start with `v`. Use the same number as `__version__`:
   ```bash
   git tag v2.4.1
   git push origin v2.4.1
   ```
4. **Watch it build:** open the repository's **Actions** tab and click the *Build PyMedia* run. It takes about 15–25 minutes. Each job shows a green tick when it's done.
5. **Download:** when every job is green, the repository's **Releases** page has a new release *v2.4.1* with the four files from section 1 attached, plus notes listing the changes since the previous tag.

Share the Releases page link with whoever installs PyMedia. The install steps for each system are in `README.md`.

---

## 5. A test build without a release

Use this to check a change builds before you publish it:

1. **Actions** tab → **Build PyMedia** (left side) → **Run workflow** → choose the branch → **Run workflow**.
2. When it finishes, open the run and scroll to **Artifacts** at the bottom: `PyMedia-Windows`, `PyMedia-macOS-arm64`, `PyMedia-macOS-x86_64`, `PyMedia-Linux`. Each downloads as a zip containing the installer.

No release is created. GitHub deletes artifacts after 90 days by default.

---

## 6. What the build does, step by step

The workflow (`.github/workflows/build.yml`) has four jobs. The first three run at the same time.

### Windows installer (`windows`, runs on `windows-latest`)

| Step | What happens |
|---|---|
| Install Python packages | Python 3.12, then everything in `requirements.txt` plus PyInstaller |
| Read version | reads `__version__` from `pymedia/__init__.py` |
| Build the app | `pyinstaller packaging/pymedia.spec` → `dist\PyMedia\PyMedia.exe` |
| Check the built app | runs `PyMedia.exe --self-test`, then starts `PyMedia.exe --server` and asks it for `/api/status` |
| Build the installer | installs Inno Setup, compiles `packaging\windows\pymedia.iss` → `dist-installer\PyMedia-Setup-…exe` |
| Upload | keeps the installer as an artifact |

### macOS (`macos`, runs twice: `macos-15` for Apple Silicon, `macos-15-intel` for Intel)

| Step | What happens |
|---|---|
| Install Python packages | as on Windows |
| Build the app | PyInstaller → `dist/PyMedia.app` (for the chip type in `PYMEDIA_ARCH`) |
| Check the built app | `--self-test`, then starts the server and checks `/api/status` |
| Sign and make the disk image | `packaging/macos/make_dmg.sh`: signs the app (ad-hoc, or with your certificate, see section 10) and makes the `.dmg` |
| Upload | keeps the `.dmg` as an artifact |

### Linux .deb (`linux`, runs on `ubuntu-24.04`)

| Step | What happens |
|---|---|
| Tools for the icon step | installs Qt so the build can draw the menu icons |
| Build the .deb | `tools/build_deb.sh` → `pymedia_<version>_all.deb` |
| Upload | keeps the `.deb` as an artifact |

### Publish release (`release`, only for `v…` tags)

Waits for all the jobs above, collects their files and creates the GitHub Release. If any job failed, there is no release.

### The self-test

`PyMedia --self-test result.json` runs on the real Windows and Mac machines and writes a short report:

```json
{ "ok": true, "engine": "qt", "ffmpeg_ok": true,
  "probe": {"container": "mkv", "vcodec": "mpeg4", "acodec": "aac", "width": 320, "height": 240},
  "player_status": "MediaStatus.LoadedMedia" }
```

It starts Qt without a screen, finds the bundled `ffmpeg`, makes a 3-second test video with it, reads the video's details the way the server does, and opens it in the desktop app's player. Any `"error"` in the report shows the full Python error.

---

## 7. Building on your own computer

### 7.1 Linux .deb (on Linux Mint/Ubuntu)

```bash
sudo apt install python3-venv ffmpeg libmpv2 dpkg-dev
pip install PySide6-Essentials          # only for drawing the menu icons
bash tools/build_deb.sh                 # → pymedia_<version>_all.deb in the project folder
sudo apt install ./pymedia_<version>_all.deb
```

### 7.2 Windows app and installer (on a Windows PC)

1. Install Python 3.12 from python.org (tick *Add python.exe to PATH*).
2. In *Command Prompt*, in the project folder:
   ```bat
   py -3.12 -m pip install -r requirements.txt pyinstaller
   py -3.12 -m PyInstaller packaging\pymedia.spec --noconfirm
   dist\PyMedia\PyMedia.exe --self-test check.json
   type check.json
   ```
3. For the installer: install **Inno Setup 6** (jrsoftware.org), then:
   ```bat
   set PYMEDIA_VERSION=2.4.1
   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" packaging\windows\pymedia.iss
   ```
   The installer appears in `dist-installer\`.

### 7.3 Mac app and disk image (on a Mac)

```bash
python3.12 -m pip install -r requirements.txt pyinstaller
python3.12 -m PyInstaller packaging/pymedia.spec --noconfirm
dist/PyMedia.app/Contents/MacOS/PyMedia --self-test check.json && cat check.json
bash packaging/macos/make_dmg.sh          # → dist-installer/PyMedia-<version>-macOS-<chip>.dmg
```

A Mac builds for its own chip type. To build the other one, use a Mac with that chip (or GitHub).

### 7.4 Remaking the icons

If you change `pymedia/static/icon.svg`:

```bash
pip install PySide6-Essentials Pillow
python tools/make_icons.py     # rewrites packaging/icons/pymedia.ico, .icns and .png
```

Commit the new icon files.

---

## 8. When a build fails

### 8.1 Finding the cause

1. **Actions** tab → the failed run (red ✗) → the failed job → the failed step (red ✗). Its log shows the error, usually near the end.
2. For *Check the built app* failures, the log prints `self-test.json`. Look at `"error"` / `"error_short"`. On Mac and Windows the server's own log (`pymedia.log`) is printed too.
3. After fixing, either push the fix and start a test build (section 5), or click **Re-run failed jobs** on the run page if the cause was temporary (a download that timed out, for example).

### 8.2 Common problems

| Symptom | Likely cause | Fix |
|---|---|---|
| No workflow appears in the Actions tab | `.github/workflows/build.yml` wasn't uploaded | Check the file is in the repository (section 3.3) |
| Workflow doesn't start after pushing a tag | Tag doesn't start with `v`, or wasn't pushed | `git push origin v2.4.1` |
| *Install Python packages* fails | A library released a broken version, or PyPI was briefly unreachable | Re-run; if it keeps failing, pin the version in `requirements.txt` (e.g. `PySide6-Essentials==6.8.1` and the same `PySide6-Addons` version) |
| *Build the app* fails with `ModuleNotFoundError` in the self-test | PyInstaller missed a module that's only imported indirectly | Add its name to `hiddenimports` in `packaging/pymedia.spec` |
| Self-test: `"ffmpeg_ok": false` | `imageio-ffmpeg` has no binary for that system | Check `pip install imageio-ffmpeg` on that system; the spec copies its `binaries` folder |
| Self-test: `player_status` is `InvalidMedia` or `NoMedia` | Qt's FFmpeg playback plugin wasn't bundled | Make sure `PySide6-Addons` installed (same version as `PySide6-Essentials`) and `PySide6.QtMultimedia` is in `hiddenimports` |
| *Check the built app*: "server did not start" | Server crashed on start-up | Read the printed `pymedia.log` |
| macOS job waits forever / "No runner matching the label" | GitHub retired the Mac machine name | In `build.yml`, change `os:` in the `macos` matrix to a current label (GitHub lists them under *Docs → GitHub-hosted runners*) |
| *Sign and make the disk image* fails at `codesign` | A file in the app was changed after signing, or an odd extended attribute | Re-run; the script clears attributes with `xattr -cr` before signing |
| *Build the installer* can't find `ISCC.exe` | Inno Setup installed elsewhere | Change the path in the step, or add `C:\Program Files (x86)\Inno Setup 6` to the step's PATH |
| *Publish release* fails with "Resource not accessible by integration" | Repository blocks the workflow from writing | Settings → Actions → General → Workflow permissions → *Read and write permissions* |
| Release already exists for this tag | You re-tagged an existing version | Raise the version, or delete the old release and tag first (see below) |

**Redoing a tag** (only if nobody has downloaded the release yet):

```bash
git tag -d v2.4.1
git push --delete origin v2.4.1
# delete the release on the Releases page too, then:
git tag v2.4.1
git push origin v2.4.1
```

---

## 9. Release checklist

Before tagging:

- [ ] `__version__` in `pymedia/__init__.py` raised (e.g. 2.4.0 → 2.4.1)
- [ ] *What's new* section added to `README.md`
- [ ] Anything new or renamed described in `DEVELOPER_GUIDE.md`
- [ ] Python checked for mistakes: `python -m pyflakes pymedia desktop run.py pymedia_main.py`
- [ ] Server and desktop app tried from source (`python run.py`, `python desktop/pymedia_desktop.py`)
- [ ] A test build (section 5) is green on all jobs
- [ ] Changes committed and pushed

Tag and publish:

- [ ] `git tag v<version>` and `git push origin v<version>`
- [ ] All jobs green; the release has 4 files

After publishing:

- [ ] Installed on at least one system and opened once
- [ ] Linux: `sudo apt install ./pymedia_<version>_all.deb` upgrades cleanly and keeps the libraries

---

## 10. Optional: signing the apps

Without signing, the apps work, but people see a warning the first time:

- **Windows:** "Windows protected your PC" → *More info → Run anyway*.
- **macOS:** "Apple could not verify…" → *System Settings → Privacy & Security → Open Anyway*.

To remove the warnings you need paid certificates:

**macOS (Apple Developer Program, US$99/year):**
1. Create a *Developer ID Application* certificate in your Apple developer account and export it as a `.p12` file with a password.
2. In the repository's **Settings → Secrets and variables → Actions**, add the `.p12` (base64-encoded), its password, and `APPLE_SIGN_ID` (the certificate's name, e.g. `Developer ID Application: Your Name (TEAMID)`).
3. Add a step before *Sign and make the disk image* that imports the certificate into a temporary keychain (the `apple-actions/import-codesign-certs` action does this).
4. `make_dmg.sh` then signs with your certificate automatically.
5. To avoid the warning completely, the `.dmg` also has to be **notarised** (`xcrun notarytool submit … --wait`, then `xcrun stapler staple`), which needs an app-specific password or API key stored as secrets.

**Windows:** a code-signing certificate (from a certificate authority, or Azure Trusted Signing) and a `signtool sign` step after *Build the app* (for `PyMedia.exe`) and after *Build the installer* (for the setup file).

The rest of PyMedia doesn't change for either.

---

## 11. Build files reference

| File | Purpose | Edit when… |
|---|---|---|
| `pymedia/__init__.py` | the version number | every release |
| `requirements.txt` | Python libraries; lines ending in `sys_platform …` apply to one system only | adding a library, pinning a version |
| `pymedia_main.py` | entry point of the packaged app (`--server`, `--self-test`) | adding command-line options |
| `packaging/pymedia.spec` | PyInstaller recipe: files, hidden imports, excluded parts, Mac app settings | the app is missing a module or file when packaged |
| `packaging/windows/pymedia.iss` | Windows installer: install folder, shortcuts, sign-in start, uninstall | changing shortcuts or installer options |
| `packaging/macos/make_dmg.sh` | signs the Mac app and makes the `.dmg` | changing the disk image or signing |
| `packaging/icons/` | app icons for Windows (`.ico`), macOS (`.icns`) and Linux (`.png`) | after changing the logo (`tools/make_icons.py`) |
| `packaging/debian/`, `packaging/*.desktop`, `packaging/pymedia@.service` | the Linux package: install scripts, menu entries, boot service | changing the Linux install |
| `tools/build_deb.sh` | builds the `.deb` | adding files to the Linux package |
| `.github/workflows/build.yml` | the GitHub build: machines, steps, release | changing Python version, machine names, steps |
| `.gitignore` | keeps build output (`build/`, `dist/`, `*.deb`) out of the repository | — |
| `.gitattributes` | keeps Unix line endings in scripts, so they still work after editing on Windows | — |

---

## 12. GitHub build minutes and costs

- **Public repositories:** building is free.
- **Private repositories:** builds use your account's monthly included minutes. Windows and especially macOS minutes count for several times as much as Linux minutes. Each full build uses roughly 5–10 minutes per job, and the two Mac jobs are the most expensive part. Check usage under your GitHub account's **Settings → Billing**.
- To save minutes on private repositories, use test builds (section 5) only when needed, or temporarily remove the Intel Mac line from the `macos` matrix in `build.yml` if nobody needs it.

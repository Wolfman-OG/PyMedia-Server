#!/bin/sh
# Installs / updates / removes the PyMedia server on LibreELEC (needs the "Docker" add-on).
#
#   1. In Kodi: Add-ons > Install from repository > LibreELEC Add-ons > Services > Docker  (install + enable)
#   2. Connect over SSH (user "root", password "libreelec") and run:
#          sh install-pymedia.sh
#
#   sh install-pymedia.sh              install or update (pulls the newest image)
#   sh install-pymedia.sh --uninstall  remove the container (your data in /storage/pymedia is kept)
#   sh install-pymedia.sh --build      build the image here from a copy of the repository instead of pulling
#
# Settings you may change at the top (or pass as environment variables):
IMAGE="${PYMEDIA_IMAGE:-ghcr.io/wolfman-og/pymedia-server:latest}"
NAME="${PYMEDIA_NAME:-pymedia}"
DATA="${PYMEDIA_DATA_DIR:-/storage/pymedia}"
PORT="${PYMEDIA_PORT:-8420}"
LANGS="${PYMEDIA_SUBTITLE_LANGUAGES:-en}"
TIMEZONE="${TZ:-UTC}"

set -u
say() { printf '%s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

command -v docker >/dev/null 2>&1 || die "Docker is not installed. In Kodi install the Docker add-on (LibreELEC Add-ons > Services > Docker), then run this again."
docker info >/dev/null 2>&1 || die "The Docker service is not running. In Kodi open Add-ons > Services > Docker and make sure it is enabled, then try again."

case "$(uname -m)" in
  x86_64) ;;
  *) say "Note: this image is built for x86_64 PCs; on $(uname -m) use --build." ;;
esac

if [ "${1:-}" = "--uninstall" ]; then
  docker rm -f "$NAME" >/dev/null 2>&1 && say "Removed container '$NAME'. Your data is still in $DATA."
  exit 0
fi

if [ "${1:-}" = "--build" ]; then
  [ -f libreelec/docker/Dockerfile ] || die "Run --build from the folder that contains 'libreelec/' (the repository root)."
  IMAGE="pymedia-local:latest"
  docker build -f libreelec/docker/Dockerfile -t "$IMAGE" . || die "Build failed."
else
  say "Downloading $IMAGE ..."
  docker pull "$IMAGE" || die "Could not download the image. Check the box's internet connection (or use --build)."
fi

mkdir -p "$DATA"

# Media folders: mount whatever exists. Libraries inside PyMedia then use the /media/... paths.
MOUNTS=""
for pair in "/storage/videos:/media/videos" "/storage/music:/media/music" "/storage/pictures:/media/pictures" \
            "/storage/tvshows:/media/tvshows" "/storage/movies:/media/movies"; do
  src="${pair%%:*}"
  [ -d "$src" ] && MOUNTS="$MOUNTS -v $pair"
done
# USB disks and network shares that LibreELEC mounts under /media (rslave: drives plugged in later show up too)
[ -d /media ] && MOUNTS="$MOUNTS -v /media:/mnt/external:rslave"
# Extra folders: PYMEDIA_EXTRA="/storage/foo:/media/foo /storage/bar:/media/bar"
for pair in ${PYMEDIA_EXTRA:-}; do MOUNTS="$MOUNTS -v $pair"; done

DEVICES=""
[ -d /dev/dri ] && DEVICES="--device /dev/dri"

docker rm -f "$NAME" >/dev/null 2>&1

# shellcheck disable=SC2086
docker run -d --name "$NAME" --restart unless-stopped --init --network host \
  -e TZ="$TIMEZONE" -e PYMEDIA_PORT="$PORT" -e PYMEDIA_SUBTITLE_LANGUAGES="$LANGS" \
  ${PYMEDIA_HWACCEL:+-e PYMEDIA_HWACCEL="$PYMEDIA_HWACCEL"} \
  ${PYMEDIA_TMDB_API_KEY:+-e PYMEDIA_TMDB_API_KEY="$PYMEDIA_TMDB_API_KEY"} \
  ${PYMEDIA_OPENSUBTITLES_API_KEY:+-e PYMEDIA_OPENSUBTITLES_API_KEY="$PYMEDIA_OPENSUBTITLES_API_KEY"} \
  -v "$DATA":/data $MOUNTS $DEVICES "$IMAGE" >/dev/null || die "Could not start the container."

IP="$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n 1)"
say ""
say "PyMedia is starting (give it ~20 seconds)."
say "  Open  http://${IP:-<this-box-ip>}:$PORT  in a browser on any device, create the admin account, and add libraries."
say "  Folders on this box are visible inside PyMedia as:"
say "     /storage/videos -> /media/videos     /storage/music -> /media/music     /storage/pictures -> /media/pictures"
say "     USB / network drives under /media/NAME -> /mnt/external/NAME"
say "  Then install the PyMedia add-on in Kodi (see libreelec/README.md)."
say "  Logs:  docker logs -f $NAME"

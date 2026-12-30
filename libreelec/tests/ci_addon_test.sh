#!/bin/sh
# Starts a throw-away PyMedia server with generated sample media, then runs the Kodi add-on tests against it.
# Needs: python3 with the server requirements, ffmpeg.      sh libreelec/tests/ci_addon_test.sh
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
W="$(mktemp -d)"
PORT="${TEST_PORT:-8466}"
M="$W/media"
export PYMEDIA_DATA="$W/data" PYMEDIA_PORT="$PORT"
trap 'kill "$SRV" 2>/dev/null || true; rm -rf "$W"' EXIT

mkdir -p "$M/movies" "$M/tv/Qwzx Demo Show/Season 1" "$M/music/Test Artist/Test Album" "$M/photos/Trip" "$PYMEDIA_DATA"
V="-v error -y"
ffmpeg $V -f lavfi -i testsrc=size=640x360:rate=24 -f lavfi -i sine=frequency=440 -t 20 -c:v libx264 -pix_fmt yuv420p -c:a aac -shortest "$M/movies/Qwzx Big Film (2010).mp4"
ffmpeg $V -f lavfi -i testsrc2=size=320x180:rate=24 -f lavfi -i sine=frequency=300 -t 10 -c:v mpeg4 -c:a mp3 -shortest "$M/movies/Qwzx Old Codec 1999.avi"
for e in 1 2; do
  ffmpeg $V -f lavfi -i testsrc=size=320x180:rate=24 -f lavfi -i sine -t 10 -c:v libx264 -pix_fmt yuv420p -c:a aac -shortest "$M/tv/Qwzx Demo Show/Season 1/Qwzx Demo Show S01E0$e.mkv"
done
for t in 1 2 3 4; do
  ffmpeg $V -f lavfi -i sine=frequency=$((200 * t)) -t 6 -metadata title="Song $t" -metadata artist="Test Artist" -metadata album="Test Album" -metadata track=$t "$M/music/Test Artist/Test Album/0$t - Song $t.mp3"
done
python3 -c "
from PIL import Image
for i, c in enumerate(['red', 'blue', 'green']): Image.new('RGB', (800, 500), c).save('$M/photos/Trip/img%d.jpg' % i)"

# no internet lookups while testing
cat > "$PYMEDIA_DATA/config.json" <<JSON
{"auto_download_subtitles": false, "podnapisi_enabled": false, "dlna_enabled": false, "rescan_interval_minutes": 0}
JSON
cd "$ROOT"
python3 run.py > "$W/server.log" 2>&1 &
SRV=$!
B="http://127.0.0.1:$PORT"
for i in $(seq 1 60); do curl -fs "$B/api/status" >/dev/null 2>&1 && break; sleep 1; done
curl -fs "$B/api/status" >/dev/null || { cat "$W/server.log"; echo "server did not start"; exit 1; }
TOKEN="$(curl -fs -X POST "$B/api/auth/setup" -H 'Content-Type: application/json' -d '{"username":"admin","password":"secret123"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')"
for spec in movies:Movies:movies tv:TV:shows music:Music:music photos:Photos:photos; do
  d="${spec%%:*}"; rest="${spec#*:}"; n="${rest%%:*}"; k="${rest#*:}"
  curl -fs -X POST "$B/api/libraries" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
       -d "{\"name\":\"$n\",\"kind\":\"$k\",\"paths\":[\"$M/$d\"]}" >/dev/null
done
# wait for the scan to find everything (2 movies + 2 episodes + 4 tracks + 3 photos = 11)
for i in $(seq 1 90); do
  N="$(curl -fs "$B/api/libraries" -H "Authorization: Bearer $TOKEN" | python3 -c 'import sys,json;print(sum(l["count"] for l in json.load(sys.stdin)))')"
  [ "$N" = "11" ] && break; sleep 1
done
[ "$N" = "11" ] || { cat "$W/server.log"; echo "scan found $N of 11 files"; exit 1; }
# direct play must support seeking (HTTP Range) because Kodi relies on it
ID="$(curl -fs "$B/api/libraries/1/items" -H "Authorization: Bearer $TOKEN" | python3 -c 'import sys,json;print(json.load(sys.stdin)["items"][0]["id"])')"
CODE="$(curl -s -o /dev/null -w '%{http_code}' -H 'Range: bytes=100-199' "$B/api/items/$ID/file?token=$TOKEN")"
[ "$CODE" = "206" ] || { echo "file endpoint answered $CODE to a Range request (need 206)"; exit 1; }
echo "server ready, 11 items, range requests OK"
python3 "$HERE/test_addon.py" "$B" admin secret123

#!/bin/sh
# Check the loop editor in Chromium and Firefox, on the server started by setup.py.
#
#     tests/e2e/check_editor.sh             both browsers
#     tests/e2e/check_editor.sh firefox     only one
#     LIVE=1 tests/e2e/check_editor.sh      with the web files of this folder, without building the plugin again
#
# Pictures go to dev/e2e/screenshots/check. Needs Docker; the browsers take about 3 GB. Set E2E_DIR if setup.py had it.
set -eu

REPO=$(cd "$(dirname "$0")/../.." && pwd)
MAIN=$(dirname "$(git -C "$REPO" rev-parse --path-format=absolute --git-common-dir)")
E2E=${E2E_DIR:-$MAIN/dev/e2e}
CONTAINER=$(sed -n 's/^E2E_CONTAINER=//p' "$E2E/e2e.env")
mkdir -p "$E2E/reference"

# What ffmpeg decodes, to compare with what the browsers get.
for track in CLICK:click.flac STATUSES:statuses.flac SUGGESTED:suggested.m4a TAGS:tags.mp3; do
    [ -s "$E2E/reference/${track%%:*}.f32" ] || docker exec "$CONTAINER" /usr/lib/jellyfin-ffmpeg/ffmpeg -v error \
        -i "/music/${track##*:}" -map 0:a:0 -f f32le -c:a pcm_f32le - > "$E2E/reference/${track%%:*}.f32"
done

# Without a sound card, the clock of the Web Audio API does not run in Firefox: PulseAudio provides a virtual one.
docker build -q -t mx-e2e-browser - > /dev/null <<'EOF'
FROM mcr.microsoft.com/playwright/python:v1.49.1-noble
RUN pip install -q --break-system-packages playwright==1.49.1 \
    && apt-get update -qq && apt-get install -qq --no-install-recommends pulseaudio > /dev/null \
    && rm -rf /var/lib/apt/lists/*
CMD ["sh", "-c", "pulseaudio -D -n --exit-idle-time=-1 -L module-null-sink -L module-native-protocol-unix 2> /dev/null; exec python3 -u /src/tests/e2e/check_editor.py $BROWSERS"]
EOF

docker run --rm --name "$CONTAINER-browser" --memory 3g --network "container:$CONTAINER" \
    -v "$E2E:/e2e" -v "$REPO:/src:ro" -e E2E_DIR=/e2e -e SCREENSHOTS=/e2e/screenshots/check -e BROWSERS="$*" \
    ${LIVE:+-e WEB_DIR=/src/Jellyfin.Plugin.MusicExtender/Web} mx-e2e-browser

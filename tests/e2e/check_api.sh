#!/usr/bin/env bash
# Checks the API on the server started by setup.py, with curl, as each user: statuses, beats, delegated editing,
# web files, then what survives a restart, the import of loops.json and an unusable database.
# It restarts the server several times and removes the loops it creates.
#
#   tests/e2e/check_api.sh [path of e2e.env]      needs curl, jq and python3
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
default_env="$(dirname "$(git -C "$here" rev-parse --path-format=absolute --git-common-dir)")/dev/e2e/e2e.env"
# shellcheck disable=SC1090
source "${1:-${E2E_DIR:+$E2E_DIR/e2e.env}}" 2>/dev/null || source "$default_env" || exit 1
data="$E2E_DIR/config/data/musicextender"
passed=0
failed=0
body=""

ok() { passed=$((passed + 1)); echo "  ok    $1"; }
ko() { failed=$((failed + 1)); echo "  FAIL  $1"; echo "        got: ${body:0:600}"; }

sign_in() { # user password
    curl -sS -X POST "$E2E_URL/Users/AuthenticateByName" -H 'Content-Type: application/json' \
        -H "Authorization: MediaBrowser Client=\"e2e\", Device=\"e2e\", DeviceId=\"check-$1\", Version=\"1\"" \
        -d "{\"Username\":\"$1\",\"Pw\":\"$2\"}" | jq -r .AccessToken
}

request() { # token method path [body]: sets $code and $body
    local arguments=(-sS --path-as-is -X "$2" -w '\n%{http_code}' -H 'Content-Type: application/json')
    [ -n "$1" ] && arguments+=(-H "Authorization: MediaBrowser Token=\"$1\"")
    [ $# -ge 4 ] && arguments+=(-d "$4")
    body=$(curl "${arguments[@]}" "$E2E_URL$3")
    code=${body##*$'\n'}
    body=${body%$'\n'*}
}

expect() { # description code token method path [body]
    local description=$1 expected=$2
    shift 2
    request "$@"
    if [ "$code" = "$expected" ]; then ok "$expected $description"; else ko "$description: expected $expected, got $code"; fi
}

check() { # description jq-condition, on the last body
    if jq -e "$2" >/dev/null 2>&1 <<<"$body"; then ok "$1"; else ko "$1"; fi
}

restart() { # [command to run while the server is stopped]
    docker stop -t 30 "$E2E_CONTAINER" >/dev/null
    "$@"
    docker start "$E2E_CONTAINER" >/dev/null
    for _ in $(seq 120); do
        [ "$(curl -s "$E2E_URL/health")" = Healthy ] && return
        sleep 1
    done
    echo "The server did not start again"
    exit 1
}

loops() { echo "/MusicExtender/Items/$1/Loops"; }
beats() { echo "/MusicExtender/Items/$1/Beats"; }

admin=$(sign_in "$E2E_ADMIN" "$E2E_ADMIN_PASSWORD")
editor=$(sign_in "$E2E_EDITOR" "$E2E_EDITOR_PASSWORD")
listener=$(sign_in "$E2E_LISTENER" "$E2E_LISTENER_PASSWORD")
unknown=00000000000000000000000000000001
new='{"Name":"Edited","Start":441000,"End":882000,"XfadeMs":20,"IsDefault":true}'

echo "Reading"
for user in admin editor listener; do
    expect "$user reads loops" 200 "${!user}" GET "$(loops "$ITEM_STATUSES")"
    check "every status is listed, only the accepted default is the default" '
        ([.Loops[].Status] == ["suggested", "accepted", "rejected", "accepted"]) and .HasBeats
        and ([.Loops[] | select(.IsDefault)] | length == 1 and .[0].Status == "accepted" and .[0].Score == 0.98)'
    expect "$user reads beats" 200 "${!user}" GET "$(beats "$ITEM_STATUSES")"
    check "beats have positions and downbeats" '.Tempo == 120 and .Positions[1] == .SampleRate / 2 and .Downbeats[0:3] == [0, 4, 8]'
done
expect "loops of the track with suggestions only" 200 "$listener" GET "$(loops "$ITEM_SUGGESTED")"
check "suggestions only: no default" '(.Loops | length == 2) and all(.Loops[]; .Status == "suggested" and (.IsDefault | not))'
expect "loops of the sidecar file without loop" 200 "$listener" GET "$(loops "$ITEM_BEATS_AND_TAGS")"
check "beats of the sidecar file and loop of the tags" '.HasBeats and (.Loops | length == 1) and .Loops[0].Id == "loop-1" and .Loops[0].StartSeconds == 10 and .Loops[0].EndSeconds == 40'
expect "beats without downbeats" 200 "$listener" GET "$(beats "$ITEM_BEATS_AND_TAGS")"
check "downbeats is an empty list" '.Downbeats == []'
expect "loops of the rescaled track" 200 "$listener" GET "$(loops "$ITEM_RESCALED")"
check "loop rescaled with a warning" '.Loops[0].StartSeconds == 10 and .Loops[0].EndSeconds == 40 and (.Warnings | length == 1)'
expect "beats of the rescaled track" 200 "$listener" GET "$(beats "$ITEM_RESCALED")"
check "beats rescaled" '.Positions[2] == .SampleRate'
expect "track without anything" 200 "$listener" GET "$(loops "$ITEM_NOTHING")"
check "no loop, no beats" '.Loops == [] and .HasBeats == false'
expect "beats of a track without beats" 204 "$listener" GET "$(beats "$ITEM_NOTHING")"
expect "batch, inaccessible tracks left out" 200 "$listener" GET "/MusicExtender/Loops?ids=$ITEM_STATUSES,$ITEM_PRIVATE,$unknown"
check "one track" 'length == 1'
for path in Loops Beats; do
    expect "$path without signing in" 401 "" GET "/MusicExtender/Items/$ITEM_STATUSES/$path"
    expect "$path of an unknown track" 404 "$admin" GET "/MusicExtender/Items/$unknown/$path"
    expect "$path of a private track, as admin" 200 "$admin" GET "/MusicExtender/Items/$ITEM_PRIVATE/$path"
    expect "$path of a private track, as editor" 404 "$editor" GET "/MusicExtender/Items/$ITEM_PRIVATE/$path"
done

echo "Settings"
for user in admin:true editor:true listener:false; do
    token=${user%:*}
    expect "$token reads the settings" 200 "${!token}" GET /MusicExtender/ClientSettings
    check "$token: CanEditLoops is ${user#*:}" ".CanEditLoops == ${user#*:} and .DefaultTargetMinutes > 0"
done
expect "the list of editors is not public" 403 "$editor" GET "/Plugins/$E2E_PLUGIN_ID/Configuration"

echo "Editing"
expect "without signing in" 401 "" PUT "$(loops "$ITEM_SUGGESTED")/e2e" "$new"
expect "listener cannot save" 403 "$listener" PUT "$(loops "$ITEM_SUGGESTED")/e2e" "$new"
expect "listener cannot save, even an invalid loop" 403 "$listener" PUT "$(loops "$ITEM_SUGGESTED")/e2e" '{'
expect "listener cannot delete" 403 "$listener" DELETE "$(loops "$ITEM_SUGGESTED")/e2e"
expect "editor cannot save on a private track" 404 "$editor" PUT "$(loops "$ITEM_PRIVATE")/e2e" "$new"
expect "editor cannot delete on a private track" 404 "$editor" DELETE "$(loops "$ITEM_PRIVATE")/e2e"
expect "editor saves" 200 "$editor" PUT "$(loops "$ITEM_SUGGESTED")/e2e" "$new"
check "accepted, manual, default, in Jellyfin" '.Loops[] | select(.Id == "e2e") | .Status == "accepted" and .Source == "manual" and .Origin == "database" and .IsDefault and .XfadeMs == 20'
expect "listener sees it" 200 "$listener" GET "$(loops "$ITEM_SUGGESTED")"
check "same loop" 'any(.Loops[]; .Id == "e2e" and .Name == "Edited")'
expect "editor deletes" 204 "$editor" DELETE "$(loops "$ITEM_SUGGESTED")/e2e"
expect "already deleted" 404 "$editor" DELETE "$(loops "$ITEM_SUGGESTED")/e2e"
expect "suggested refused" 400 "$editor" PUT "$(loops "$ITEM_SUGGESTED")/e2e" '{"Start":1,"End":44100,"Status":"suggested"}'
expect "rejected default refused" 400 "$editor" PUT "$(loops "$ITEM_SUGGESTED")/e2e" '{"Start":1,"End":44100,"Status":"rejected","IsDefault":true}'
expect "end before start refused" 400 "$editor" PUT "$(loops "$ITEM_SUGGESTED")/e2e" '{"Start":44100,"End":1}'
expect "end after the track refused" 400 "$editor" PUT "$(loops "$ITEM_SUGGESTED")/e2e" '{"Start":1,"End":999999999999}'
expect "invalid id refused" 400 "$editor" PUT "$(loops "$ITEM_SUGGESTED")/a%20b" "$new"

request "$listener" GET "$(loops "$ITEM_CLICK")"
default=$(jq -c '.Loops[0]' <<<"$body")
id=$(jq -r .Id <<<"$default")
expect "editor rejects the default loop of the file" 200 "$editor" PUT "$(loops "$ITEM_CLICK")/$id" "$(jq -c '{Start, End, Status: "rejected"}' <<<"$default")"
check "nothing left to play" 'all(.Loops[]; .IsDefault | not) and (.Loops[0] | .Status == "rejected" and .Origin == "database")'
expect "editor restores it" 204 "$editor" DELETE "$(loops "$ITEM_CLICK")/$id"
expect "restored" 200 "$editor" GET "$(loops "$ITEM_CLICK")"
check "the loop of the file is back" '.Loops[0] | .Status == "accepted" and .Origin == "file" and .IsDefault and .Score == 1'
expect "a loop of the file cannot be deleted" 409 "$editor" DELETE "$(loops "$ITEM_CLICK")/$id"

echo "Sidecar file with mistakes"
sidecar="$E2E_DIR/music/nothing.loops.json"
cat >"$sidecar" <<'JSON'
{"loops":[{"start":1,"end":44100,"score":1e999},{"id":"loop-1","start":"x","end":2},{"id":"loop-2","start":2,"end":44100,"xfadeMs":-5}],
 "beats":{"tempo":1e999,"positions":[1,2]}}
JSON
expect "batch with that track" 200 "$listener" GET "/MusicExtender/Loops?ids=$ITEM_NOTHING,$ITEM_CLICK"
check "both tracks, with the loops that can be read" 'length == 2 and (.[0].Loops | map([.Id, .Start, .XfadeMs, .Score]) == [["loop-1", 1, 0, null], ["loop-2", 2, 0, null]]) and (.[0].Warnings | length == 4)'
expect "beats of that track" 200 "$listener" GET "$(beats "$ITEM_NOTHING")"
check "without tempo" '.Tempo == null and .Positions == [1, 2]'
rm "$sidecar"
expect "without the sidecar file" 200 "$listener" GET "$(loops "$ITEM_NOTHING")"
check "no loop any more" '.Loops == [] and .Warnings == []'

echo "Web files"
page=$(curl -sS --compressed "$E2E_URL/web/")
version=$(sed -n 's/.*MusicExtender\/client\.js?v=\([0-9a-f]*\)".*/\1/p' <<<"$page" | head -1)
if [ -n "$version" ]; then ok "index.html loads client.js, version $version"; else body="$page"; ko "client.js is not in index.html"; fi
headers=$(curl -sS -D - -o /dev/null "$E2E_URL/MusicExtender/client.js?v=$version")
if grep -qi '^cache-control: public, max-age=604800' <<<"$headers" && grep -qi '^content-type: application/javascript' <<<"$headers"; then
    ok "client.js is cached for long"
else
    body="$headers"; ko "headers of client.js"
fi
etag=$(sed -n 's/^[Ee][Tt]ag: \(.*\)/\1/p' <<<"$headers" | tr -d '\r')
code=$(curl -sS -o /dev/null -w '%{http_code}' -H "If-None-Match: $etag" "$E2E_URL/MusicExtender/Assets/client.js")
body="$code"
if [ "$code" = 304 ]; then ok "304 unchanged file without version"; else ko "ETag $etag"; fi
expect "same file under Assets" 200 "" GET /MusicExtender/Assets/client.js
for path in missing.js ../Configuration/configPage.html %2e%2e/Configuration/configPage.html ..%2f..%2fetc/passwd vendor%2f..%2fclient.js /etc/passwd ""; do
    expect "Assets/$path" 404 "" GET "/MusicExtender/Assets/$path"
done

echo "Restart"
expect "editor saves before the restart" 200 "$editor" PUT "$(loops "$ITEM_NOTHING")/e2e" "$new"
restart
expect "after a restart" 200 "$listener" GET "$(loops "$ITEM_NOTHING")"
check "the loop is still there" '.Loops | length == 1 and .[0].Id == "e2e" and .[0].IsDefault'

echo "Import of loops.json"
write_legacy() {
    cat >"$data/loops.json" <<JSON
{"Version":1,"Tracks":[{"ItemId":"$(python3 -c "import uuid; print(uuid.UUID('$ITEM_NOTHING'))")","Path":"/music/nothing.m4a","FileLastWriteUtc":"2026-11-01T10:00:00Z","SidecarLastWriteUtc":null,"SampleRate":44100,"TotalSamples":1000000,"FileSource":"None","FileLoops":[],"DatabaseLoops":[{"Id":"e2e","Name":"Older","Start":1,"End":44100,"XfadeMs":0,"Source":"Manual","Score":null,"IsDefault":true,"Origin":"Database"},{"Id":"e2e-imported","Name":"Imported","Start":44100,"End":441000,"XfadeMs":7,"Source":"Manual","Score":null,"IsDefault":true,"Origin":"Database"}],"Warnings":[]}]}
JSON
}
restart write_legacy
expect "after the import" 200 "$listener" GET "$(loops "$ITEM_NOTHING")"
check "imported loop added, stored one kept" '(.Loops | map(.Id) == ["e2e", "e2e-imported"]) and .Loops[0].Name == "Edited" and .Loops[0].IsDefault and .Loops[1].XfadeMs == 7'
body=$(ls "$data")
if [ ! -e "$data/loops.json" ] && ls "$data"/loops.json.imported-* >/dev/null 2>&1; then ok "loops.json was renamed"; else ko "loops.json was not renamed"; fi
expect "clean up" 204 "$editor" DELETE "$(loops "$ITEM_NOTHING")/e2e-imported"

echo "Unusable database"
kept=$(mktemp -d)
newer() { cp "$data"/musicextender.db* "$kept/"; python3 -c "import sqlite3; c = sqlite3.connect('$data/musicextender.db'); c.execute('PRAGMA user_version = 99'); c.commit(); c.close()"; sum=$(cksum <"$data/musicextender.db"); }
restart newer
expect "database of a later version: reading" 503 "$listener" GET "$(loops "$ITEM_NOTHING")"
check "the reason is given" '.detail | contains("later version")'
expect "database of a later version: writing" 503 "$editor" PUT "$(loops "$ITEM_NOTHING")/e2e" "$new"
expect "the rest of the server works" 200 "$listener" GET /MusicExtender/ClientSettings
body="$sum"
damage() {
    if [ "$(cksum <"$data/musicextender.db")" = "$sum" ]; then ok "database of a later version left untouched"; else ko "database of a later version modified"; fi
    rm -f "$data"/musicextender.db*
    echo "damaged" >"$data/musicextender.db"
}
restart damage
expect "damaged database: a new one is used" 200 "$listener" GET "$(loops "$ITEM_STATUSES")"
check "loops of the files are read again" '.Loops | length == 4'
body=$(ls "$data")
if [ "$(cat "$data"/musicextender.db.corrupt-* 2>/dev/null)" = damaged ]; then ok "the damaged file was kept"; else ko "the damaged file was not kept"; fi
restore() { rm -f "$data"/musicextender.db*; cp "$kept"/musicextender.db* "$data/"; rm -r "$kept"; }
restart restore
expect "original database put back" 200 "$listener" GET "$(loops "$ITEM_NOTHING")"
check "with its loop" '.Loops | map(.Id) == ["e2e"]'
damage_tracks() { # erases the first page of the table that holds what was read from the files
    python3 - "$data/musicextender.db" <<'PY'
import sqlite3
import sys

database = sqlite3.connect(sys.argv[1])
database.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
size = database.execute("PRAGMA page_size").fetchone()[0]
page = database.execute("SELECT rootpage FROM sqlite_schema WHERE name = 'tracks'").fetchone()[0]
database.close()
with open(sys.argv[1], "r+b") as file:
    file.seek((page - 1) * size)
    file.write(bytes(size))
PY
}
rm -f "$data"/musicextender.db.corrupt-*
restart damage_tracks
expect "partly damaged database: reading" 200 "$listener" GET "$(loops "$ITEM_NOTHING")"
check "the loop created in Jellyfin was recovered" '.Loops | length == 1 and .[0].Id == "e2e" and .[0].Name == "Edited" and .[0].IsDefault'
body=$(ls "$data")
if ls "$data"/musicextender.db.corrupt-* >/dev/null 2>&1; then ok "the damaged file was kept"; else ko "the damaged file was not kept"; fi
expect "clean up" 204 "$editor" DELETE "$(loops "$ITEM_NOTHING")/e2e"

echo
echo "$passed passed, $failed failed"
[ "$failed" = 0 ]

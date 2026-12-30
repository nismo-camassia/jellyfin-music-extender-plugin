#!/usr/bin/env python3
"""Start a disposable Jellyfin 12.4 server with the plugin, users and tracks covering every case of the loop format.

    MUSIC_SOURCE=/path/to/some/music tests/e2e/setup.py          # create or update the server
    MUSIC_SOURCE=/path/to/some/music tests/e2e/setup.py --reset  # start again from nothing
    docker rm -f mx-e2e-jellyfin                                 # remove it (its data stays in dev/e2e)

MUSIC_SOURCE is only read: a few tracks (FLAC, ALAC .m4a, MP3) are copied to dev/e2e/music, with sidecar files made
here. Their loops and beats are arbitrary, except those of click.flac, a generated track whose loop is seamless and
whose beats are exact. Addresses, passwords and item ids are written to dev/e2e/e2e.env, used by check_api.sh.

Needs Docker, the .NET SDK and Python 3.9+, no package. Other settings: SKIP_BUILD=1, and E2E_DIR,
E2E_PORT and E2E_CONTAINER to have several servers at the same time.
"""

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CONTAINER = os.environ.get("E2E_CONTAINER", "mx-e2e-jellyfin")
IMAGE = "jellyfin/jellyfin:12.4"
PORT = os.environ.get("E2E_PORT", "8097")
URL = f"http://localhost:{PORT}"
PLUGIN_ID = "64ae1a84c9724eac9895bd996c9445b8"

# Throwaway accounts of a local test server.
ADMIN = ("e2e-admin", "e2e-admin-password")
EDITOR = ("e2e-editor", "e2e-editor-password")        # not an administrator, allowed to edit loops
LISTENER = ("e2e-listener", "e2e-listener-password")  # may only listen


def main_checkout():
    """Test data lives in the main checkout, even when this script is run from a git worktree."""
    git_dir = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        check=True, capture_output=True, text=True).stdout.strip()
    return Path(git_dir).parent


E2E = Path(os.environ.get("E2E_DIR") or main_checkout() / "dev" / "e2e").resolve()
MUSIC = E2E / "music"
PRIVATE = E2E / "private"


# ---------------------------------------------------------------- tracks

def ffmpeg(tool, *args):
    """Runs the ffmpeg or ffprobe of the Jellyfin image on the test folder, mounted on /e2e."""
    return subprocess.run(
        ["docker", "run", "--rm", "--name", f"mx-e2e-{tool}", "--network", "none", "-v", f"{E2E}:/e2e",
         "--entrypoint", f"/usr/lib/jellyfin-ffmpeg/{tool}", IMAGE, "-v", "error", *args],
        check=True, capture_output=True, text=True).stdout


def probe(path):
    out = json.loads(ffmpeg("ffprobe", "-select_streams", "a:0", "-show_entries", "stream=sample_rate,duration,codec_name:format=duration",
                            "-of", "json", in_container(path)))
    stream = out["streams"][0]
    return int(stream["sample_rate"]), float(stream.get("duration") or out["format"]["duration"]), stream["codec_name"]


def in_container(path):
    return "/e2e/" + path.relative_to(E2E).as_posix()


def pick(source, extension, count, min_size):
    """The smallest tracks of a format, except short ones."""
    files = sorted((p for p in source.rglob("*" + extension) if p.is_file() and p.stat().st_size > min_size),
                   key=lambda p: (p.stat().st_size, str(p)))
    if len(files) < count:
        sys.exit(f"MUSIC_SOURCE needs at least {count} {extension} files over {min_size} bytes")
    return files[:count]


def write_sidecar(track, document):
    document = {"version": 1, "generator": {"name": "music-extender-e2e", "version": "1"}, **document}
    track.with_suffix(".loops.json").write_text(json.dumps(document, indent=1), encoding="utf-8")


def grid(rate, duration, downbeats=True):
    """A regular 120 BPM grid."""
    beats = {"tempo": 120.0, "positions": [round(i * rate / 2) for i in range(int(duration * 2))]}
    if downbeats:
        beats["downbeats"] = list(range(0, len(beats["positions"]), 4))
    return beats


def loop(rate, start, end, **fields):
    start, end = round(start * rate), round(end * rate)
    return {"id": f"auto-{start}-{end}", "start": start, "end": end, "source": "auto", **fields}


def make_tracks():
    source = Path(os.environ.get("MUSIC_SOURCE") or sys.exit("Set MUSIC_SOURCE to a folder of music")).resolve()
    MUSIC.mkdir(parents=True)
    PRIVATE.mkdir(parents=True)
    flac = pick(source, ".flac", 3, 15_000_000)
    m4a = pick(source, ".m4a", 2, 15_000_000)
    mp3 = pick(source, ".mp3", 2, 4_000_000)

    # Every status, and beats.
    statuses = MUSIC / "statuses.flac"
    shutil.copyfile(flac[0], statuses)
    rate, d, _ = probe(statuses)
    write_sidecar(statuses, {"sampleRate": rate, "beats": grid(rate, d), "loops": [
        loop(rate, d * .1, d * .5, score=.91, status="suggested"),
        loop(rate, d * .2, d * .7, score=.98, status="accepted", default=True),
        loop(rate, d * .3, d * .6, score=.88, status="rejected"),
        {"id": "by-hand", "name": "By hand", "start": rate, "end": rate * 20, "xfadeMs": 30, "source": "manual"}]})

    # Nothing to play until a suggestion is validated.
    suggested = MUSIC / "suggested.m4a"
    shutil.copyfile(m4a[0], suggested)
    rate, d, codec = probe(suggested)
    print(f"suggested.m4a is {codec}")
    write_sidecar(suggested, {"sampleRate": rate, "beats": grid(rate, d), "loops": [
        loop(rate, d * .1, d * .6, score=.93, status="suggested"),
        loop(rate, d * .2, d * .8, score=.86, status="suggested")]})

    # Beats without loop in the sidecar file, which must not hide the loop of the tags. No downbeats.
    beats_only = MUSIC / "beats-and-tags.mp3"
    tagged = MUSIC / "tags.mp3"
    for original, copy in ((mp3[0], beats_only), (mp3[1], tagged)):
        temporary = MUSIC / "temporary.mp3"
        shutil.copyfile(original, temporary)
        rate, d, _ = probe(temporary)
        ffmpeg("ffmpeg", "-i", in_container(temporary), "-map", "0:a", "-map_metadata", "-1", "-c", "copy",
               "-metadata", f"title={copy.stem}", "-metadata", f"LOOPSTART={rate * 10}", "-metadata", f"LOOPLENGTH={rate * 30}",
               in_container(copy))
        temporary.unlink()
        if copy is beats_only:
            write_sidecar(copy, {"sampleRate": rate, "beats": grid(rate, d, downbeats=False), "loops": []})

    # Sidecar file written for another sample rate: everything is rescaled.
    rescaled = MUSIC / "rescaled.flac"
    shutil.copyfile(flac[1], rescaled)
    rate, d, _ = probe(rescaled)
    write_sidecar(rescaled, {"sampleRate": rate // 2, "beats": grid(rate // 2, d),
                             "loops": [loop(rate // 2, 10, 40, score=.99, status="accepted", default=True)]})

    shutil.copyfile(m4a[1], MUSIC / "nothing.m4a")

    # A melody of 8 beats at 120 BPM: a loop from 8 s to 40 s is seamless to the sample.
    click = MUSIC / "click.flac"
    ffmpeg("ffmpeg", "-f", "lavfi", "-i",
           "aevalsrc='0.6*sin(2*PI*(440+110*mod(floor(t*2),8))*t)*exp(-12*mod(t,0.5))':s=44100:d=60",
           "-metadata", "title=Click 120 BPM", in_container(click))
    write_sidecar(click, {"sampleRate": 44100, "beats": grid(44100, 60), "loops": [
        loop(44100, 8, 40, score=1.0, status="accepted", default=True),
        loop(44100, 4, 20.013, score=.9, status="suggested")]})

    # In a library the two other users cannot open.
    private = PRIVATE / "private.flac"
    shutil.copyfile(flac[2], private)
    rate, _, _ = probe(private)
    write_sidecar(private, {"sampleRate": rate, "loops": [loop(rate, 1, 20, score=.97)], "beats": grid(rate, 20)})


# ---------------------------------------------------------------- server

def build_plugin():
    env = dict(os.environ)
    dotnet = shutil.which("dotnet") or str(Path.home() / ".dotnet" / "dotnet")
    env.setdefault("DOTNET_ROOT", str(Path(dotnet).resolve().parent))
    # "publish" does not replace a file by an older one, e.g. when changing branch or worktree.
    for old in (E2E / "plugin").glob("Jellyfin.Plugin.MusicExtender.*"):
        old.unlink()
    subprocess.run([dotnet, "publish", str(REPO / "Jellyfin.Plugin.MusicExtender"), "-c", "Debug", "-o", str(E2E / "plugin"), "-v", "quiet"],
                   check=True, env=env)


def start_container():
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True, check=False)
    subprocess.run(["docker", "run", "-d", "--name", CONTAINER, "--memory", "2g", "-p", f"127.0.0.1:{PORT}:8096",
                    "-v", f"{E2E / 'config'}:/config", "-v", f"{E2E / 'cache'}:/cache",
                    "-v", f"{E2E / 'plugin'}:/config/plugins/MusicExtender",
                    "-v", f"{MUSIC}:/music:ro", "-v", f"{PRIVATE}:/private:ro", IMAGE], check=True, stdout=subprocess.DEVNULL)


def call(method, path, body=None, token=None):
    authorization = 'MediaBrowser Client="e2e", Device="e2e", DeviceId="e2e-setup", Version="1"'
    if token:
        authorization += f', Token="{token}"'
    request = urllib.request.Request(URL + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": authorization, "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        content = response.read()
        return json.loads(content) if content and "json" in response.headers.get("Content-Type", "") else None


def wait_for(what, test, seconds=180):
    """Waits until a test gives something. Exits with a message if it never does, or returns None without message."""
    end = time.time() + seconds
    while time.time() < end:
        try:
            result = test()
            if result:
                return result
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            pass
        time.sleep(1)
    if what:
        sys.exit(f"Timeout: {what}")
    return None


def sign_in(account):
    result = call("POST", "/Users/AuthenticateByName", {"Username": account[0], "Pw": account[1]})
    return result["AccessToken"], result["User"]


def first_start():
    """The setup wizard."""
    call("POST", "/Startup/Configuration", {"UICulture": "en-US", "MetadataCountryCode": "US", "PreferredMetadataLanguage": "en"})
    call("GET", "/Startup/User")
    call("POST", "/Startup/User", {"Name": ADMIN[0], "Password": ADMIN[1]})
    call("POST", "/Startup/RemoteAccess", {"EnableRemoteAccess": True, "EnableAutomaticPortMapping": False})
    call("POST", "/Startup/Complete")


def add_library(token, name, path):
    # No metadata provider: nothing about the tracks is sent to the internet.
    types = [{"Type": t, "MetadataFetchers": [], "MetadataFetcherOrder": [], "ImageFetchers": [], "ImageFetcherOrder": []}
             for t in ("MusicAlbum", "MusicArtist", "Audio")]
    call("POST", f"/Library/VirtualFolders?name={name}&collectionType=music&refreshLibrary=false",
         {"LibraryOptions": {"PathInfos": [{"Path": path}], "EnableInternetProviders": False, "TypeOptions": types}}, token)


def server_info():
    """What the server says about itself, once it is really started: another one answers meanwhile, then stops."""
    with urllib.request.urlopen(URL + "/health", timeout=5) as response:
        return call("GET", "/System/Info/Public") if response.read() == b"Healthy" else None


def configure():
    if not wait_for("the server does not start", server_info)["StartupWizardCompleted"]:
        wait_for("the setup wizard is not ready", lambda: call("GET", "/Startup/Configuration"))
        first_start()

    token, _ = sign_in(ADMIN)
    if not call("GET", "/Library/VirtualFolders", token=token):
        add_library(token, "Music", "/music")
        add_library(token, "Private", "/private")

    users = {u["Name"]: u for u in call("GET", "/Users", token=token)}
    music_id = next(f["ItemId"] for f in call("GET", "/Library/VirtualFolders", token=token) if f["Name"] == "Music")
    for name, password in (EDITOR, LISTENER):
        if name not in users:
            users[name] = call("POST", "/Users/New", {"Name": name, "Password": password}, token)
        policy = users[name]["Policy"] | {"EnableAllFolders": False, "EnabledFolders": [music_id]}
        call("POST", f"/Users/{users[name]['Id']}/Policy", policy, token)

    configuration = call("GET", f"/Plugins/{PLUGIN_ID}/Configuration", token=token)
    configuration["LoopEditorUserIds"] = [users[EDITOR[0]]["Id"]]
    call("POST", f"/Plugins/{PLUGIN_ID}/Configuration", configuration, token)

    expected = len([p for folder in (MUSIC, PRIVATE) for p in folder.iterdir() if p.suffix != ".json"])

    def scanned():
        items = call("GET", "/Items?recursive=true&includeItemTypes=Audio&fields=Path,MediaStreams", token=token)["Items"]
        return items if len(items) == expected and all(i.get("MediaStreams") for i in items) else None

    for _ in range(10):
        # Asked again if needed: a request made while the scan of the server start is running can be lost.
        if not scanned():
            call("POST", "/Library/Refresh", token=token)
        items = wait_for(None, scanned, seconds=15)
        if items:
            return items
    sys.exit("The library scan did not find every track")


def write_env(items):
    lines = [f"E2E_URL={URL}", f"E2E_DIR={E2E}", f"E2E_CONTAINER={CONTAINER}", f"E2E_PLUGIN_ID={PLUGIN_ID}"]
    for key, account in (("ADMIN", ADMIN), ("EDITOR", EDITOR), ("LISTENER", LISTENER)):
        lines += [f"E2E_{key}={account[0]}", f"E2E_{key}_PASSWORD={account[1]}"]
    for item in sorted(items, key=lambda i: i["Path"]):
        lines.append(f"ITEM_{Path(item['Path']).stem.upper().replace('-', '_')}={item['Id']}")
    (E2E / "e2e.env").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def main():
    if "--reset" in sys.argv[1:]:
        subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True, check=False)
        for folder in ("config", "cache", "music", "private", "reference"):
            shutil.rmtree(E2E / folder, ignore_errors=True)
    for folder in ("config", "cache", "plugin"):
        (E2E / folder).mkdir(parents=True, exist_ok=True)
    if not MUSIC.exists():
        make_tracks()
    if not os.environ.get("SKIP_BUILD"):
        build_plugin()
    start_container()
    write_env(configure())


if __name__ == "__main__":
    main()

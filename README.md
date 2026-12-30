# Jellyfin Music Extender

A Jellyfin plugin to extend a track (A-B repeat) until a chosen duration is reached: 5, 10, 15 minutes… Loops are read from the metadata in the file, or from a companion file in jellyfin metadata folder.

![The listening time menu in the Jellyfin web player](docs/images/extend-menu.webp)

**Status: prototype.** Versions `0.x` are early builds for testing: expect rough edges, and please report what you find in the [issues](https://github.com/nismo-camassia/jellyfin-music-extender-plugin/issues).

## Installation

The plugin targets **Jellyfin 12.4** and must be installed manually for now:

1. Download `music-extender-X.Y.Z.zip` from the [releases](https://github.com/nismo-camassia/jellyfin-music-extender-plugin/releases).
2. Unzip it into `<Jellyfin data>/plugins/MusicExtender/`, e.g. `/config/plugins/MusicExtender/` with Docker.
3. Restart Jellyfin. The version is shown in *Dashboard → Plugins*.

## Usage

Play a track that has loop points, then use the clock button next to *Repeat* in the player and pick a listening time. The track loops until that time is reached, then plays to its end and the queue goes on.

Loop points are read from the file's tags (`LOOPSTART`/`LOOPLENGTH`, or a `LOOPS` JSON tag) or from a `.loops.json` sidecar file: see the [loop data format](docs/loop-format.md). The *Music Extender → Index loop points* scheduled task reads them; it runs at server startup and every 12 hours.

*Customize…*, in the same menu, opens the **loop editor** on the track being played. It lists its loops: the one in use, the suggestions waiting for a validation, the rejected ones. Pick one, or create one, to place A and B on the waveform:

- drag the markers, type a time (`1:23.456`), or use the arrow keys (1 ms, 10 ms with Shift, one sample with Alt);
- *Magnet* snaps the markers you drag to the beats, when they are known; *Lock* moves A and B together;
- *Transition* plays the jump from B to A, *Loop* repeats it;
- then update the loop, save a copy, reject it, or export it as a JSON file.

The transition you hear in the editor is exact to the sample. The player is not as precise yet: a very short cut can remain there.

Administrators can edit loops, and so can the users ticked in *Dashboard → Plugins → Music Extender*. Others can open the editor and listen, but not save. Loops can also be changed through the [API](docs/architecture.md#api-rest-api-4). These changes apply to everybody and never modify the music files: they are kept in `<Jellyfin data>/musicextender/musicextender.db`, which is worth including in your backups.

The plugin does not detect loops by itself, however the project holds the `pymusiclooper` program (generously [provided by arkrow](https://github.com/arkrow/PyMusicLooper)) to detect loops. The `tools/pymusiclooper/detect_library.py` can help you generate a first index of loops of any files you want, that can be added to your jellyfin media folder.

To index a whole library, use the [scanner](scanner/README.md): a container image that finds the loops and the beats of each track, and writes them in `.loops.json` files next to the music.

# Development

## Requirements

- [.NET 10 SDK](https://dotnet.microsoft.com/download/dotnet/10.0)
- Docker Desktop, for the local test server
- Optionally Python 3 for the `pymusiclooper` app

The plugin targets **Jellyfin 12.4**.

## Local test server

```sh
# 1. Build the plugin into artifacts/plugin
dotnet publish Jellyfin.Plugin.MusicExtender -c Debug -o artifacts/plugin

# 2. Start the test server (http://localhost:8096)
#    MUSIC_DIR is the music folder (can be mounted read-only)
MUSIC_DIR=/path/to/music docker compose up -d

# 3. After each new build
docker compose restart
```

Instead of passing `MUSIC_DIR` every time, you can set it once in a `.env` file at the root of the repository (not versioned):

```sh
MUSIC_DIR=C:/Users/me/Music
```

The test server data lives in `dev/`, which is not versioned. Companions files are stored here. To start over:

```sh
docker compose down
rm -rf dev
docker compose up -d   # the setup wizard runs again
```

The built plugin (`artifacts/`) and your music are left untouched.

### Test library with loops

The `dev/loops` folder, which holds the tagged copies produced by the tools in `tools/pymusiclooper`, is mounted read-only on `/loops-test`. To let Jellyfin see it, create a **Music** library pointing to `/loops-test` in the dashboard. The *Music Extender → Index loop points* task then reads the loops. It also runs at server startup and every 12 hours.

To fill it from your own music, detect loops for a whole folder (`MUSIC_DIR`) with PyMusicLooper. Each file is copied to `dev/loops/library/` with a `.loops.json` sidecar holding the 3 best candidates, and a summary goes to `dev/loops/library/detection.tsv`. Your files are not modified. Count about 20 s per track:

```sh
docker compose --profile tools build pymusiclooper
docker compose run --rm -T --entrypoint python pymusiclooper /opt/tools/detect_library.py /music /work/library --jobs 3
```

To try the web player, play a track of that library and use the clock button next to *Repeat*.

## Tests

```sh
dotnet test
node --test tests/web/*.test.js   # calculations of the loop editor, needs Node.js
```

The audio test files are in `tests/Jellyfin.Plugin.MusicExtender.Tests/Fixtures`. The command to regenerate them is at the top of `tools/fixtures/make_fixtures.py`.

To check the plugin on a real Jellyfin server, with several users (needs Docker, Python 3.9+, curl and jq):

```sh
# Disposable server on http://localhost:8097. A few tracks are copied from MUSIC_SOURCE, which is only read.
MUSIC_SOURCE=/path/to/music tests/e2e/setup.py

# Call every route as each user, restart, import, damage the database…
tests/e2e/check_api.sh

# Use the loop editor in Chromium and Firefox (in a container of about 4 GB, built the first time)
tests/e2e/check_editor.sh
```

The addresses, passwords and item ids are written to `dev/e2e/e2e.env`. Run `setup.py` again after a change to rebuild the plugin, or with `--reset` to start from nothing.

## Continuous integration

On every push to a branch, the [`.github/workflows/build.yaml`](.github/workflows/build.yaml) workflow builds the plugin, runs the tests and publishes a `music-extender-<version>` artifact containing the DLL. Its version is `0.1.0.<run number>`.

Pull request titles must follow [Conventional Commits](https://www.conventionalcommits.org/) (`feat: …`, `fix(api): …`), which [`.github/workflows/pr-title.yaml`](.github/workflows/pr-title.yaml) checks.

## Releases

Pushing a `vX.Y.Z` tag runs [`.github/workflows/release.yaml`](.github/workflows/release.yaml): it tests and builds the plugin with that version, then publishes a GitHub release with `music-extender-X.Y.Z.zip` attached and notes generated from the merged pull requests.

```sh
git tag v0.2.0
git push origin v0.2.0
```

Versions below `1.0.0` are prototypes, published as pre-releases.

## Documentation

- [Loop data format](docs/loop-format.md): tags, sidecar file and reading order.
- [Code architecture](docs/architecture.md): how the plugin is organized, the API and the tests.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

GPLv3, like the Jellyfin plugin template.

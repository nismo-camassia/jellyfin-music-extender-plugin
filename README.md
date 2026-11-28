# Jellyfin Music Extender

*English · [Français](README.fra.md)*

A Jellyfin plugin that stores loop points for audio tracks, so that the web player can repeat them (A-B repeat) until a chosen duration is reached: 5, 10, 15 minutes…

Background and design: see [issue #1](https://github.com/nismo-camassia/jellyfin-music-extender-plugin/issues/1).

## Requirements

- [.NET 10 SDK](https://dotnet.microsoft.com/download/dotnet/10.0)
- Docker Desktop, for the local test server

The plugin targets **Jellyfin 12.4**.

## Development

```sh
# 1. Build the plugin into artifacts/plugin
dotnet publish Jellyfin.Plugin.MusicExtender -c Debug -o artifacts/plugin

# 2. Start the test server (http://localhost:8096)
#    MUSIC_DIR is the music folder, mounted read-only on /music
MUSIC_DIR=/path/to/music docker compose up -d

# 3. After each new build
docker compose restart
```

Instead of passing `MUSIC_DIR` every time, you can set it once in a `.env` file at the root of the repository (not versioned):

```sh
MUSIC_DIR=C:/Users/me/Music
```

The test server data lives in `dev/`, which is not versioned. To start over:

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
```

The audio test files are in `tests/Jellyfin.Plugin.MusicExtender.Tests/Fixtures`. The command to regenerate them is at the top of `tools/fixtures/make_fixtures.py`.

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

**Installing the plugin on a Jellyfin 12.4 server:**
1. Download `music-extender-X.Y.Z.zip` from the [releases](https://github.com/nismo-camassia/jellyfin-music-extender-plugin/releases).
2. Unzip it into `<Jellyfin data>/plugins/MusicExtender/`, e.g. `/config/plugins/MusicExtender/` with Docker.
3. Restart Jellyfin. The version is shown in *Dashboard → Plugins*.

## Documentation

- [Loop data format](docs/loop-format.md): tags, sidecar file and reading order.
- [Code architecture](docs/architecture.md): how the plugin is organized, the API and the tests.

## License

GPLv3, like the Jellyfin plugin template.

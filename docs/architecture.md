# Code architecture

This document describes the state of v1: the data format (#3), storage and API (#4), indexing (#5) and the first version of the web player (#7). Automatic detection (#6) and the editor (#8) will come next.

## Overview

```
                      ┌─────────────────────────── Plugin (Jellyfin.Plugin.MusicExtender) ───────────────────────────┐
                      │                                                                                              │
 jellyfin-web ──HTTP──┼─► Api/LoopsController ──┐                                                                    │
 (Web/client.js, #7)  │                          ├─► LoopIndexer ──► Formats/LoopFileReader ──► audio file (read only) │
 Dashboard ───────────┼─► Tasks/IndexLoopsTask ──┘        │               ├─ LoopDocument   (LOOPS tag, .loops.json)  │
 (scheduled tasks)    │                                   │               └─ LegacyLoopTags (LOOPSTART/LOOPLENGTH…)    │
                      │                                   ▼                                                          │
                      │                          Storage/ILoopStore ──► JsonLoopStore ──► /config/data/musicextender/  │
                      │                                                                         loops.json             │
                      └──────────────────────────────────────────────────────────────────────────────────────────────┘
```

**The plugin reads audio files but never modifies them** (see the principle in #6). Everything created in Jellyfin goes into the plugin's storage.

## Folders

### `Loops/`: the model
The data used everywhere, with no dependency on Jellyfin.

| File | Role |
|---|---|
| `LoopPoint.cs` | A loop: `Start`/`End` in samples, `XfadeMs`, `Source` (manual/auto), `Score`, `IsDefault`, `Origin`. |
| `TrackLoops.cs` | Everything stored for a track: path, file dates, sample rate, **two loop lists** (`FileLoops` read from the file, `DatabaseLoops` created in Jellyfin) and warnings. `GetEffectiveLoops()` merges both lists. |
| `LoopEnums.cs` | `LoopSource` (manual/auto), `LoopOrigin` (file/database), `LoopFileSource` (sidecar/JSON tag/legacy tags). |

**Why two lists?** Re-indexing a file replaces `FileLoops` but **never** touches `DatabaseLoops`. A loop created in Jellyfin with the same `Id` as a loop from the file **replaces** it when displayed: this is how a file's loop is "corrected" without modifying the file.

### `Formats/`: reading files
It implements the [loop-format.md](loop-format.md) specification.

| File | Role |
|---|---|
| `LoopFileReader.cs` | Entry point. Reads the file with **ATL** (provided by Jellyfin), then looks for loops in order: sidecar file, then `LOOPS` tag, then legacy tags. Validates the loops (no end past the duration of the file). |
| `LoopDocument.cs` | Reads the JSON document (`LOOPS` tag and `.loops.json`). Handles the version and **rescales positions** if the document was written for another sample rate. |
| `LegacyLoopTags.cs` | Reads `LOOPSTART`/`LOOP_START`, `LOOPLENGTH`/`LOOP_LENGTH`, `LOOPEND`/`LOOP_END`. An integer is a number of samples, a decimal is a duration in seconds. |
| `AudioInfo.cs` | Sample rate and duration known by Jellyfin (see below). |
| `LoopFileContent.cs` | The result of a read. |

ATL exposes custom tags under the same name whatever the format (Vorbis comments, MP3 `TXXX` frames, iTunes atoms in M4A), so a single reading code serves every format. This was checked on the test files.

**Sample rate and duration come first from Jellyfin** (`AudioInfo`, from the ffprobe analysis done at library scan), and ATL is only a fallback. ATL returns a sample rate of 0 for some real ALAC `.m4a` files (seen on the *Persona 5 Scramble* album), whose MP4 header stores the rate as a plain integer instead of 16.16 fixed point, whereas ffprobe decodes files exactly like playback does.

### `Storage/`: storage
| File | Role |
|---|---|
| `ILoopStore.cs` | The storage interface. The rest of the code only depends on it. |
| `JsonLoopStore.cs` | v1 implementation: everything in memory, saved to **one JSON file** (`<Jellyfin data>/musicextender/loops.json`). Writes go through a temporary file, so a crash never leaves a half-written file. An unreadable file is set aside (`.corrupt-…`) instead of being overwritten. |

The JSON file is enough for tens of thousands of tracks and needs no dependency. If needed, it can be replaced by SQLite (also provided by Jellyfin) by writing another `ILoopStore` implementation.

### `LoopIndexer.cs`: the central service
Both the API and the scheduled task go through it.
- `GetOrIndex(itemId, path, audioInfo)`: returns the loops of a track. It reads the file again **only if** the audio file or its sidecar file has changed (modification dates), so the API works even before the task's first run. Jellyfin's audio information is only fetched when a file is actually read.
- `IndexAllAsync(...)`: goes through every track of the libraries. It is incremental, and saves the store every 500 files read.
- **It re-attaches loops by file path**: if a track's Jellyfin id changes (rebuilt library), its loops are found by path and attached to the new id (see #4).
- **It repairs entries stored without a sample rate** as soon as Jellyfin can provide it.
- `UpsertDatabaseLoop` / `RemoveDatabaseLoop`: changes made in Jellyfin. There can be only one default loop.

### `Api/`: REST API (#4)
| Method | Route | Access | Role |
|---|---|---|---|
| GET | `/MusicExtender/Items/{itemId}/Loops` | signed-in user with access to the track | Loops of a track |
| GET | `/MusicExtender/Loops?ids=a,b,c` | same | Loops of several tracks (a play queue), 500 at most |
| PUT | `/MusicExtender/Items/{itemId}/Loops/{loopId}` | **admin** | Create or replace a loop (in Jellyfin only) |
| DELETE | `/MusicExtender/Items/{itemId}/Loops/{loopId}` | **admin** | Delete a loop created in Jellyfin. Returns `409` for a loop from the file. |

Each loop is returned **in samples, seconds and Jellyfin ticks** (the 100 ns unit of playback positions), with the sample rate of the file, so the web player has no conversion to do.

Access is checked by `ILibraryManager.GetItemById<Audio>(id, userId)`, which applies Jellyfin's permissions (allowed libraries, parental control). An inaccessible track returns `404`, like a missing one.

Writes are restricted to admins for now. Who may edit loops is an open question of #8.

### `Web/`: the web player (#7)
| File | Role |
|---|---|
| `ScriptInjectionStartupFilter.cs` | Puts `ScriptInjectionMiddleware` at the start of Jellyfin's HTTP pipeline (an ASP.NET Core `IStartupFilter`, registered by `PluginServiceRegistrator`). |
| `ScriptInjectionMiddleware.cs` | When `{baseUrl}/web/` or `{baseUrl}/web/index.html` is served, adds `<script src="../MusicExtender/client.js?v=<hash>">` before `</head>`. It asks for the uncompressed page and drops `ETag`/`Last-Modified`. |
| `IndexHtmlInjector.cs` | The insertion itself, a pure function (idempotent, tested). |
| `ClientScriptController.cs` | `GET /MusicExtender/client.js` (anonymous, cached for a week: the URL carries a hash of the script) and `GET /MusicExtender/ClientSettings` (the configured default duration). |
| `client.js` | The script, embedded in the DLL. |

**Why a middleware?** The web client files on disk are not modified, so the plugin needs neither write access to `/jellyfin/jellyfin-web` nor a third-party plugin (File Transformation…), and a Jellyfin update does not lose the script.

**How `client.js` works.** jellyfin-web does not expose its playback manager, so the script works on what is visible from outside:
- **The button**: a `MutationObserver` adds it right after `.toggleRepeatButton` in `.nowPlayingBar`. Its menu offers *Off*, 5, 10, 15, 20, 30, 60 min (plus the configured default). The choice is kept in `localStorage` and applies to every track that has a loop, until it is turned off.
- **The current track**: media events (`timeupdate`, `seeked`, `pause`, `emptied`) do not bubble but go through the capture phase, so one listener on `document` follows the `<audio class="mediaPlayerAudio">` element of the HTML audio player. The item id cannot always be read from its URL: Firefox often plays a `blob:` URL (hls.js when transcoding, or a file downloaded beforehand). So the script wraps the playback report methods of the `ApiClient` class (`reportPlaybackStart`/`Progress`/`Stopped`, which carry `ItemId`) and uses the `/Audio/{id}/…` URL only when present. Between a source change (`loadstart`/`emptied`) and the next report, the track is unknown and the engine does nothing. The loops come from `GET /MusicExtender/Items/{id}/Loops`, cached per track. The default loop is used, otherwise the first one.
- **The engine**: it counts the time actually listened to on the track (seeks and jumps are not counted). When playback reaches the loop end, it jumps back to the loop start if *listened + outro + half a loop < target*, i.e. it picks the number of laps whose total is closest to the target. Afterwards the end of the track plays and the queue goes on as usual. The jump is scheduled with a timer from the last `timeupdate` (which only fires every ~250 ms), then corrected in a loop; in practice it lands 1–2 ms before the loop end, and the overshoot is carried over to the loop start.
- **Language**: the interface follows the display language of Jellyfin, which jellyfin-web puts in `<html lang>` (English by default, French).
- `window.MusicExtender.state()` shows the engine state in the browser console.

**Known limits** (to be measured in #9): the jump is a seek of the `<audio>` element, so the seam may be audible depending on the browser and the format (in Firefox, a short cut on the first lap only, probably while the loop start is fetched: preloading it is a lead); `xfadeMs` is not applied yet; transcoded playback (progressive, not HLS) may not seek precisely; the progress bar still shows the original track length.

### `Tasks/IndexLoopsTask.cs`: the scheduled task (#5)
"Index loop points", in the "Music Extender" category of the dashboard. It runs at server startup and every 12 hours, and calls `LoopIndexer.IndexAllAsync`.

### `PluginServiceRegistrator.cs`
It registers the services in Jellyfin: `ILoopStore` (a single one for the whole server, pointing to Jellyfin's data folder), `LoopIndexer` and the `IStartupFilter` of the web player. Jellyfin discovers the controllers and the task automatically.

## The scanner (`scanner/`)

A separate container image, in Python, that finds the loops and the beats of a library and writes them in `.loops.json` files or tags (#6). The plugin and the scanner only share the [file format](loop-format.md): the scanner knows nothing about Jellyfin, and never writes in the plugin's storage. Usage, detection rules and measurements are in its [README](../scanner/README.md).

| File (`mx_scanner/`) | Role |
|---|---|
| `__main__.py` | Command line and environment variables, summary, exit code. |
| `run.py` | The scan: which files, how many at the same time, within which memory, and what is done with each result. |
| `worker.py` | The analysis process: a crash, a hang or a lack of memory only loses one file. |
| `detect.py` | The analysis: ffmpeg decodes, PyMusicLooper finds the loops, beat_this the beats. |
| `rules.py` | Which candidates are accepted, suggested or dropped. No audio, no file. |
| `beats.py` | From the raw beats to a precise grid. |
| `document.py` | The loop document: reading, merging with what a person did, writing. |
| `files.py` | Sidecar files and tags, written atomically. |
| `state.py` | What was already scanned, and the report. |

## Dependencies

| Library | Use | Shipped with the plugin? |
|---|---|---|
| Jellyfin.Controller / Jellyfin.Model 12.4.0 | Plugin API | No, provided by Jellyfin |
| ATL (`z440.atl.core`) 7.18.0 | Tag reading | **No**, Jellyfin 12.4 ships the same version |

**The plugin only ships its own DLL**: no extra dependency, and no Python (see #6).

## Tests (`tests/Jellyfin.Plugin.MusicExtender.Tests`)

```sh
dotnet test
```

- **Test files** (`Fixtures/`): 3-second synthetic tones in every format (FLAC, OGG, Opus, ALAC, AAC, MP3), with every tag variant. They are generated by `tools/fixtures/make_fixtures.py` in the tools container (the command is in the script). They are not commercial tracks, so they can live in the repository.
- `LoopFileReaderTests`: reading every format and variant, the priority order, rescaling, invalid loops, Jellyfin's audio information taking precedence.
- `LoopModelTests`: value parsing, file/database merging, conversions to seconds and ticks.
- `StoreAndIndexerTests`: persistence, corrupt store, incremental reading, detection of a new sidecar file, re-attachment by path, database loops kept, repair of entries without a sample rate.
- `WebInjectionTests`: insertion of the script into `index.html`, which requests are affected, the middleware (uncompressed page, validators dropped, other responses unchanged).

## What remains for v1
- **#7, the web player**: the first version is done (button, menu, loop engine). Still to do: crossfade (`xfadeMs`), the full-screen player's button, and a more precise engine if #9 shows that seeking is not good enough (e.g. Web Audio).
- **#9, the browser test**, before freezing the loop engine.
- The points of #4 not handled yet: **JSON export and import** of loops, and an identity more robust than the path (audio fingerprint, MusicBrainz ID).
- Running the indexing automatically after a library scan (#5).

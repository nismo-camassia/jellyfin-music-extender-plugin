# Code architecture

This document describes the state of v1, made of two programs:
- **the plugin**: the data format (#3), storage and API (#4), indexing (#5), the first version of the web player (#7) and the loop editor (#8);
- **[the scanner](#the-scanner-scanner)**, a container image that detects the loops and the beats of a library (#6). It runs apart from Jellyfin and is optional: loops can also come from existing tags, or be made in the editor.

## Overview

```
                      ┌─────────────────────────── Plugin (Jellyfin.Plugin.MusicExtender) ───────────────────────────┐
                      │                                                                                              │
 jellyfin-web ──HTTP──┼─► Api/LoopsController ──┐                                                                    │
 (Web/, #7 and #8)     │                          ├─► LoopIndexer ──► Formats/LoopFileReader ──► audio file (read only) │
 Dashboard ───────────┼─► Tasks/IndexLoopsTask ──┘        │               ├─ LoopDocument   (LOOPS tag, .loops.json)  │
 (scheduled tasks)    │                                   │               └─ LegacyLoopTags (LOOPSTART/LOOPLENGTH…)    │
                      │                                   ▼                                                          │
                      │                          Storage/ILoopStore ─► SqliteLoopStore ─► /config/data/musicextender/ │
                      │                                                                         musicextender.db       │
                      └──────────────────────────────────────────────────────────────────────────────────────────────┘
```

**The plugin reads audio files but never modifies them** (see the principle in #6). Everything created in Jellyfin goes into the plugin's storage.

## Folders

### `Loops/`: the model
The data used everywhere, with no dependency on Jellyfin.

| File | Role |
|---|---|
| `LoopPoint.cs` | A loop: `Start`/`End` in samples, `XfadeMs`, `Source` (manual/auto), `Score`, `Status`, `IsDefault`, `Origin`. Also the rule for ids and the conversion between sample rates. |
| `TrackLoops.cs` | Everything stored for a track: `FileStamp`, **two loop lists** (`FileLoops` read from the file, `DatabaseLoops` created in Jellyfin), whether it has beats, and warnings. `GetEffectiveLoops()` merges both lists. |
| `FileStamp.cs` | What tells whether a file must be read again: path, dates of the file and of its sidecar file, sample rate, and revision of the code that read it. |
| `BeatGrid.cs` | The beats of a track, for the editor. |
| `LoopEnums.cs` | `LoopStatus` (accepted/suggested/rejected), `LoopSource` (manual/auto), `LoopOrigin` (file/database), `LoopFileSource` (sidecar/JSON tag/legacy tags). |

**Why two lists?** Re-indexing a file replaces `FileLoops` but **never** touches `DatabaseLoops`. A loop created in Jellyfin with the same `Id` as a loop from the file **takes its place** when displayed: this is how a file's loop is corrected, validated or rejected without modifying the file. Deleting that version brings the file's loop back.

**Only accepted loops are played.** Among them the default is the one chosen in Jellyfin, then the one marked in the file, then the first of the list. A track that only has suggested or rejected loops has no default loop.

### `Formats/`: reading files
It implements the [loop-format.md](loop-format.md) specification.

| File | Role |
|---|---|
| `LoopFileReader.cs` | Entry point. Reads the file with **ATL** (provided by Jellyfin), then looks for loops in order: sidecar file, then `LOOPS` tag, then legacy tags. A source without any loop is skipped, so a sidecar file holding only beats does not hide the tags. Validates the loops (no end past the duration of the file) and the beats. A sidecar file that cannot be read does not prevent the tags from being used. `Revision` must be increased when it learns to read something new: every file is then read again, once. |
| `LoopDocument.cs` | Reads the JSON document (`LOOPS` tag and `.loops.json`). Handles the version and **rescales positions** (loops and beats) if the document was written for another sample rate. Each loop and the beats are read separately, so a mistake in one does not make the rest unusable. |
| `LoopDocumentContent.cs` | The result: loops and beats. |
| `LegacyLoopTags.cs` | Reads `LOOPSTART`/`LOOP_START`, `LOOPLENGTH`/`LOOP_LENGTH`, `LOOPEND`/`LOOP_END`. An integer is a number of samples, a decimal is a duration in seconds. |
| `AudioInfo.cs` | Sample rate and duration known by Jellyfin (see below). |
| `LoopFileContent.cs` | The result of a read. |

ATL exposes custom tags under the same name whatever the format (Vorbis comments, MP3 `TXXX` frames, iTunes atoms in M4A), so a single reading code serves every format. This was checked on the test files.

**Sample rate and duration come first from Jellyfin** (`AudioInfo`, from the ffprobe analysis done at library scan), and ATL is only a fallback. ATL returns a sample rate of 0 for some real ALAC `.m4a` files (seen on the *Persona 5 Scramble* album), whose MP4 header stores the rate as a plain integer instead of 16.16 fixed point, whereas ffprobe decodes files exactly like playback does.

### `Storage/`: storage
| File | Role |
|---|---|
| `ILoopStore.cs` | The storage interface. The rest of the code only depends on it. What comes from files and what is created in Jellyfin are written by separate methods. |
| `SqliteLoopStore.cs` | The implementation: the plugin's own SQLite file, `<Jellyfin data>/musicextender/musicextender.db`. |
| `LoopStoreUnavailableException.cs` | Thrown when the database cannot be used; the API answers `503` with the reason. |

**Why not Jellyfin's database?** Its schema belongs to Jellyfin's own migrations.

| Table | Content |
|---|---|
| `tracks` | One row per track: item id, path, and what was read from the file. It can be rebuilt from the files at any time. File loops are stored as JSON, since they are always replaced as a whole. |
| `database_loops` | One row per loop created in Jellyfin, with the sample rate its positions were chosen for, and the user and date of the last change. **It exists nowhere else.** |
| `legacy_imports` | The `loops.json` files already imported. |

- **Edits and indexing cannot undo each other**: indexing only writes `tracks`, an edit only writes its own row of `database_loops`. Each write is one transaction, so nothing is half-written.
- **Speed**: a full indexing loads the stamps of all tracks at once, then writes the changed ones 500 per transaction. For 50,000 tracks with 5 loops each, writing everything takes about 2 s on a laptop, and an edit made meanwhile waits less than 50 ms.
- **Beats are not stored**, only whether there are some: they are read from the sidecar file when the editor asks for them.
- **Schema version**: `PRAGMA user_version`. A database written by a *later* version of the plugin is refused and left untouched, with an error in the log, until the plugin is updated.
- **Damaged database**: checked at each start. It is renamed to `musicextender.db.corrupt-<date>`, with an error in the log, and a new one is started. The file loops are read again. Those created in Jellyfin are copied from the renamed file, up to the first one that cannot be read: the log tells how many, and whether some may be missing. These may still be recovered by hand with `sqlite3 <file> .recover`.
- **Backup**: copy the file while Jellyfin is stopped. When it runs, the latest changes may still be in `musicextender.db-wal`, next to it.
- **Former versions** kept everything in `loops.json`. At the first start, the loops created in Jellyfin are imported from it, without replacing any already in the database, and the file is renamed to `loops.json.imported-<date>`. To go back to one of these versions, give the file its name back; it will not have the later changes.

### `LoopIndexer.cs`: the central service
Both the API and the scheduled task go through it.
- `GetOrIndex(itemId, path, audioInfo)`: returns the loops of a track. It reads the file again **only if** its stamp has changed (dates of the audio file and its sidecar file, revision of the reader), so the API works even before the task's first run. Jellyfin's audio information is only fetched when a file is actually read.
- `GetBeats(track)`: reads the beats from the sidecar file.
- `IndexAllAsync(...)`: goes through every track of the libraries. It is incremental, and keeps what was read if it is cancelled. A track that cannot be stored is logged and does not stop the others.
- **Loops are re-attached by file path**: if a track's Jellyfin id changes (rebuilt library), its entry is found by path and attached to the new id (see #4).
- **It repairs entries stored without a sample rate** as soon as Jellyfin can provide it, and tries unreadable files again each time. Meanwhile, an unreadable file keeps its known sample rate and duration, so its loops created in Jellyfin stay visible.
- `UpsertDatabaseLoop` / `RemoveDatabaseLoop`: changes made in Jellyfin. There can be only one default loop.

### `Api/`: REST API (#4)
| Method | Route | Access | Role |
|---|---|---|---|
| GET | `/MusicExtender/Items/{itemId}/Loops` | signed-in user with access to the track | Loops of a track |
| GET | `/MusicExtender/Loops?ids=a,b,c` | same | Loops of several tracks (a play queue), 500 at most |
| GET | `/MusicExtender/Items/{itemId}/Beats` | same | Beats of a track: `SampleRate`, `Tempo` (absent if unknown), `Positions` in samples, `Downbeats` as indexes in the positions. `204` if it has none. |
| PUT | `/MusicExtender/Items/{itemId}/Loops/{loopId}` | **loop editor** | Create or replace a loop (in Jellyfin only). Returns the loops of the track. |
| DELETE | `/MusicExtender/Items/{itemId}/Loops/{loopId}` | **loop editor** | Delete a loop created in Jellyfin; the loop of the file it replaced is back. Returns `409` for a loop from the file. |

Each loop is returned **in samples, seconds and Jellyfin ticks** (the 100 ns unit of playback positions), with the sample rate of the file, so the web player has no conversion to do. Loops of **every status** are returned: a player must only play those whose `Status` is `accepted`, one of which has `IsDefault`. `HasBeats` tells whether the beats can be asked for. `OverridesFile` is true for a loop saved in Jellyfin that takes the place of one of the file: deleting it brings that one back, otherwise the loop is lost.

The body of a `PUT` is `{ "Name", "Start", "End", "XfadeMs", "IsDefault", "Status" }`. `Status` is `accepted` (when missing) or `rejected`; `suggested` is refused with `400`, and so is a rejected loop marked as default. Validating a suggested loop means saving it, under the same id, as accepted.

Access is checked by `ILibraryManager.GetItemById<Audio>(id, userId)`, which applies Jellyfin's permissions (allowed libraries, parental control). An inaccessible track returns `404`, like a missing one.

**Who may edit loops** (`LoopPermissions.cs`): administrators, and the users they tick in the plugin's settings page (`LoopEditorUserIds` in the configuration). Others get `403` (`LoopEditorsOnlyAttribute.cs`), and an editor still needs access to the track. An edit applies to everybody. Private loops for each user could be a next step.

If the database cannot be used, the API answers `503` (`LoopStoreErrorsAttribute.cs`).

### `Web/`: the web player (#7) and the loop editor (#8)
| File | Role |
|---|---|
| `ScriptInjectionStartupFilter.cs` | Puts `ScriptInjectionMiddleware` at the start of Jellyfin's HTTP pipeline (an ASP.NET Core `IStartupFilter`, registered by `PluginServiceRegistrator`). |
| `ScriptInjectionMiddleware.cs` | When `{baseUrl}/web/` or `{baseUrl}/web/index.html` is served, adds `<script src="../MusicExtender/client.js?v=<hash>">` before `</head>`. It asks for the uncompressed page and drops `ETag`/`Last-Modified`. |
| `IndexHtmlInjector.cs` | The insertion itself, a pure function (idempotent, tested). |
| `WebFiles.cs` | The files of the web part: every `.js`, `.css` and `.txt` (licenses) file of the `Web` folder and its subfolders is embedded in the DLL by the `.csproj`. A request is only looked up in this list, so no other path can be served. |
| `ClientScriptController.cs` | `GET /MusicExtender/client.js`, `GET /MusicExtender/Assets/{path}` (any file of the web part, e.g. `Assets/vendor/library.js`), both anonymous, and `GET /MusicExtender/ClientSettings` (the configured default duration, and `CanEditLoops` for the user who asks). |
| `client.js` | The script loaded by `index.html`: the button, its menu, the loop engine. It loads the files below when the editor is opened, not before. |
| `editor.js` | The editor: the dialog, its two views, and what is sent to the API. |
| `editor-core.js` | Its calculations, without page nor audio: times, beats, moves of the markers, what a preview plays, waveform columns, JSON documents. Tested with Node. |
| `editor-audio.js` | Its sound: loading of a track, and the Web Audio player. |
| `editor-wave.js` | Its waveforms and their gestures, drawn on canvases. |
| `editor-strings.js`, `editor.css` | Its texts (English and French) and style. |

**Adding a file** to the web part: put it in `Web/`, nothing else to declare. Its URL takes `?v=<version>`, a hash of all the files that `client.js` receives in its own URL: with the current version it is cached for a week, otherwise it is checked at each use (`ETag`).

**Why a middleware?** The web client files on disk are not modified, so the plugin needs neither write access to `/jellyfin/jellyfin-web` nor a third-party plugin (File Transformation…), and a Jellyfin update does not lose the script.

**How `client.js` works.** jellyfin-web does not expose its playback manager, so the script works on what is visible from outside:
- **The button**: a `MutationObserver` adds it right after `.toggleRepeatButton` in `.nowPlayingBar`, and in the full screen player, since Jellyfin hides most buttons of the bar on a phone. Its menu offers *Off*, 5, 10, 15, 20, 30, 60 min (plus the configured default). The choice is kept in `localStorage` and applies to every track that has a loop, until it is turned off.
- **The current track**: media events (`timeupdate`, `seeked`, `pause`, `emptied`) do not bubble but go through the capture phase, so one listener on `document` follows the `<audio class="mediaPlayerAudio">` element of the HTML audio player. The item id cannot always be read from its URL: Firefox often plays a `blob:` URL (hls.js when transcoding, or a file downloaded beforehand). So the script wraps the playback report methods of the `ApiClient` class (`reportPlaybackStart`/`Progress`/`Stopped`, which carry `ItemId`) and uses the `/Audio/{id}/…` URL only when present. Between a source change (`loadstart`/`emptied`) and the next report, the track is unknown and the engine does nothing. The loops come from `GET /MusicExtender/Items/{id}/Loops`, cached per track. Only accepted loops are considered: the default one is used.
- **The engine**: it counts the time actually listened to on the track (seeks and jumps are not counted). When playback reaches the loop end, it jumps back to the loop start if *listened + outro + half a loop < target*, i.e. it picks the number of laps whose total is closest to the target. Afterwards the end of the track plays and the queue goes on as usual. The jump is scheduled with a timer from the last `timeupdate` (which only fires every ~250 ms), then corrected in a loop; in practice it lands 1–2 ms before the loop end, and the overshoot is carried over to the loop start.
- **Language**: the interface follows the display language of Jellyfin, which jellyfin-web puts in `<html lang>` (English by default, French).
- `window.MusicExtender.state()` shows the engine state in the browser console.

**Known limits** (to be measured in #9): the jump is a seek of the `<audio>` element, so the seam may be audible depending on the browser and the format (in Firefox, a short cut on the first lap only, probably while the loop start is fetched: preloading it is a lead); `xfadeMs` is not applied yet; transcoded playback (progressive, not HLS) may not seek precisely; the progress bar still shows the original track length.

#### The loop editor (#8)

"Customize…" in the menu opens a dialog on the track being played. Its first view lists the loops, grouped by status, with a tick on the one that is or would be played. The second one edits a loop. Users who may not edit loops can open both, listen and move the markers, but not save.

- **Positions are whole numbers of samples** from the server to the server. Times are only shown and typed; a typed time is never snapped to the beats. The markers stay at least 1 s apart, since the player ignores shorter loops: those of a file are refused by the import, and marked as such in the list. B stops where the server refuses it, 0.1 s after the length known by Jellyfin, even if the decoded track is longer (some MP3 files).
- **Audio**: the track is asked to Jellyfin as FLAC (`/Audio/{id}/stream.flac?audioCodec=flac`), decoded by ffmpeg like in the scanner, so that samples have the same numbers everywhere. Browsers cannot decode every format anyway (ALAC). The `AudioContext` has the sample rate of the file, so nothing is resampled. The result was compared with ffmpeg, sample by sample, in Chromium and Firefox: FLAC (44.1 and 96 kHz), ALAC, MP3, AAC, Opus and Vorbis. If this request fails, the browser decodes the original file, and a line warns that positions may be slightly off.
- **Memory**: a decoded track takes 4 bytes per sample and channel, about 170 MB for 8 minutes. It is freed when the dialog closes. At 44.1 kHz, tracks over about 33 minutes are loaded in mono.
- **Previews** are scheduled with the Web Audio API and jump from one sample to another without a gap. **The player itself still seeks in an `<audio>` element** (see the known limits above): a loop that is perfect in the editor can have a short cut there. The player is paused during a preview, and goes on when the dialog closes. Previews have its volume, mute included, but not the audio normalization of Jellyfin.
- **Saving** goes through the API above. *Approve* saves a suggested or rejected loop under its own id, as accepted. *Reject* saves it as rejected. *Restore* deletes that version, so that the loop of the file has its former status again; if its positions, name or crossfade had been changed, they are then saved again, as accepted. *Undo the edits* also deletes what was saved in Jellyfin, and *Delete* does it for a loop that exists nowhere else: both ask first, since nothing can bring it back. A deletion that fails halfway (connection lost) can be tried again.
- **When no loop of the track can be played**, the one being saved becomes the one in use, even if nobody asks: this is how the server chooses. The box *Use when extending* is then ticked and cannot be changed.
- **Clicks**: the second press of a double click is ignored when the buttons have changed since the first one, or it would land on another action (`filterPress`). A finger acts on the buttons that move a marker when it leaves them, not when it touches them, since it may be scrolling. The space bar plays the transition, except on a button reached with the Tab key.
- After each change, `client.js` receives the new loops and uses them at once, without starting its listening time again.
- **JSON**: the export is a document of the [loop format](loop-format.md) with one loop. An import only fills the editor, after a conversion if it has another sample rate, and nothing is saved until asked.
- **The back button** goes from the editor to the list, then closes the dialog, like the dialogs of jellyfin-web.

**Why not wavesurfer.js?** It scrolls an element as wide as the zoomed track. A marker close to the start or the end of the track, which is common for loops, cannot be centred in it, and once zoomed to the samples, that element can be wider than Firefox allows. `editor-wave.js` only draws what is visible. So no library is shipped.

### `Tasks/IndexLoopsTask.cs`: the scheduled task (#5)
"Index loop points", in the "Music Extender" category of the dashboard. It runs at server startup and every 12 hours, and calls `LoopIndexer.IndexAllAsync`.

### `PluginServiceRegistrator.cs`
It registers the services in Jellyfin: `ILoopStore` (a single one for the whole server, in Jellyfin's data folder; the file is opened on first use), `LoopIndexer` and the `IStartupFilter` of the web player. Jellyfin discovers the controllers and the task automatically.

## The scanner (`scanner/`)

A separate container image, in Python, that finds the loops and the beats of a library and writes them in `.loops.json` files or tags (#6). The plugin and the scanner only share the [file format](loop-format.md): the scanner knows nothing about Jellyfin, and never writes in the plugin's storage. Usage, detection rules and measurements are in its [README](../scanner/README.md).

| File (`mx_scanner/`) | Role |
|---|---|
| `__main__.py` | Command line and environment variables, summary, exit code. |
| `run.py` | The scan: which files, how many at the same time, within which memory, and what is done with each result. |
| `worker.py` | The analysis process: a crash, a hang or a lack of memory only loses one file. |
| `detect.py` | The analysis: ffmpeg decodes, PyMusicLooper finds the loops, beat_this the beats. |
| `seam.py` | Moves the end of a loop onto the exact repetition of its start, when there is one. |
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
| Microsoft.Data.Sqlite 10.0.14 | Loop database | **No**, Jellyfin 12.4 ships the same version and the native SQLite library |

**The plugin only ships its own DLL**: no extra dependency, and no Python (see #6).

## Tests (`tests/Jellyfin.Plugin.MusicExtender.Tests`)

```sh
dotnet test
```

- **Test files** (`Fixtures/`): 3-second synthetic tones in every format (FLAC, OGG, Opus, ALAC, AAC, MP3), with every tag variant. They are generated by `tools/fixtures/make_fixtures.py` in the tools container (the command is in the script). They are not commercial tracks, so they can live in the repository.
- `LoopFileReaderTests`: reading every format and variant, the priority order, sidecar files without loops, beats, rescaling, invalid loops, Jellyfin's audio information taking precedence.
- `LoopModelTests`: value parsing, statuses and ids, file/database merging and choice of the default loop, conversions to seconds and ticks.
- `SqliteLoopStoreTests`: persistence, edits and indexing at the same time, damaged and later databases, import of `loops.json`.
- `LoopIndexerTests`: incremental reading, detection of a new sidecar file, re-attachment by path, database loops kept, files read again when needed.
- `LoopsControllerTests`: who may edit, validation of the input, statuses, beats, error codes.
- `tests/web`: the calculations of the loop editor, with the test runner of Node and no package: `node --test tests/web/*.test.js`.
- `WebFilesTests` and `WebInjectionTests`: which files are served and how they are cached; insertion of the script into `index.html`, which requests are affected, the middleware (uncompressed page, validators dropped, other responses unchanged).

### On a real server (`tests/e2e`)
`setup.py` starts a disposable Jellyfin 12.4 in Docker (`mx-e2e-jellyfin`, port 8097) with the plugin built from the sources, an administrator, a user allowed to edit loops, one who is not, and tracks covering each case of the loop format. `check_api.sh` then calls every route as each user, and checks what survives a restart, an import and an unusable database. `check_editor.sh` uses the loop editor in Chromium and Firefox, with Playwright: gestures, keyboard, a phone, what is saved, a slow server, and the sound, compared with ffmpeg and recorded around the jump. How to run them is in the [README](../README.md#tests).

## What remains for v1
- **#6, detection**: the scanner is started from the host, by hand or on a schedule, and its image has to be built from the sources: nothing publishes it yet. The points it finds can still be 3 to 5 ms away from a perfect seam, see its [known limits](../scanner/README.md#known-limits).
- **#7, the web player**: the first version is done (button, menu, loop engine). Still to do: crossfade (`xfadeMs`), and a more precise engine if #9 shows that seeking is not good enough (e.g. Web Audio).
- **#9, the browser test**, before freezing the loop engine.
- The points of #4 not handled yet: an identity more robust than the path (audio fingerprint, MusicBrainz ID).
- Running the indexing automatically after a library scan (#5).

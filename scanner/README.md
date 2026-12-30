# Music Extender scanner

A container image that goes through a music library, finds the loop points and the beats of each track, and writes them in a `.loops.json` file next to the track ([format](../docs/loop-format.md)). The plugin reads these files at its next indexing. The scanner runs once, then exits: schedule it from the host to follow a growing library.

- **Loops** come from [PyMusicLooper](https://github.com/arkrow/PyMusicLooper) 3.7.0 (MIT).
- **Beats and downbeats** come from [beat_this](https://github.com/CPJKU/beat_this) 1.1.0 (code and model weights: MIT). They draw the grid of the loop editor.

## Usage

```sh
docker compose build scanner

# Report only, nothing is written in the library
MUSIC_DIR=/path/to/music MX_OUTPUT=none docker compose run --rm scanner

# Write the .loops.json files
MUSIC_DIR=/path/to/music docker compose run --rm scanner

# One album, or any other option of the table below
MUSIC_DIR=/path/to/music docker compose run --rm scanner --path "Artist/Album"
```

Always check `MUSIC_DIR`, including the one of your `.env` file: the scanner writes in that folder.

Without compose:

```sh
docker build -t music-extender-scanner scanner
docker run --rm --init --user 1000:1000 -v /path/to/music:/music -v /path/to/state:/state music-extender-scanner
```

The scan can be stopped at any time (Ctrl+C, `docker stop`): the next run goes on from there. Unchanged files are skipped, so a second run takes a few seconds.

## Settings

| Variable | Option | Default | |
|---|---|---|---|
| `MX_OUTPUT` | `--output` | `sidecar` | `sidecar`: `.loops.json` files. `tags`: tags of the audio files. `both`. `none`: report only. |
| `MX_PATH` | `--path` | everything | Only a file, a folder, or a pattern such as `AC-DC/*` or `*.mp3`, relative to the music folder. |
| `MX_FORCE` | `--force` | `0` | Scan the unchanged files again. |
| `MX_BEATS` | `--beats` | `1` | `0` skips the beats: about 4 times faster, but the editor has no grid. |
| `MX_MIN_SCORE` | `--min-score` | `0.95` | Lowest score of an accepted loop. |
| `MX_SUGGEST_SCORE` | `--suggest-score` | `0.85` | Lowest score of a suggested loop. |
| `MX_MAX_LOOPS` | `--max-loops` | `5` | Most loops per track, manual ones included. |
| `MX_JOBS` | `--jobs` | `0` | Tracks analyzed at the same time. `0`: one per 4 processors, if the memory allows it. |
| `MX_MEMORY` | `--memory` | `0` | Memory the analyses may use together, in MB. `0`: 80 % of what is free, or of the limit of the container. |
| `MX_TIMEOUT` | `--timeout` | `1800` | Longest analysis of one track, in seconds. |
| `MX_USER` | | `0:0` | Compose only: user and group of the container. On Linux, use the owner of the music. |
| `MX_STATE_DIR` | | `./dev/scanner` | Compose only: folder of the state and the report. |

## Which loops are written

1. **Accepted**: the score is at least 0.95, the three best candidates have the same length within 50 ms, **and** the loop itself has that length. Only these loops are played.
2. **Suggested**: any other candidate with a score of at least 0.85. The editor shows them, and nothing is played until somebody accepts one.
3. A candidate whose start and end are both less than 2 s away from a loop already chosen is dropped, so that the 5 places offer different choices. The consistency test comes before that, on the raw candidates.

Around a loop that a person rejected in the `.loops.json` file or the `LOOPS` tag, a candidate whose start and end are both less than 100 ms away is that same loop, and is dropped. Up to 2 s away, it is only suggested, whatever its score: nothing similar to what was dismissed is played before somebody accepts it.

The third condition of the first rule is stricter than the rule of v1 (issue #2), and was added after looking at real results: *Dark Caverns* loops over 108.00 s, but candidates of 105.00, 105.19 and 113.99 s also score above 0.95.

### Exact seams

PyMusicLooper works on steps of 512 samples (11 ms), then moves A and B separately to a nearby zero crossing. B can end up several milliseconds away from the exact repetition of A. So the scanner compares the original audio around A and around B, 1 s on each side ([`seam.py`](mx_scanner/seam.py)). It moves B, by 15 ms at most, when all of this is true:

- on one side of the seam at least, the music after the move is nearly the same: the energy of the difference is below 3 % of that of the music;
- no other position is almost as good (a held note looks the same one period later);
- in the 5 ms around the seam, the waveforms get closer, and the jump adds no sharp angle that could be heard as a click.

Otherwise B stays where PyMusicLooper put it. A never moves. The rules above are applied to the final positions.

The values were chosen on 29 real tracks (game music, AC/DC, electronic music), then checked on 42 others. Over the 2,105 candidates that were moved, 5 ms in the middle case, the difference between the waveforms within 2 ms of the seam went from about 2 (unrelated) to less than 0.01 in the middle case. It increased for none of them, nor within 20 or 200 ms, and no track had a loop whose status changed. Nothing was moved in the 7 AC/DC tracks.

## What is never changed

- **Loops made, changed or rejected by a person** (`source` other than `auto`, or `status: rejected`), with all their fields. Only an `id` that the plugin cannot use (missing, invalid or used twice) is replaced, by the one the plugin was already giving. If one of them is the default, it stays the default. A candidate similar to a manual loop is not offered.
- **Loops of the tags**: a new `.loops.json` file hides the tags, so the manual loops they hold, `LOOPSTART`/`LOOPLENGTH` and the APE tags of MP3 files included, are copied into it first. From then on, change them in the `.loops.json` file: the tags are not looked at any more. When no loop is detected, the file only holds the beats, hides nothing, and the tags are not copied.
- **A document that cannot be understood** (invalid JSON, newer version), in a `.loops.json` file or a `LOOPS` tag: it is left as it is and reported as `unreadable-loops`, and nothing is written for that track. The plugin is more tolerant, and may be playing its loops.
- **The loops of another file with the same name**: `song.flac` and `song.mp3` share one `.loops.json` file. Only the first one is scanned, with a warning. If the tags of the other one hold loops made by a person, which the shared file would hide, nothing is written and the track is reported as `shared-sidecar`, unless that file already holds loops made by a person.
- **`LOOPSTART`/`LOOPLENGTH` tags written by another tool**, even with the `tags` output. The scanner only writes them for a default loop it found itself, and removes them when a person moves that loop in the `LOOPS` tag.
- **The audio**: sidecar files do not touch it. With `tags`, a copy is tagged, its audio packets and its other tags (title, cover…) are compared with the original's, then it replaces the original. If anything differs, or if another program saved the file since the start of its analysis, the original stays as it was and the track is reported as failed. WAV files only get sidecar files.

ID3 tags keep their version, and what mutagen would convert; only the obsolete ID3v2.2 becomes ID3v2.3. Files are written under a temporary name then renamed, so a crash never leaves half a file. A `.loops.json` file that is a link stays a link: its target is written.

## State and report

The `/state` folder holds `scanner.db` (what was scanned, with which settings) and `report.tsv`, one line per track: outcome, score, position and length of the best candidate, spread of the three best lengths, tempo, duration, error message.

A track is scanned again if the file or a setting of the detection changed, or if its `.loops.json` file was deleted. A track that cannot be analyzed is tried 3 times, once per run, then left alone until it changes or `MX_FORCE` is used. A folder without write permission, a full disk, a broken link, or a track reported as `unreadable-loops` or `shared-sidecar` is tried at every run. A track that changes during its analysis, for example because it is still being copied, is reported as failed and scanned at the next run. The exit code is not zero only if the scan itself could not run (music folder missing or read-only, another scan running, interruption). Failed tracks are counted in the summary of the run that tried them, and stay in the report.

## Speed and memory

Measured on 14 tracks (37 minutes of FLAC, ALAC, AAC and MP3), in Docker Desktop on Apple Silicon with 10 processors and 8 GB, other containers running:

| Jobs × threads | Time | Speed |
|---|---|---|
| 1 × 10 | 2.3 min | 16 × real time |
| **2 × 5** (automatic choice) | **1.6 min** | **23 × real time** |
| 3 × 3 | 1.9 min | 19 × |
| 4 × 2 | 2.7 min | 14 × |

A real library is slower than this small set: 754 tracks, 38 hours of music, took **2 h 35** on the same machine with the automatic choice, i.e. 15 × real time, or 25 s per track. Once it is scanned, a run without new tracks takes a few seconds. A small NAS processor is several times slower: start with one album to get an idea.

Memory is the real limit: each process keeps about 750 MB (libraries and model), plus **5.1 MB per second of audio** during the analysis, i.e. 1.7 GB for a track of 3 minutes and 3.4 GB for 8.5 minutes. These values are for 44.1 and 48 kHz: a track at 96 kHz needs twice as much per second. The scanner delays a long track until enough memory is free, whatever the number of jobs. With less than 4 GB available, very long tracks may fail (`probably out of memory`) without stopping the scan.

## Choice of the beat tracker

librosa and the two sizes of beat_this were compared, on synthetic songs with a known tempo (60 to 200 BPM), and on 15 real tracks with a confident loop. A loop is a good test: the music is the same after A and after B, so the beats must fall at the same places.

| | librosa 0.11 | beat_this `small0` | **beat_this `final0`** |
|---|---|---|---|
| Right tempo, 8 synthetic songs with drums | 4 (others halved or doubled) | 8 | **8** |
| Beats found again one loop later (real tracks) | 85 %, worst track 39 % | 98 %, worst 73 % | **98 %, worst 67 %** |
| Irregular intervals | 2 % | 10 % | **6 %** |
| Downbeats, found again one loop later | not provided | 94 % | **94 %** |
| Processor time per second of audio | 0.01 s | 0.15 s | **0.24 s** |
| Size in the image | already there | 700 MB + 8 MB | **700 MB + 78 MB** |

`final0` was chosen: downbeats, right tempo, and a more regular grid than `small0` for a cost that stays reasonable. Its raw positions have two defects, corrected in [`beats.py`](mx_scanner/beats.py):

- **steps of 20 ms**, the frames of the model. Each beat is moved onto the line that fits its 4 neighbours on each side: the difference between a beat and the same beat one loop later goes from 9.7 to 4.2 ms;
- **a delay**: on the tracks with clear attacks, the sound starts 8 to 10 ms before the beat (20 ms with librosa). 8 ms are removed, so that a marker placed on the grid does not cut the attack.

On these tracks, the length of a confident loop is then a whole number of beats, within 0.02 beat for 13 of 19.

## Known limits

- **The seam is exact to the sample only when the music itself is repeated.** When the repetition is played again, or has other sounds over it (*City Street*, *Disco Tree*), the end stays at the zero crossing chosen by PyMusicLooper, which can be a few milliseconds off.
- **Exact fractions of a loop are only suggested**: *インダストリエ* repeats over 173.02 s, and its loops of 86.51 s, just as good, are not accepted.
- Links to folders are not followed; links to files are.
- The grid is unreliable on tracks without a clear pulse, or whose meter is ambiguous (*Dark Caverns*: the tracker changes between two readings of the rhythm).
- Positions are samples of ffmpeg's decoding, like in Jellyfin. For MP3 and AAC files without gapless information, browsers may count differently (#9).

## Tests

The tests use synthetic audio, and run in the container:

```sh
docker compose run --rm --entrypoint python scanner -W ignore -m unittest discover -s /app/tests -t /app
```

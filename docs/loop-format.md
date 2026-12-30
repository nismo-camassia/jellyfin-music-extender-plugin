# Loop data format — v1

This document describes how Music Extender represents the loop points of a track, in files and in the API. It answers issue #3.

## Loop model

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | string | no | Stable identifier within the track. If missing, the reader generates one (`loop-1`, `loop-2`…). |
| `name` | string | no | Display name. |
| `start` | integer | **yes** | Start of the loop, **in samples**. |
| `end` | integer | **yes** | End of the loop, in samples, exclusive. `start < end`. |
| `xfadeMs` | integer | no | Crossfade duration at the seam, in milliseconds. Defaults to `0`. |
| `source` | `"auto"` or `"manual"` | no | How the loop was created. Defaults to `"manual"`. Automatic detection never replaces a `manual` loop. |
| `score` | decimal | no | Confidence score, for `auto` loops only. |
| `default` | boolean | no | Loop used when the user does not pick one. At most one per track. If none is marked, the first loop is used. |
| `status` | `"accepted"`, `"suggested"` or `"rejected"` | no | Defaults to `"accepted"`. **Only accepted loops can be played or be the default.** `suggested`: found by a tool that is not sure of it, waiting for somebody to validate it. `rejected`: a person dismissed it. |

**Positions are expressed at the sample rate of the file as it is decoded**, e.g. 48,000 Hz for an Opus file, whatever the source.

## JSON document

The same document is used for the `LOOPS` tag and for the sidecar file:

```json
{
  "version": 1,
  "sampleRate": 44100,
  "loops": [
    { "id": "main", "name": "Main", "start": 22050, "end": 110250, "xfadeMs": 0, "source": "manual", "default": true },
    { "id": "short", "name": "Short", "start": 44100, "end": 88200, "xfadeMs": 40, "source": "auto", "score": 0.97 }
  ]
}
```

- `version`: format version, `1`. A document with an unknown higher version is ignored.
- `sampleRate` (optional): the sample rate the positions were computed for. **If it differs from the file's** (e.g. a file converted from 44.1 kHz to 48 kHz), positions are **rescaled** proportionally and a warning is reported.
- `generator` (optional, informative): the tool that wrote the document, `{ "name": "music-extender-scanner", "version": "0.1.0" }`.
- `beats` (optional, sidecar file only): the beats of the track, drawn by the loop editor. A document can have beats and no loop.

```json
"beats": { "tempo": 128.02, "positions": [1024, 21691, 42358, 63025], "downbeats": [0] }
```

`positions` are in samples, in increasing order, at the `sampleRate` of the document like the loops. `downbeats` (optional) are the first beats of the bars, as indexes in `positions` starting from 0. `tempo` is in beats per minute.

## Where loops are read from

The loops of a file are read in the following order. **The first source found wins**, and the next ones are ignored:

1. **The sidecar file** `<file name without extension>.loops.json`, next to the audio file.
2. **The `LOOPS` tag**, containing the JSON document. If it cannot be parsed, it is ignored with a warning.
3. **The legacy tags**, compatible with foobar2000, RPG Maker and PyMusicLooper. They are case-insensitive:
   - start: `LOOPSTART` or `LOOP_START`;
   - length: `LOOPLENGTH` or `LOOP_LENGTH`;
   - end: `LOOPEND` or `LOOP_END`, as an absolute position;
   - an integer is a number of samples; a decimal number with a dot (`1.5`) is a duration in seconds;
   - if neither length nor end is present, the loop runs until the end of the track.

### Tag location per format
| Format | Location |
|---|---|
| FLAC, OGG Vorbis, Opus | Vorbis comments: `LOOPSTART=…` |
| MP3 | ID3v2 `TXXX` frame with description `LOOPSTART` |
| M4A / MP4 | Custom iTunes atom `----:com.apple.iTunes:LOOPSTART`. Do not use QuickTime `mdta` metadata, see #2. |

## Validation

A loop is **rejected**, with a warning, if `start < 0`, if `end <= start`, or if `end` goes more than 0.1 s past the end of the file. The last case often reveals tags left on a converted file, see #3.

## Loop origin (inside the plugin)

Inside the plugin, each loop also has an **origin**, which is not stored in files:
- `file`: read from a file, sidecar or tags. Replaced each time the file is indexed again.
- `database`: created in Jellyfin, through the API or the editor. Never changed by indexing.

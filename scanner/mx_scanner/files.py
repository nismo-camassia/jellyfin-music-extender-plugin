"""Where loops are read from and written to: sidecar files and audio tags."""

import contextlib
import io
import os
import re
import shutil
import stat
import subprocess
import tempfile

import mutagen
from mutagen.apev2 import APETextValue, APEv2
from mutagen.apev2 import error as ApeError
from mutagen.flac import FLAC
from mutagen.id3 import ID3, TXXX, ID3FileType, ID3NoHeaderError
from mutagen.mp4 import MP4, MP4FreeForm
from mutagen.ogg import OggFileType

SIDECAR_SUFFIX = ".loops.json"
TEMPORARY_PREFIX, TEMPORARY_SUFFIX = ".mx-scan-", ".tmp"
TAG_EXTENSIONS = {".flac", ".mp3", ".m4a", ".ogg", ".opus"}
EXTENSIONS = TAG_EXTENSIONS | {".wav"}

_ITUNES = "----:com.apple.iTunes:"


class TagError(Exception):
    """A file whose tags cannot be written safely. It was left as it was."""


def sidecar_path(path):
    return os.path.splitext(path)[0] + SIDECAR_SUFFIX


def read_sidecar(path):
    """Returns the content of the sidecar file, or None."""
    sidecar = sidecar_path(path)
    try:
        with open(sidecar, "rb") as f:
            return f.read()
    except FileNotFoundError:
        if os.path.islink(sidecar):  # its loops may be back later: a new file here would replace them
            raise FileNotFoundError(f"{sidecar} is a link to a missing file") from None
        return None


def write_sidecar(path, text):
    _replace(os.path.realpath(sidecar_path(path)), like=path, fill=lambda temporary: _write_text(temporary, text))


def _write_text(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text + "\n")


def _replace(target, like, fill, check=lambda temporary: None):
    """Atomic write: fill a temporary file in the same folder, then rename it. Never leaves a half-written file.

    check: called with the temporary file at the last moment, can raise an error to give up.
    """
    descriptor, temporary = tempfile.mkstemp(prefix=TEMPORARY_PREFIX, suffix=TEMPORARY_SUFFIX, dir=os.path.dirname(target))
    os.close(descriptor)
    try:
        fill(temporary)
        # Same owner and permissions as the replaced file, or as the audio file next to it, so that the media server
        # can read it.
        exists = os.path.exists(target)
        reference = os.stat(target if exists else like)
        os.chmod(temporary, stat.S_IMODE(reference.st_mode) if exists else reference.st_mode & 0o666)
        if os.geteuid() == 0:
            os.chown(temporary, reference.st_uid, reference.st_gid)
        # On the disk before the rename: otherwise a power cut could leave an empty file in place of the old one.
        with open(temporary, "rb") as f:
            os.fsync(f.fileno())
        check(temporary)
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)
        raise


def read_tags(path):
    """Returns the custom text tags of an audio file, with upper case names."""
    audio = mutagen.File(path)
    if audio is None:
        return {}
    if isinstance(audio, MP4):
        pairs = [(key[len(_ITUNES):], bytes(values[0]).decode("utf-8", "replace"))
                 for key, values in (audio.tags or {}).items() if key.startswith(_ITUNES) and values]
    elif hasattr(audio.tags, "getall"):  # ID3
        pairs = [(frame.desc, str(frame.text[0])) for frame in audio.tags.getall("TXXX") if frame.text]
    else:  # Vorbis comments
        pairs = list(audio.tags or [])
    if isinstance(audio, ID3FileType):  # MP3 files can have APE tags too, which the plugin also reads
        with contextlib.suppress(ApeError):
            pairs += [(name, value[0]) for name, value in APEv2(path).items() if isinstance(value, APETextValue)]
    tags = {}
    for name, value in pairs:
        tags.setdefault(name.upper(), value)
    return tags


def write_tags(path, changes, seen=None):
    """Sets (or removes, with None) custom text tags, and checks that nothing else changes in the file.

    seen: the os.stat of the file when the caller read it. Nothing is written if another program saved it since.
    """
    path = os.path.realpath(path)
    seen = seen or os.stat(path)
    # Not guessed again for the temporary file, whose name has no extension to tell a FLAC file starting with an ID3 tag
    kind = type(mutagen.File(path))

    def fill(temporary):
        shutil.copyfile(path, temporary)
        _set_tags(kind, temporary, changes)
        if _audio_hash(temporary) != _audio_hash(path):
            raise TagError("the audio would change: the file was left as it was")

    def check(temporary):
        if version(os.stat(path)) != version(seen):
            raise TagError("another program saved the file meanwhile: the next run will scan it again")
        # Also tells if another program changed them and put the old date back
        if _other_tags(kind, temporary, changes) != _other_tags(kind, path, changes):
            raise TagError("other tags would change: the file was left as it was")

    _replace(path, like=path, fill=fill, check=check)


def version(stat_result):
    """Changes when a file is written. Not the date of its attributes: Docker Desktop sets it up to a second later."""
    return stat_result.st_size, stat_result.st_mtime_ns


def _set_tags(kind, path, changes):
    if issubclass(kind, ID3FileType):
        return _set_id3(path, changes)
    if not issubclass(kind, (FLAC, MP4, OggFileType)):  # e.g. a WAV file named .mp3
        raise TagError("unknown tag format")
    audio = kind(path)
    if audio.tags is None:
        audio.add_tags()
    for name, value in changes.items():
        is_mp4 = isinstance(audio, MP4)
        full = _ITUNES + name if is_mp4 else name
        for key in {k for k in audio.tags.keys() if k.upper() == full.upper()}:
            del audio.tags[key]
        if value is not None:
            audio.tags[full] = [MP4FreeForm(value.encode())] if is_mp4 else value
    audio.save()


def _set_id3(path, changes):
    """Rebuilds the ID3v2 tag, which starts the file. The rest of the file, old ID3v1 and APE tags included, is kept."""
    tags = _load_id3(path)
    tags_size = tags.size
    for name, value in changes.items():
        for key in [k for k, frame in tags.items() if _is_custom(frame, [name])]:
            del tags[key]
        if value is not None:
            tags.add(TXXX(encoding=3, desc=name, text=[value]))
    start = io.BytesIO()
    # mutagen writes ID3v2.4 by default, and joins the values of a field in ID3v2.3: keep what the owner of the file chose
    tags.save(start, v1=0, v2_version=3 if tags.version[:2] in ((2, 2), (2, 3)) else 4, v23_sep=None)
    with open(path, "rb") as f:
        f.seek(tags_size)
        rest = f.read()
    with open(path, "wb") as f:
        f.write(start.getbuffer())
        f.write(rest)


def _load_id3(path):
    """The ID3 tags as they are written. By default, mutagen converts them to ID3v2.4, which changes or drops some."""
    try:
        tags = ID3(path, translate=False, load_v1=False)
    except ID3NoHeaderError:
        try:
            return ID3(path)  # only an old ID3v1 tag, copied because programs ignore it once there is an ID3v2 one
        except ID3NoHeaderError:
            return ID3()
    if tags.version[:2] == (2, 2):  # obsolete, cannot be written
        tags.update_to_v23()
    return tags


def _is_custom(frame, names):
    return isinstance(frame, TXXX) and frame.desc.upper() in names


def _other_tags(kind, path, names):
    """Everything in the tags except these names, to compare two files."""
    if issubclass(kind, ID3FileType):
        tags = _load_id3(path)
        # The way the text is encoded may change: UTF-8 is not allowed in ID3v2.3
        frames = [re.sub(r"encoding=<[^>]*>", "", repr(f)) for f in tags.values() if not _is_custom(f, names)]
        return sorted(frames), sorted(tags.unknown_frames)
    audio = kind(path)
    pairs = [(name, repr(value)) for name, value in (audio.tags.items() if isinstance(audio, MP4) else audio.tags or [])
             if name.upper().removeprefix(_ITUNES.upper()) not in names]
    return sorted(pairs), [picture.write() for picture in getattr(audio, "pictures", [])]


def _audio_hash(path):
    """Hash of the encoded audio packets, without the tags. Nothing is decoded, so it is fast."""
    out = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", "0:a:0", "-c", "copy", "-f", "md5", "-"],
                         capture_output=True, text=True, errors="replace", check=True)
    return out.stdout

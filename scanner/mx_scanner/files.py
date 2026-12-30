"""Where loops are read from and written to: sidecar files and audio tags."""

import contextlib
import os
import shutil
import stat
import subprocess
import tempfile

import mutagen
from mutagen.id3 import TXXX
from mutagen.mp4 import MP4, MP4FreeForm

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
    try:
        with open(sidecar_path(path), "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def write_sidecar(path, text):
    _replace(sidecar_path(path), like=path, fill=lambda temporary: _write_text(temporary, text))


def _write_text(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text + "\n")


def _replace(target, like, fill):
    """Atomic write: fill a temporary file in the same folder, then rename it. Never leaves a half-written file."""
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
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)
        raise


def read_tags(path):
    """Returns the custom text tags of an audio file, with upper case names."""
    audio = mutagen.File(path)
    tags = {}
    if audio is None or not audio.tags:
        return tags
    if isinstance(audio, MP4):
        pairs = ((key[len(_ITUNES):], bytes(values[0]).decode("utf-8", "replace"))
                 for key, values in audio.tags.items() if key.startswith(_ITUNES) and values)
    elif hasattr(audio.tags, "getall"):  # ID3
        pairs = ((frame.desc, str(frame.text[0])) for frame in audio.tags.getall("TXXX") if frame.text)
    else:  # Vorbis comments
        pairs = iter(audio.tags)
    for name, value in pairs:
        tags.setdefault(name.upper(), value)
    return tags


def write_tags(path, changes):
    """Sets (or removes, with None) custom text tags. The audio itself is checked to be unchanged."""
    path = os.path.realpath(path)

    def fill(temporary):
        shutil.copyfile(path, temporary)
        _set_tags(temporary, changes)
        if _audio_hash(temporary) != _audio_hash(path):
            raise TagError("the audio changed while writing the tags; the file was left as it was")

    _replace(path, like=path, fill=fill)


def _set_tags(path, changes):
    audio = mutagen.File(path)
    if audio is None:
        raise TagError("unknown tag format")
    if audio.tags is None:
        audio.add_tags()
    tags, is_mp4, is_id3 = audio.tags, isinstance(audio, MP4), hasattr(audio.tags, "getall")
    for name, value in changes.items():
        if is_id3:
            for key in [k for k, f in tags.items() if k.startswith("TXXX:") and f.desc.upper() == name]:
                del tags[key]
            if value is not None:
                tags.add(TXXX(encoding=3, desc=name, text=[value]))
        else:
            full = _ITUNES + name if is_mp4 else name
            for key in {k for k in tags.keys() if k.upper() == full.upper()}:
                del tags[key]
            if value is not None:
                tags[full] = [MP4FreeForm(value.encode())] if is_mp4 else value
    if is_id3 and tags.version[:2] == (2, 3):
        # mutagen writes ID3v2.4 by default: keep the version chosen by the owner of the file
        tags.update_to_v23()
        audio.save(v2_version=3)
    else:
        audio.save()


def _audio_hash(path):
    """Hash of the encoded audio packets, without the tags. Nothing is decoded, so it is fast."""
    out = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", "0:a:0", "-c", "copy", "-f", "md5", "-"],
                         capture_output=True, text=True, errors="replace", check=True)
    return out.stdout

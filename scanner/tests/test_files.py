import os
import subprocess
import tempfile
import unittest
from unittest import mock

import mutagen
from mutagen.id3 import ID3

from mx_scanner import files
from tests import audio

LOOPS = '{"version": 1, "loops": [{"id": "é", "start": 1, "end": 2}]}'


class FilesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def path(self, name):
        return os.path.join(self.folder, name)

    def test_sidecar_name_like_the_plugin(self):
        self.assertEqual(files.sidecar_path("/m/14 F.U.Y.A..m4a"), "/m/14 F.U.Y.A..loops.json")

    def test_sidecar_is_readable_by_the_media_server(self):
        audio.tone(self.path("a.flac"))
        os.chmod(self.path("a.flac"), 0o755)
        os.chown(self.path("a.flac"), 1234, 2345)
        files.write_sidecar(self.path("a.flac"), LOOPS)
        stat = os.stat(self.path("a.loops.json"))
        self.assertEqual((stat.st_mode & 0o777, stat.st_uid, stat.st_gid), (0o644, 1234, 2345))
        self.assertEqual(files.read_sidecar(self.path("a.flac")).decode().strip(), LOOPS)

    def test_a_failed_write_leaves_the_old_file_and_nothing_else(self):
        audio.tone(self.path("a.flac"))
        files.write_sidecar(self.path("a.flac"), "old")
        with mock.patch("os.fsync", side_effect=OSError("disk full")), self.assertRaises(OSError):
            files.write_sidecar(self.path("a.flac"), "new")
        self.assertEqual(files.read_sidecar(self.path("a.flac")), b"old\n")
        self.assertEqual(sorted(os.listdir(self.folder)), ["a.flac", "a.loops.json"])

    def test_tags_in_every_format(self):
        for extension in sorted(files.TAG_EXTENSIONS):
            with self.subTest(extension):
                path = self.path("曲 'x' [1]" + extension)
                audio.tone(path, 48000 if extension == ".opus" else 44100, 1, "-metadata", "title=Tïtle", "-metadata", "artist=A")
                os.chmod(path, 0o640)
                packets = files._audio_hash(path)
                files.write_tags(path, {"LOOPS": LOOPS, "LOOPSTART": "12", "LOOPLENGTH": "34"})
                self.assertEqual(files.read_tags(path) | {"LOOPS": LOOPS, "LOOPSTART": "12", "LOOPLENGTH": "34"},
                                 files.read_tags(path))
                files.write_tags(path, {"LOOPS": "{}", "LOOPSTART": None})
                tags = files.read_tags(path)
                self.assertEqual((tags["LOOPS"], tags.get("LOOPSTART"), tags["LOOPLENGTH"]), ("{}", None, "34"))
                # Everything else is as before
                easy = mutagen.File(path, easy=True)
                self.assertEqual((easy["title"], easy["artist"]), (["Tïtle"], ["A"]))
                self.assertEqual(files._audio_hash(path), packets)
                self.assertEqual(os.stat(path).st_mode & 0o777, 0o640)
        self.assertEqual([n for n in os.listdir(self.folder) if n.startswith(".")], [])

    def test_mp3_without_any_tag_and_id3_version(self):
        path = self.path("a.mp3")
        audio.tone(path, 44100, 1, "-map_metadata", "-1", "-id3v2_version", "0", "-write_id3v1", "0")
        files.write_tags(path, {"LOOPS": LOOPS})
        self.assertEqual(files.read_tags(path)["LOOPS"], LOOPS)
        audio.tone(path, 44100, 1, "-metadata", "title=T", "-metadata", "date=2001", "-id3v2_version", "3")
        files.write_tags(path, {"LOOPS": LOOPS})
        self.assertEqual(files.read_tags(path)["LOOPS"], LOOPS)
        self.assertEqual(ID3(path, translate=False).version[:2], (2, 3))
        self.assertEqual(str(ID3(path)["TDRC"]), "2001")

    def test_cover_art_survives(self):
        cover = self.path("cover.png")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=64x64:d=1", "-frames:v", "1", cover], check=True)
        for extension, count in ((".m4a", lambda f: len(f.tags["covr"])), (".mp3", lambda f: len(f.tags.getall("APIC"))),
                                 (".flac", lambda f: len(f.pictures))):
            with self.subTest(extension):
                path = self.path("a" + extension)
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", "-i", cover, "-map", "0", "-map", "1",
                                *audio.ENCODERS[extension], "-c:v", "png", "-disposition:v", "attached_pic", path], check=True)
                files.write_tags(path, {"LOOPSTART": "1"})
                self.assertEqual(count(mutagen.File(path)), 1)

    def test_a_symbolic_link_is_not_replaced_by_a_file(self):
        audio.tone(self.path("a.flac"))
        os.symlink("a.flac", self.path("link.flac"))
        files.write_tags(self.path("link.flac"), {"LOOPS": LOOPS})
        self.assertTrue(os.path.islink(self.path("link.flac")))
        self.assertEqual(files.read_tags(self.path("a.flac"))["LOOPS"], LOOPS)

    def test_nothing_is_written_if_the_audio_changed(self):
        audio.tone(self.path("a.flac"))
        with mock.patch.object(files, "_audio_hash", side_effect=["one", "two"]), self.assertRaises(files.TagError):
            files.write_tags(self.path("a.flac"), {"LOOPS": LOOPS})
        self.assertNotIn("LOOPS", files.read_tags(self.path("a.flac")))
        self.assertEqual(os.listdir(self.folder), ["a.flac"])


if __name__ == "__main__":
    unittest.main()

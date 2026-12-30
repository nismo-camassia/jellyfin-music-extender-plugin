import os
import subprocess
import tempfile
import unittest
from unittest import mock

import mutagen
from mutagen.apev2 import APEv2
from mutagen.id3 import APIC, COMM, ID3, RVAD, TCON, TDRL, TIT2, TPE1, TRDA, TSOP, TXXX, TYER, MakeID3v1, ParseID3v1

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

    def test_nothing_else_changes_in_id3_tags(self):
        """mutagen would drop or change most of these: they are not valid in the version of the tag, but do exist."""
        def frames(path):
            return sorted(f"{frame.HashKey} {frame!r}" for frame in ID3(path, translate=False, load_v1=False).values())

        for version in (3, 4):
            with self.subTest(version):
                path = self.path(f"{version}.mp3")
                audio.tone(path, 44100, 1, "-map_metadata", "-1", "-id3v2_version", "0")
                tags = ID3()
                for frame in (TPE1(1, ["Artist A", "AC/DC"]), TCON(0, ["(17)", "Pop"]), TSOP(1, ["é"]), TDRL(0, ["2019-05-02"]),
                              TYER(0, ["2018 (remaster)"]), TRDA(0, ["June"]), TIT2(1, ["T\0U"]), COMM(1, "eng", "d", ["x"]),
                              RVAD(adjustments=[1, 2]), TXXX(1, "Mine", ["a", "b"]), APIC(0, "PNG", 3, "", b"12"), TXXX(0, "loops", ["{}"])):
                    tags.add(frame)
                tags.save(path, v1=2, v2_version=version, v23_sep=None)
                with open(path, "rb+") as f:  # a frame no program knows, in place of a known one
                    data = f.read().replace(b"TRDA", b"XYZW")
                    f.seek(0)
                    f.write(data)
                before, end = frames(path), data[-300:]
                self.assertEqual(data[-128:-125], b"TAG")
                files.write_tags(path, {"LOOPS": LOOPS, "LOOPSTART": "12"})
                self.assertEqual([f for f in frames(path) if "TXXX:LOOP" not in f], [f for f in before if "TXXX:loops" not in f])
                self.assertEqual((files.read_tags(path)["LOOPS"], files.read_tags(path)["LOOPSTART"]), (LOOPS, "12"))
                after = ID3(path, translate=False, load_v1=False)
                self.assertEqual((after.version[1], [f[:4] for f in after.unknown_frames]), (version, [b"XYZW"]))
                with open(path, "rb") as f:
                    self.assertEqual(f.read()[-300:], end)  # the ID3v1 tag

    def test_an_obsolete_id3v22_tag_becomes_an_id3v23_one(self):
        path = self.path("a.mp3")
        audio.tone(path, 44100, 1, "-map_metadata", "-1", "-id3v2_version", "0")
        frames = b"".join(name + len(data).to_bytes(3, "big") + data
                          for name, data in ((b"TT2", b"\0Title"), (b"TYE", b"\x002001"), (b"PIC", b"\0PNG\x03\x0012")))
        with open(path, "rb+") as f:
            data = f.read()
            f.seek(0)
            f.write(b"ID3\2\0\0\0\0\0" + bytes([len(frames)]) + frames + data)
        files.write_tags(path, {"LOOPS": LOOPS})
        tags = ID3(path, translate=False, load_v1=False)
        self.assertEqual((tags.version[1], str(tags["TIT2"]), str(tags["TYER"]), tags.getall("APIC")[0].mime),
                         (3, "Title", "2001", "image/png"))

    def test_an_old_id3v1_tag_is_not_hidden_by_the_new_one(self):
        path = self.path("a.mp3")
        audio.tone(path, 44100, 1, "-map_metadata", "-1", "-id3v2_version", "0")
        with open(path, "ab") as f:
            f.write(MakeID3v1({"TIT2": TIT2(0, ["Old title"])}))
        files.write_tags(path, {"LOOPS": LOOPS})
        self.assertEqual(str(ID3(path, load_v1=False)["TIT2"]), "Old title")
        with open(path, "rb") as f:
            self.assertEqual(str(ParseID3v1(f.read()[-128:])["TIT2"]), "Old title")

    def test_nothing_is_written_if_another_tag_would_change(self):
        for extension in sorted(files.TAG_EXTENSIONS):
            with self.subTest(extension):
                path = self.path("a" + extension)
                audio.tone(path, 48000, 1, "-metadata", "title=Title")
                set_tags = files._set_tags

                def careless(kind, temporary, changes):
                    set_tags(kind, temporary, changes)
                    file = kind(temporary)
                    del file.tags[next(key for key, value in file.tags.items() if "Title" in str(value))]
                    file.save()

                with open(path, "rb") as f:
                    before = f.read()
                with mock.patch.object(files, "_set_tags", careless), self.assertRaisesRegex(files.TagError, "would change"):
                    files.write_tags(path, {"LOOPS": LOOPS})
                with open(path, "rb") as f:
                    self.assertEqual(f.read(), before)

    def test_a_file_saved_by_another_program_meanwhile_is_left_alone(self):
        path = self.path("a.flac")
        audio.tone(path, 44100, 1, "-metadata", "title=Old")
        set_tags, stat = files._set_tags, os.stat(path)

        def edit(*arguments):
            set_tags(*arguments)
            tags = mutagen.File(path)
            tags["title"] = title  # same length: the size of the file stays the same
            tags.save()
            os.utime(path, ns=(stat.st_atime_ns, date))

        # Some programs even put the old date back
        for title, date, message in (("New", stat.st_mtime_ns + 1, "another program"), ("Now", stat.st_mtime_ns, "would change")):
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            with mock.patch.object(files, "_set_tags", edit), self.assertRaisesRegex(files.TagError, message):
                files.write_tags(path, {"LOOPS": LOOPS})
            self.assertEqual((mutagen.File(path)["title"], os.listdir(self.folder)), ([title], ["a.flac"]))
        os.utime(path)
        with self.assertRaisesRegex(files.TagError, "another program"):  # changed since the caller read it
            files.write_tags(path, {"LOOPS": LOOPS}, stat)

    def test_ape_tags_of_an_mp3_file_are_read(self):
        path = self.path("a.mp3")
        audio.tone(path)
        ape = APEv2()
        ape["LoopStart"], ape["LOOPLENGTH"] = "12", "34"
        ape.save(path)
        self.assertEqual(files.read_tags(path), files.read_tags(path) | {"LOOPSTART": "12", "LOOPLENGTH": "34"})
        files.write_tags(path, {"LOOPSTART": "56"})  # the ID3 tag comes first, like in the plugin
        self.assertEqual((files.read_tags(path)["LOOPSTART"], APEv2(path)["LoopStart"]), ("56", "12"))

    def test_a_flac_file_that_starts_with_an_id3_tag(self):
        path, id3 = self.path("a.flac"), self.path("id3")
        audio.tone(path, 44100, 1, "-metadata", "title=T")
        open(id3, "w").close()
        ID3().save(id3)
        with open(id3, "rb") as tag, open(path, "rb") as f:
            data = tag.read() + f.read()
        os.unlink(id3)
        with open(path, "wb") as f:
            f.write(data)
        files.write_tags(path, {"LOOPS": LOOPS})
        self.assertEqual((files.read_tags(path)["LOOPS"], files.read_tags(path)["TITLE"]), (LOOPS, "T"))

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

    def test_links_of_sidecar_files(self):
        audio.tone(self.path("a.flac"))
        os.mkdir(self.path("central"))
        os.symlink("central/a.json", self.path("a.loops.json"))
        with self.assertRaisesRegex(FileNotFoundError, "link to a missing file"):
            files.read_sidecar(self.path("a.flac"))
        for text in ("old", "new"):
            with open(self.path("central/a.json"), "w", encoding="utf-8") as f:
                f.write("old")
            files.write_sidecar(self.path("a.flac"), text)
            self.assertTrue(os.path.islink(self.path("a.loops.json")))
            with open(self.path("central/a.json"), encoding="utf-8") as f:
                self.assertEqual(f.read(), text + "\n")

    def test_nothing_is_written_if_the_audio_changed(self):
        audio.tone(self.path("a.flac"))
        with mock.patch.object(files, "_audio_hash", side_effect=["one", "two"]), self.assertRaises(files.TagError):
            files.write_tags(self.path("a.flac"), {"LOOPS": LOOPS})
        self.assertNotIn("LOOPS", files.read_tags(self.path("a.flac")))
        self.assertEqual(os.listdir(self.folder), ["a.flac"])


if __name__ == "__main__":
    unittest.main()

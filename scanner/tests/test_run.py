import json
import os
import tempfile
import unicodedata
import unittest
from unittest import mock

from mx_scanner import files, rules, run
from mx_scanner.__main__ import parse_settings
from mx_scanner.state import State
from mx_scanner.worker import WorkerCrash
from tests import audio

RATE = 44100
GOOD = [(RATE // 10, RATE, 0.99), (RATE // 10 + 10, RATE + 10, 0.98), (RATE // 10 + 20, RATE + 20, 0.97)]
BEATS = {"tempo": 120.0, "positions": [1, 2, 3], "downbeats": [0]}


class FakeAnalyzer:
    """The scan without the audio analysis: every track has the loop GOOD, except when the test says otherwise."""

    calls = []
    results = {}

    def __init__(self, threads):
        pass

    def analyze(self, path, with_beats, timeout):
        name = os.path.basename(path)
        self.calls.append(name)
        answers = self.results.get(name, [GOOD])
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, Exception):
            raise answer
        return {"rate": RATE, "samples": 2 * RATE, "candidates": answer, "beats": BEATS if with_beats else None}

    def close(self):
        pass


class RunTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.music, self.state_folder = os.path.join(folder.name, "music"), os.path.join(folder.name, "state")
        os.mkdir(self.music)
        os.mkdir(self.state_folder)
        FakeAnalyzer.calls, FakeAnalyzer.results = [], {}
        patch = mock.patch.object(run, "Analyzer", FakeAnalyzer)
        patch.start()
        self.addCleanup(patch.stop)

    def track(self, name, **tags):
        path = os.path.join(self.music, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        audio.tone(path, RATE, 2)
        if tags:
            files.write_tags(path, tags)
        return path

    def scan(self, *arguments):
        """Returns the counts and the names of the analyzed files."""
        settings = parse_settings(["--music", self.music, "--state", self.state_folder, *arguments], {"MX_JOBS": "2"})
        FakeAnalyzer.calls.clear()
        state = State(self.state_folder, settings.output)
        try:
            self.lines = []
            return run.Scanner(settings, state, self.lines.append).run(), sorted(FakeAnalyzer.calls)
        finally:
            state.write_report()
            state.close()

    def sidecar(self, name):
        with open(os.path.join(self.music, name + files.SIDECAR_SUFFIX), encoding="utf-8") as f:
            return json.load(f)

    def test_second_run_does_nothing(self):
        names = ["Ünï/曲「夜」.flac", "a [Live] 'x' \"y\".m4a", "b.mp3"]
        for name in names:
            self.track(name)
        for ignored in ("._b.mp3", "@eaDir/b.mp3", ".hidden/c.mp3"):
            path = os.path.join(self.music, ignored)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(b"not audio")
        self.assertEqual(self.scan()[0], {"unchanged": 0, "accepted": 3})
        self.assertEqual([loop["status"] for loop in self.sidecar("Ünï/曲「夜」")["loops"]], ["accepted"])
        self.assertEqual(self.scan(), ({"unchanged": 3}, []))
        self.assertEqual(self.scan("--force")[0], {"unchanged": 0, "accepted": 3})

    def test_what_makes_a_file_scanned_again(self):
        for name in ("a.mp3", "b.mp3", "c.mp3"):
            self.track(name)
        self.scan()
        os.utime(os.path.join(self.music, "a.mp3"), (1, 1))
        os.unlink(os.path.join(self.music, "b.loops.json"))
        self.assertEqual(self.scan()[1], ["a.mp3", "b.mp3"])
        self.assertEqual(self.scan("--min-score", "0.9")[1], ["a.mp3", "b.mp3", "c.mp3"])

    def test_dry_run_writes_nothing_and_does_not_hide_files_from_the_real_one(self):
        self.track("a.mp3")
        self.assertEqual(self.scan("--output", "none")[0], {"unchanged": 0, "accepted": 1})
        self.assertEqual(os.listdir(self.music), ["a.mp3"])
        with open(os.path.join(self.state_folder, "report.tsv"), encoding="utf-8") as f:
            self.assertIn("a.mp3\taccepted\t1\t0\t0\t0.99\t0.1\t1.0\t0.9\t0.0\t120.0\t3\t2.0", f.read())
        self.assertEqual(self.scan()[1], ["a.mp3"])

    def test_one_failing_or_crashing_file_never_stops_the_run(self):
        for name in ("a.mp3", "b.mp3", "c.mp3", "d.mp3"):
            self.track(name)
        with open(os.path.join(self.music, "e.mp3"), "wb") as f:
            f.write(b"not audio")
        FakeAnalyzer.results = {"a.mp3": [WorkerCrash("died"), GOOD], "b.mp3": [WorkerCrash("died")], "c.mp3": [ValueError("bug")]}
        counts, calls = self.scan()
        self.assertEqual(counts, {"unchanged": 0, "accepted": 2, "failed": 3})
        self.assertEqual(calls, ["a.mp3", "a.mp3", "b.mp3", "b.mp3", "c.mp3", "d.mp3"])  # crashes: tried twice
        self.assertIn("ValueError: bug", "\n".join(self.lines))
        self.assertEqual(self.scan()[1], ["b.mp3", "b.mp3", "c.mp3"])

    def test_no_loop_no_sidecar_but_beats_are_enough(self):
        self.track("a.mp3")
        FakeAnalyzer.results = {"a.mp3": [[]]}
        self.assertEqual(self.scan("--beats", "0")[0], {"unchanged": 0, "no-loop": 1})
        self.assertEqual(os.listdir(self.music), ["a.mp3"])
        self.scan()
        self.assertEqual((self.sidecar("a")["loops"], self.sidecar("a")["beats"]), ([], BEATS))

    def test_unreadable_sidecar_is_never_overwritten(self):
        path = files.sidecar_path(self.track("a.mp3"))
        with open(path, "w", encoding="utf-8") as f:
            f.write("{ my notes")
        self.assertEqual(self.scan(), ({"unchanged": 0, "unreadable-loops": 1}, []))  # not even analyzed
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "{ my notes")

    def test_a_loops_tag_that_cannot_be_read_is_never_hidden(self):
        text = '{"version": 1, "loops": [{"id": "mine", "start": 600, "end": 40000},]}'  # the plugin accepts the last comma
        path = self.track("a.m4a", LOOPS=text)
        for output in ("sidecar", "both", "tags", "none"):
            self.assertEqual(self.scan("--output", output), ({"unchanged": 0, "unreadable-loops": 1}, []))
            self.assertIn("LOOPS tag: invalid JSON", self.lines[-1])
        self.assertEqual((os.listdir(self.music), files.read_tags(path)["LOOPS"]), (["a.m4a"], text))
        # Loops written by a person in the sidecar file hide the tag already
        with open(files.sidecar_path(path), "w", encoding="utf-8") as f:
            f.write('{"loops": [{"id": "other", "start": 7, "end": 900}]}')
        with mock.patch.object(rules, "DUPLICATE_DISTANCE", 0.01):
            self.assertEqual(self.scan()[0], {"unchanged": 0, "accepted": 1})
        self.assertEqual(self.sidecar("a")["loops"][0]["id"], "other")
        self.assertEqual(self.scan("--output", "both")[0], {"unchanged": 0, "unreadable-loops": 1})

    def test_manual_loops_of_the_sidecar_and_of_the_tags_stay_the_default(self):
        self.track("legacy.flac", LOOPSTART="500", LOOPLENGTH="44100")
        self.track("json.flac", LOOPS='{"loops": [{"id": "mine", "start": 7, "end": 900}]}')
        with open(files.sidecar_path(self.track("sidecar.mp3")), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "loops": [{"id": "mine", "start": 7, "end": 900, "default": True, "x": 1}]}, f)
        with mock.patch.object(rules, "DUPLICATE_DISTANCE", 0.01):  # the tracks of this test last 2 s
            self.scan()
        self.assertEqual(self.sidecar("legacy")["loops"][0],
                         {"id": "loop-1", "start": 500, "end": 44600, "source": "manual", "default": True})
        self.assertEqual(self.sidecar("json")["loops"][0], {"id": "mine", "start": 7, "end": 900})
        self.assertEqual(self.sidecar("sidecar")["loops"][0], {"id": "mine", "start": 7, "end": 900, "default": True, "x": 1})
        for name in ("legacy", "json", "sidecar"):
            self.assertEqual([loop.get("default") for loop in self.sidecar(name)["loops"][1:]], [None], name)

    def test_nothing_is_rewritten_when_nothing_is_detected(self):
        FakeAnalyzer.results = {"mine.mp3": [[]], "legacy.flac": [[]]}
        path, text = files.sidecar_path(self.track("mine.mp3")), '{"loops": [{"start": 7, "end": 900}]}'
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        self.track("legacy.flac", LOOPSTART="500", LOOPLENGTH="44100")
        self.scan("--beats", "0")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), text)
        self.assertFalse(os.path.exists(os.path.join(self.music, "legacy.loops.json")))
        # A sidecar file without loops does not hide the tags: no copy, which would not follow their changes.
        self.scan()
        self.assertEqual((self.sidecar("legacy")["loops"], self.sidecar("legacy")["beats"]), ([], BEATS))

    def test_tags(self):
        paths = [self.track("a" + extension) for extension in (".flac", ".mp3", ".m4a", ".ogg")]
        self.track("wav.wav")
        self.assertEqual(self.scan("--output", "tags")[0], {"unchanged": 0, "accepted": 4})
        for path in paths:
            tags = files.read_tags(path)
            self.assertEqual((tags["LOOPSTART"], tags["LOOPLENGTH"]), ("4410", "39690"))
            doc = json.loads(tags["LOOPS"])
            self.assertEqual((len(doc["loops"]), "beats" in doc), (1, False))
        self.assertFalse(any(name.endswith(".json") for name in os.listdir(self.music)))
        self.assertEqual(self.scan("--output", "tags"), ({"unchanged": 4}, []))  # although the tags changed the files

        # Another result replaces the tags of the first scan; no accepted loop, no LOOPSTART
        FakeAnalyzer.results = {"a.flac": [[(100, 40000, 0.9)]], "a.mp3": [[]]}
        self.scan("--output", "tags", "--force")
        self.assertNotIn("LOOPSTART", files.read_tags(paths[0]))
        self.assertIn('"suggested"', files.read_tags(paths[0])["LOOPS"])
        self.assertEqual(set(files.read_tags(paths[1])) & {"LOOPS", "LOOPSTART", "LOOPLENGTH"}, set())

    def test_legacy_tags_written_by_somebody_else_are_never_touched(self):
        path = self.track("a.flac", LOOPSTART="500", LOOPLENGTH="44100")
        other = self.track("b.flac", LOOP_START="0.5")
        for _ in range(2):
            self.scan("--output", "both", "--force")
            self.assertEqual({k: v for k, v in files.read_tags(path).items() if k.startswith("LOOPST") or k.startswith("LOOPL")},
                             {"LOOPSTART": "500", "LOOPLENGTH": "44100"})
            self.assertEqual(json.loads(files.read_tags(path)["LOOPS"])["loops"][0]["start"], 500)
            self.assertNotIn("LOOPSTART", files.read_tags(other))

    def test_legacy_tags_follow_the_loops_tag(self):
        def legacy():
            tags = files.read_tags(path)
            return tags.get("LOOPSTART"), tags.get("LOOPLENGTH")

        def change(**fields):
            doc = json.loads(files.read_tags(path)["LOOPS"])
            doc["loops"][0].update(fields)
            files.write_tags(path, {"LOOPS": json.dumps(doc)})
            self.scan("--output", "tags")
            self.assertEqual(json.loads(files.read_tags(path)["LOOPS"])["loops"][0]["start"], fields["start"])

        path = self.track("a.flac")
        self.scan("--output", "tags")
        self.assertEqual(legacy(), ("4410", "39690"))
        change(source="manual", start=5000)  # a person moved the loop: the old positions must not stay
        self.assertEqual(legacy(), (None, None))
        change(id="mine", start=6000)
        self.assertEqual(legacy(), (None, None))
        files.write_tags(path, {"LOOPS": None})  # the person deleted it: it does not come back
        self.scan("--output", "tags")
        self.assertEqual([loop["source"] for loop in json.loads(files.read_tags(path)["LOOPS"])["loops"]], ["auto"])

    def test_tags_changed_by_another_program_are_not_lost(self):
        path = self.track("a.flac")
        read_tags = files.read_tags

        def edit(*arguments):  # just before the tags are written
            tags = read_tags(*arguments)
            if FakeAnalyzer.calls:
                files.write_tags(path, {"TITLE": "New"})
            return tags

        with mock.patch.object(files, "read_tags", edit):
            self.assertEqual(self.scan("--output", "tags")[0], {"unchanged": 0, "failed": 1})
        self.assertIn("another program", self.lines[-1])
        self.assertEqual((read_tags(path)["TITLE"], read_tags(path).get("LOOPS")), ("New", None))
        self.assertEqual(self.scan("--output", "tags")[0], {"unchanged": 0, "accepted": 1})

    def test_both_outputs_are_the_same_without_the_beats(self):
        path = self.track("a.m4a")
        self.scan("--output", "both")
        doc = self.sidecar("a")
        self.assertEqual(doc.pop("beats"), BEATS)
        self.assertEqual(json.loads(files.read_tags(path)["LOOPS"]), doc)

    def test_temporary_files_of_a_killed_scan_are_removed(self):
        self.track("Album/a.mp3")
        leftover = os.path.join(self.music, "Album", files.TEMPORARY_PREFIX + "x.tmp")
        open(leftover, "w").close()
        self.scan()
        self.assertTrue(os.path.exists(leftover))  # recent: maybe another scan is writing it
        os.utime(leftover, (1, 1))
        self.scan("--output", "none")
        self.assertTrue(os.path.exists(leftover))
        self.scan()
        self.assertEqual(sorted(os.listdir(os.path.dirname(leftover))), ["a.loops.json", "a.mp3"])

    def test_broken_links_and_odd_names_do_not_stop_the_run(self):
        self.track("a.mp3")
        os.symlink("nowhere", os.path.join(self.music, "b.mp3"))
        name = os.fsdecode(b"caf\xe9")
        os.rename(self.track("c.mp3"), os.path.join(self.music, name + ".mp3"))
        self.assertEqual(self.scan(), ({"unchanged": 0, "accepted": 2, "failed": 1}, ["a.mp3", name + ".mp3"]))
        self.assertEqual(len(self.sidecar(name)["loops"]), 1)
        self.assertEqual(self.scan(), ({"unchanged": 2, "failed": 1}, []))

    def test_a_file_changed_during_its_analysis_is_scanned_again(self):
        path = self.track("a.mp3")

        class Copying(FakeAnalyzer):
            def analyze(self, *arguments):
                result = super().analyze(*arguments)
                os.utime(path, (5, 5))
                return result

        for output in ("sidecar", "tags"):
            os.utime(path, (4, 4))
            with mock.patch.object(run, "Analyzer", Copying):
                self.assertEqual(self.scan("--output", output)[0], {"unchanged": 0, "failed": 1})
            self.assertEqual((os.listdir(self.music), files.read_tags(path).get("LOOPS")), (["a.mp3"], None))
        self.assertEqual(self.scan()[0], {"unchanged": 0, "accepted": 1})

    def test_one_folder_that_is_not_writable(self):
        self.track("no/a.mp3")
        self.track("yes/b.mp3")
        access = os.access
        with mock.patch("os.access", lambda path, mode: not path.endswith("/no") and access(path, mode)):
            self.assertEqual(self.scan(), ({"unchanged": 0, "accepted": 1, "failed": 1}, ["b.mp3"]))
            for _ in range(4):  # not an error of the run, even when nothing else is left to do
                self.assertEqual(self.scan(), ({"unchanged": 1, "failed": 1}, []))
        self.assertEqual(self.scan(), ({"unchanged": 1, "accepted": 1}, ["a.mp3"]))  # the permissions were fixed

    def test_two_files_with_the_same_sidecar(self):
        self.track("a.mp3")
        self.track("a.flac")
        self.assertEqual(self.scan("--output", "tags")[1], ["a.flac", "a.mp3"])  # each one has its own tags
        self.assertEqual(self.scan()[1], ["a.flac"])
        self.assertIn("WARNING: a.mp3 is not scanned", self.lines[0])
        self.assertEqual(self.scan()[0], {"unchanged": 1})

    def test_loops_of_a_file_with_the_same_name_are_not_hidden(self):
        self.track("json.flac")
        self.track("json.mp3", LOOPS='{"loops": [{"start": 7, "end": 900}]}')
        self.track("legacy.flac")
        audio.tone(os.path.join(self.music, "legacy.opus"), 48000, 2)
        files.write_tags(os.path.join(self.music, "legacy.opus"), {"LOOPSTART": "500", "LOOPLENGTH": "95000"})
        self.track("unreadable.flac")
        self.track("unreadable.mp3", LOOPS="{,}")
        before = sorted(os.listdir(self.music))
        for output in ("none", "both", "sidecar", "sidecar"):  # tried at each run: the other file may have changed
            self.assertEqual(self.scan("--output", output), ({"unchanged": 0, "shared-sidecar": 3}, []))
        self.assertIn("legacy.opus. Rename", "\n".join(self.lines))
        self.assertEqual(sorted(os.listdir(self.music)), before)
        self.assertNotIn("LOOPS", files.read_tags(os.path.join(self.music, "json.flac")))

        # A person already put loops in the shared file, or removed those of the tags
        with open(os.path.join(self.music, "json.loops.json"), "w", encoding="utf-8") as f:
            f.write('{"loops": [{"start": 7, "end": 900}]}')
        files.write_tags(os.path.join(self.music, "legacy.opus"), {"LOOPSTART": None, "LOOPLENGTH": None})
        with open(os.path.join(self.music, "unreadable.mp3"), "wb") as f:
            f.write(b"not audio")
        with mock.patch.object(rules, "DUPLICATE_DISTANCE", 0.01):
            self.assertEqual(self.scan()[0], {"unchanged": 0, "accepted": 3})

    def test_path_filter(self):
        decomposed = unicodedata.normalize("NFD", "ダンス")
        for name in ("Album [1]/a.mp3", "Album [1]/b.flac", "Album 2/a.mp3", decomposed + "/c.mp3"):
            self.track(name)
        self.assertEqual(self.scan("--path", "Album [1]")[1], ["a.mp3", "b.flac"])
        self.assertEqual(self.scan("--path", "Album [1]/a.mp3", "--force")[1], ["a.mp3"])
        self.assertEqual(self.scan("--path", "*.mp3", "--force")[1], ["a.mp3", "a.mp3", "c.mp3"])
        self.assertEqual(self.scan("--path", "ダンス", "--force")[1], ["c.mp3"])
        with self.assertRaisesRegex(run.ScanError, "nothing"):
            self.scan("--path", "nothing")

    def test_empty_or_read_only_music_folder(self):
        with self.assertRaisesRegex(run.ScanError, "mounted"):
            self.scan()
        self.track("a.mp3")
        with mock.patch("os.access", return_value=False):
            with self.assertRaisesRegex(run.ScanError, "read-only"):
                self.scan()
            leftover = os.path.join(self.music, files.TEMPORARY_PREFIX + "x" + files.TEMPORARY_SUFFIX)
            open(leftover, "w").close()
            os.utime(leftover, (1, 1))
            with mock.patch("os.unlink", side_effect=OSError("read-only")), self.assertRaisesRegex(run.ScanError, "read-only"):
                self.scan()
            self.assertEqual(self.scan("--output", "none")[0], {"unchanged": 0, "accepted": 1})


    def test_a_high_sample_rate_needs_more_memory(self):
        audio.tone(os.path.join(self.music, "a.flac"), 96000, 2)
        audio.tone(os.path.join(self.music, "b.flac"), 32000, 2)
        with mock.patch.object(run.MemoryBudget, "reserve", autospec=True, side_effect=run.MemoryBudget.reserve) as reserve:
            self.scan("--jobs", "1")
        self.assertEqual([call.args[1] for call in reserve.call_args_list], [2 * 2 * 5.5, 2 * 5.5])


class MemoryBudgetTests(unittest.TestCase):
    def test_a_track_bigger_than_the_budget_runs_alone(self):
        budget = run.MemoryBudget(1000)
        with budget.reserve(5000):
            self.assertEqual(budget._free, 0)
        with budget.reserve(400), budget.reserve(600):
            self.assertEqual(budget._free, 0)
        self.assertEqual(budget._free, 1000)


class SettingsTests(unittest.TestCase):
    def test_environment_and_options(self):
        settings = parse_settings(["--jobs", "3"], {"MX_JOBS": "7", "MX_OUTPUT": "both", "MX_FORCE": "true", "MX_BEATS": "",
                                                    "MX_MIN_SCORE": "0.9"})
        self.assertEqual((settings.jobs, settings.output, settings.force, settings.beats, settings.min_score),
                         (3, "both", True, True, 0.9))
        for bad in ({"MX_OUTPUT": "disk"}, {"MX_FORCE": "maybe"}, {"MX_JOBS": "x"}, {"MX_JOBS": "-1"}, {"MX_MIN_SCORE": "95"},
                    {"MX_TIMEOUT": "0"}, {"MX_MAX_LOOPS": "-1"}):
            with self.subTest(bad), self.assertRaises(SystemExit), mock.patch("sys.stderr"):
                parse_settings([], bad)


if __name__ == "__main__":
    unittest.main()

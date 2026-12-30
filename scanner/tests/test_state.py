import os
import tempfile
import unittest
from types import SimpleNamespace

from mx_scanner.state import AlreadyRunning, State


def stat(size=10, mtime=20):
    return SimpleNamespace(st_size=size, st_mtime_ns=mtime)


class StateTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.state = State(self.folder, "sidecar")
        self.addCleanup(lambda: self.state.close())

    def record(self, outcome="accepted", has_sidecar=True, path="a.mp3", **row):
        self.state.record(path, stat(), "s1", has_sidecar, {"file": path, "outcome": outcome, **row})

    def test_a_scanned_file_is_done_until_something_changes(self):
        self.assertFalse(self.state.is_done("a.mp3", stat(), "s1", True))
        self.record()
        self.assertTrue(self.state.is_done("a.mp3", stat(), "s1", True))
        self.assertFalse(self.state.is_done("a.mp3", stat(size=11), "s1", True))
        self.assertFalse(self.state.is_done("a.mp3", stat(mtime=21), "s1", True))
        self.assertFalse(self.state.is_done("a.mp3", stat(), "s2", True))
        self.assertFalse(self.state.is_done("a.mp3", stat(), "s1", False))  # sidecar deleted

    def test_no_loop_is_an_outcome_too(self):
        self.record("no-loop", has_sidecar=False)
        self.assertTrue(self.state.is_done("a.mp3", stat(), "s1", False))

    def test_the_state_survives_the_process_and_depends_on_the_output(self):
        self.record()
        self.state.close()
        self.state = State(self.folder, "tags")
        self.assertFalse(self.state.is_done("a.mp3", stat(), "s1", True))
        self.state.close()
        self.state = State(self.folder, "sidecar")
        self.assertTrue(self.state.is_done("a.mp3", stat(), "s1", True))

    def test_failures_are_tried_three_times(self):
        for _ in range(3):
            self.assertFalse(self.state.is_done("a.mp3", stat(), "s1", False))
            self.record("failed", has_sidecar=False)
        self.assertTrue(self.state.is_done("a.mp3", stat(), "s1", False))
        self.assertFalse(self.state.is_done("a.mp3", stat(mtime=21), "s1", False))

    def test_only_failures_count_as_attempts(self):
        for _ in range(3):
            self.record("no-loop", has_sidecar=False)
        self.record("failed", has_sidecar=False)
        self.assertFalse(self.state.is_done("a.mp3", stat(), "s1", False))

    def test_a_name_that_is_not_valid_utf8(self):
        path = os.fsdecode(b"caf\xe9.mp3")
        self.record(path=path)
        self.state.forget_missing({path})
        self.assertTrue(self.state.is_done(path, stat(), "s1", True))
        self.state.write_report()
        with open(os.path.join(self.folder, "report.tsv"), encoding="utf-8") as f:
            self.assertIn("caf\\udce9.mp3\taccepted", f.read().replace("\\\\", "\\"))

    def test_an_unreadable_sidecar_is_looked_at_again(self):
        self.record("unreadable-loops")
        self.assertFalse(self.state.is_done("a.mp3", stat(), "s1", True))

    def test_only_one_scan_at_a_time(self):
        with self.assertRaises(AlreadyRunning):
            State(self.folder, "sidecar")

    def test_report(self):
        self.record(path="b \"q\" [1].mp3", best_score=0.99)
        self.record("failed", path="音\t楽.mp3", message="two\nlines")
        self.record(path="gone.mp3")
        self.record(path="c  two  spaces.mp3")
        self.state.forget_missing({"b \"q\" [1].mp3", "音\t楽.mp3", "c  two  spaces.mp3"})
        self.state.write_report()
        with open(os.path.join(self.folder, "report.tsv"), encoding="utf-8") as f:
            lines = [line.rstrip("\n").split("\t") for line in f]
        self.assertEqual([len(line) for line in lines], [15, 15, 15, 15])
        self.assertEqual((lines[1][0], lines[1][5]), ("b \"q\" [1].mp3", "0.99"))
        self.assertEqual(lines[2][0], "c  two  spaces.mp3")
        self.assertEqual((lines[3][0], lines[3][1], lines[3][-1]), ("音 楽.mp3", "failed", "two lines"))


if __name__ == "__main__":
    unittest.main()

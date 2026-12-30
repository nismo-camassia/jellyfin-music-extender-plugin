import os
import signal
import subprocess
import time
import unittest

from mx_scanner.detect import AnalysisError
from mx_scanner.worker import Analyzer, WorkerCrash


def fake_analysis(pipe, folder, threads):
    """Stands for the analysis process: the "path" is what to do."""
    os.setpgrp()
    while True:
        action, _ = pipe.recv()
        if action == "crash":
            os.kill(os.getpid(), signal.SIGSEGV)
        elif action == "memory":
            os.kill(os.getpid(), signal.SIGKILL)
        elif action == "hang":
            subprocess.run(["sleep", "300"])
        pipe.send(("bad file", None) if action == "error" else (None, (action, os.getpid(), folder)))


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.analyzer = Analyzer(1, fake_analysis)
        self.addCleanup(self.analyzer.close)

    def run_action(self, action, timeout=20):
        return self.analyzer.analyze(action, True, timeout)

    def test_the_process_is_reused(self):
        self.assertEqual(self.run_action("a")[1], self.run_action("b")[1])

    def test_an_error_does_not_stop_the_process(self):
        pid = self.run_action("a")[1]
        with self.assertRaisesRegex(AnalysisError, "bad file"):
            self.run_action("error")
        self.assertEqual(self.run_action("b")[1], pid)

    def test_a_crash_is_reported_and_the_next_file_works(self):
        for action, message in (("crash", "exit code -11"), ("memory", "out of memory")):
            with self.subTest(action):
                with self.assertRaisesRegex(WorkerCrash, message):
                    self.run_action(action)
                self.assertEqual(self.run_action("next")[0], "next")

    def test_a_hang_is_stopped_with_its_children_and_its_files(self):
        folder = self.run_action("a")[2]
        started = time.monotonic()
        with self.assertRaisesRegex(WorkerCrash, "stopped after 1 s"):
            self.run_action("hang", timeout=1)
        self.assertLess(time.monotonic() - started, 10)
        self.assertFalse(os.path.exists(folder))
        self.assertNotIn(b"sleep\x00300", b"".join(self.command_lines()))
        self.assertEqual(self.run_action("next")[0], "next")

    @staticmethod
    def command_lines():
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    yield f.read()
            except OSError:
                pass


if __name__ == "__main__":
    unittest.main()

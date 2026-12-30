"""The real analysis, on synthetic songs whose loop and beats are known. Takes about a minute."""

import os
import tempfile
import unittest

import numpy as np

from mx_scanner import detect, rules
from mx_scanner.worker import Analyzer
from tests import audio


class AnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.analyzer = Analyzer(threads=4)

    @classmethod
    def tearDownClass(cls):
        cls.analyzer.close()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def test_positions_are_samples_of_ffmpeg_in_every_format(self):
        """A loop lasts a whole number of patterns, and the beats fall on the real ones: no codec delay, right rate."""
        for extension, rate in ((".flac", 44100), (".flac", 48000), (".m4a", 48000), (".mp3", 44100), (".mp3", 48000),
                                (".ogg", 44100), (".opus", 48000)):
            with self.subTest(extension, rate=rate):
                path = os.path.join(self.folder, f"{rate}{extension}")
                beats, length = audio.song(path, rate)
                self.assertEqual(detect.probe(path)[0], rate)
                result = self.analyzer.analyze(path, True, 300)

                self.assertEqual((result["rate"], result["samples"]), audio.decoded_samples(path))
                start, end, score = result["candidates"][0]
                self.assertGreater(score, 0.95)
                repeats = (end - start) / rate / length
                self.assertAlmostEqual(repeats * length, round(repeats) * length, delta=0.0002)  # seam.py: 10 samples at most
                self.assertIsNotNone(rules.loop_length(result["candidates"], rate))

                grid = np.array(result["beats"]["positions"]) / rate
                errors = np.array([(grid - beat)[np.abs(grid - beat).argmin()] for beat in beats[2:-2]])
                self.assertLess(np.abs(np.median(errors)), 0.012)
                self.assertLess(np.abs(errors).max(), 0.030)
                self.assertAlmostEqual(result["beats"]["tempo"], 120, delta=0.5)

    def test_silence_and_noise_have_no_loop(self):
        path = os.path.join(self.folder, "silence.flac")
        audio.subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:d=10", path], check=True)
        result = self.analyzer.analyze(path, True, 300)
        self.assertEqual((result["candidates"], result["beats"]), ([], None))

    def test_very_short_file(self):
        path = os.path.join(self.folder, "short.flac")
        audio.tone(path, 44100, 0.05)
        self.assertEqual(self.analyzer.analyze(path, True, 300)["beats"], None)

    def test_a_file_that_does_not_tell_its_length(self):
        path = os.path.join(self.folder, "stream.flac")
        with open(path, "wb") as f:
            audio.subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=r=44100:d=12.5", "-f", "flac", "-"],
                                 stdout=f, check=True)
        rate, duration = detect.probe(path)
        self.assertEqual(rate, 44100)
        self.assertAlmostEqual(duration, 12.5, places=2)

    def test_not_audio(self):
        path = os.path.join(self.folder, "bad.flac")
        with open(path, "wb") as f:
            f.write(b"not audio")
        with self.assertRaisesRegex(detect.AnalysisError, "cannot decode"):
            self.analyzer.analyze(path, True, 300)
        with self.assertRaisesRegex(detect.AnalysisError, "not a readable audio file"):
            detect.probe(path)


if __name__ == "__main__":
    unittest.main()

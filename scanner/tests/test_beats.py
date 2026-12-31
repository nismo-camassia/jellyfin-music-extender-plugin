import unittest

import numpy as np

from mx_scanner import beats

RATE = 48000


def tracker(times):
    """What the tracker gives: times rounded to its 20 ms frames, a little late."""
    return np.round((np.asarray(times) + beats.LATENCY) * 50) / 50


def errors_ms(times, result):
    return 1000 * np.abs(np.array(result["positions"]) / RATE - times)


class BeatsTests(unittest.TestCase):
    def test_the_grid_is_much_more_precise_than_the_frames(self):
        times = 0.31 + np.arange(200) * 60 / 128.02
        self.assertGreater(1000 * np.abs(tracker(times) - times - beats.LATENCY).max(), 9)
        result = beats.to_document(tracker(times), [], RATE, 200 * RATE)
        self.assertLess(errors_ms(times, result).max(), 4)
        self.assertLess(errors_ms(times, result).mean(), 1.5)
        self.assertAlmostEqual(result["tempo"], 128.02, delta=0.05)

    def test_the_grid_follows_a_changing_tempo(self):
        times = 0.5 + np.cumsum(60 / np.linspace(100, 130, 150))
        errors = errors_ms(times, beats.to_document(tracker(times), [], RATE, 200 * RATE))
        raw = 1000 * np.abs(tracker(times) - times - beats.LATENCY)
        self.assertLess(errors.max(), 10)
        self.assertLess(errors.mean(), raw.mean())

    def test_a_break_does_not_bend_the_grid(self):
        times = np.concatenate([0.5 + np.arange(40) * 0.5, 23.1 + np.arange(40) * 0.5])
        self.assertLess(errors_ms(times, beats.to_document(tracker(times), [], RATE, 200 * RATE)).max(), 11)

    def test_downbeats_are_indexes(self):
        found = tracker(0.5 + np.arange(16) * 0.5)
        self.assertEqual(beats.to_document(found, found[1::4], RATE, 20 * RATE)["downbeats"], [1, 5, 9, 13])
        self.assertNotIn("downbeats", beats.to_document(found, [], RATE, 20 * RATE))

    def test_positions_stay_inside_the_track_and_increase(self):
        found = np.arange(20) * 0.5
        result = beats.to_document(found, found[::4], RATE, int(9.2 * RATE))
        self.assertTrue(all(0 <= p < 9.2 * RATE for p in result["positions"]))
        self.assertEqual(result["positions"], sorted(set(result["positions"])))
        self.assertEqual(len(result["positions"]), 18)  # the one before the start and the last one are out
        self.assertEqual(result["downbeats"][0], 3)

    def test_a_few_beats_are_not_a_grid(self):
        self.assertIsNone(beats.to_document([1, 2, 3], [], RATE, 10 * RATE))
        self.assertIsNone(beats.to_document([], [], RATE, 10 * RATE))


if __name__ == "__main__":
    unittest.main()

import unittest

import numpy as np

from mx_scanner import seam

RATE = 44100
START, LENGTH = 3 * RATE, 10 * RATE + 123
END = START + LENGTH


def music(seconds, seed=1):
    """Something that never repeats: noise, softened like real music. Two channels."""
    noise = np.random.default_rng(seed).standard_normal((int(seconds * RATE), 2))
    return np.cumsum(noise - np.vstack([np.zeros((8, 2)), noise[:-8]]), axis=0).astype(np.float32) * 0.05


def looped(before=START, after=2 * RATE):
    """An intro, then the same LENGTH samples again and again, up to a while after the end of the first loop."""
    pattern = music(LENGTH / RATE + 1)[:LENGTH]
    return np.concatenate([pattern[LENGTH - before:], pattern, pattern[:after]])


def end(audio, start, end):
    return seam.exact_end(audio, audio.mean(axis=1), RATE, start, end)


class SeamTests(unittest.TestCase):
    def test_the_end_moves_to_the_exact_repetition(self):
        audio = looped()
        for shift in (-650, -100, -1, 0, 1, 37, 441, 650):
            with self.subTest(shift):
                self.assertEqual(end(audio, START, END + shift), END)

    def test_a_repetition_that_is_too_far_is_left_alone(self):
        for shift in (-700, 700, 5000):
            self.assertEqual(end(looped(), START, END + shift), END + shift)

    def test_the_same_music_on_one_side_only_is_enough(self):
        after, before = looped(), looped()
        after[:START] = music(3, seed=7)  # an intro of its own: only what follows is the same
        before[END:] = music(2, seed=8)  # an ending of its own: only what precedes is the same
        self.assertEqual([end(audio, START, END - 200) for audio in (after, before)], [END, END])

    def test_close_to_the_start_and_to_the_end_of_the_track(self):
        for before, after in ((0, RATE), (5, RATE), (RATE, 0), (RATE, 300), (RATE, 5)):
            with self.subTest(before=before, after=after):
                audio = looped(before, after)
                expected = before + LENGTH
                found = end(audio, before, expected - 200)
                # Without anything on one side to check the result against, nothing is moved
                self.assertEqual(found, expected if min(before, after) >= 2 else expected - 200)
                self.assertLessEqual(end(audio, before, len(audio)), len(audio))

    def test_other_music_is_left_alone(self):
        self.assertEqual(end(music(20), START, END), END)

    def test_a_held_note_is_left_alone(self):
        """It looks the same at every period, here 10 ms: nothing tells which one is the right one."""
        t = np.arange(20 * RATE) / RATE
        note = np.sin(2 * np.pi * 100 * t)[:, None] * [[0.5, 0.4]]
        noise = 0.02 * music(20)
        self.assertEqual(end((note + noise).astype(np.float32), START, START + 5 * RATE + 100), START + 5 * RATE + 100)

    def test_a_similar_repetition_must_be_very_similar(self):
        other = music(20, seed=5)[:len(looped())]
        self.assertEqual(end(looped() + 0.05 * other, START, END - 200), END)
        self.assertEqual(end(looped() + 0.3 * other, START, END - 200), END - 200)

    def test_nothing_is_moved_when_the_seam_itself_gets_worse(self):
        audio = looped()
        audio[END - 200:END + 200] *= -1  # the music repeats, except right there
        self.assertEqual(end(audio, START, END - 400), END - 400)
        audio = looped()
        audio[END - 1:END + 1] += 1  # a click of its own, on both sides of the jump
        self.assertEqual(end(audio, START, END - 400), END - 400)

    def test_silence_and_very_short_tracks(self):
        self.assertEqual(end(np.zeros((20 * RATE, 2), np.float32), START, END), END)
        self.assertEqual(end(music(0.02), 10, 500), 500)
        self.assertEqual(end(music(0.4), 10, 8000), 8000)


if __name__ == "__main__":
    unittest.main()

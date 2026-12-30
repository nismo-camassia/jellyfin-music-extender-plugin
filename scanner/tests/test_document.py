import json
import unittest
from types import SimpleNamespace

from mx_scanner import document

RATE = 44100
SETTINGS = SimpleNamespace(min_score=0.95, suggest_score=0.85, max_loops=5)
S = RATE  # one second
GOOD = [(1 * S, 61 * S, 0.99), (11 * S, 71 * S, 0.98), (21 * S, 81 * S, 0.97)]
DOUBTFUL = [(1 * S, 61 * S, 0.9), (11 * S, 75 * S, 0.88)]
BEATS = {"tempo": 120.0, "positions": [100, 22150, 44200], "downbeats": [0]}


def parse(loops, rate=RATE, **more):
    return document.parse(json.dumps({"version": 1, "sampleRate": RATE, "loops": loops, **more}), rate)


def merge(existing=None, candidates=GOOD, inherited=(), beats=None):
    return document.merge(existing, list(inherited), candidates, beats, RATE, SETTINGS)


class MergeTests(unittest.TestCase):
    def test_new_document(self):
        doc = merge(beats=BEATS)
        self.assertEqual((doc["version"], doc["sampleRate"], doc["beats"]), (1, RATE, BEATS))
        self.assertEqual(doc["generator"]["name"], "music-extender-scanner")
        self.assertEqual(doc["loops"][0], {
            "id": f"auto-{S}-{61 * S}", "name": "Auto #1", "start": S, "end": 61 * S, "source": "auto", "score": 0.99,
            "status": "accepted", "default": True})
        self.assertEqual([loop.get("default") for loop in doc["loops"]], [True, None, None])

    def test_suggestions_are_never_the_default(self):
        doc = merge(candidates=DOUBTFUL)
        self.assertEqual([(loop["status"], loop.get("default")) for loop in doc["loops"]], [("suggested", None)] * 2)
        self.assertIsNone(document.default_loop(doc["loops"]))

    def test_no_loop_but_beats(self):
        doc = merge(candidates=[], beats=BEATS)
        self.assertEqual(doc["loops"], [])
        self.assertFalse(document.is_empty(doc))
        self.assertTrue(document.is_empty(merge(candidates=[])))

    def test_manual_loops_and_their_unknown_fields_are_kept(self):
        mine = {"id": "mine", "start": 40 * S, "end": 50 * S, "source": "manual", "xfadeMs": 30, "comment": "mine!"}
        no_source = {"name": "Sans source", "start": 5, "end": 50}
        doc = merge(parse([{"id": "auto-1-2", "start": 1, "end": 2, "source": "auto", "default": True}, mine, no_source],
                          author="somebody"))
        self.assertEqual(doc["loops"][0], mine)
        self.assertEqual(doc["loops"][1], {**no_source, "id": "loop-3"})  # the id the plugin gave it until now
        self.assertNotIn("auto-1-2", [loop["id"] for loop in doc["loops"]])
        self.assertEqual(doc["author"], "somebody")
        # The default was an automatic loop: the new best one takes its place.
        self.assertEqual([loop["id"] for loop in doc["loops"] if loop.get("default")], [f"auto-{S}-{61 * S}"])

    def test_a_manual_default_stays_the_default(self):
        mine = {"id": "mine", "start": 40 * S, "end": 50 * S, "default": True}
        doc = merge(parse([mine]))
        self.assertEqual([loop["id"] for loop in doc["loops"] if loop.get("default")], ["mine"])

    def test_a_manual_loop_that_is_the_default_by_its_place_stays_so(self):
        doc = merge(parse([{"id": "mine", "start": 40 * S, "end": 50 * S}]))
        self.assertEqual(document.default_loop(doc["loops"])["id"], "mine")
        self.assertEqual([loop for loop in doc["loops"] if loop.get("default")], [])

    def test_a_loop_validated_by_a_person_is_kept_as_it_is(self):
        validated = {"id": "auto-5-900", "start": 5, "end": 900, "source": "manual", "score": 0.9, "status": "accepted"}
        self.assertEqual(merge(parse([validated]))["loops"][0], validated)

    def test_a_rejected_automatic_loop_stays_rejected(self):
        rejected = {"id": f"auto-{S}-{61 * S}", "start": S, "end": 61 * S, "source": "auto", "status": "rejected"}
        doc = merge(parse([rejected]))
        self.assertEqual([loop["status"] for loop in doc["loops"]], ["rejected", "accepted", "accepted"])
        self.assertEqual(document.default_loop(doc["loops"])["start"], 11 * S)

    def test_the_status_is_read_like_the_plugin_does(self):
        rejected = {"id": f"auto-{S}-{61 * S}", "start": S, "end": 61 * S, "source": "auto", "status": "Rejected"}
        self.assertEqual(merge(parse([rejected]))["loops"][0], rejected)
        for status in ("Accepted", None):
            mine = {"id": "mine", "start": 40 * S, "end": 50 * S, "status": status, "default": True}
            doc = merge(parse([mine]))
            self.assertEqual((doc["loops"][0], document.default_loop(doc["loops"])["id"]), (mine, "mine"))
        unknown = {"id": "mine", "start": 40 * S, "end": 50 * S, "status": "new", "default": True}
        self.assertEqual(document.default_loop(merge(parse([unknown]))["loops"])["start"], S)

    def test_beats_are_kept_when_they_are_not_searched(self):
        self.assertEqual(merge(parse([], beats=BEATS))["beats"], BEATS)

    def test_same_result_twice(self):
        doc = merge(beats=BEATS)
        self.assertEqual(merge(document.parse(document.dumps(doc), RATE), beats=BEATS), doc)

    def test_loops_hidden_by_the_new_document_are_carried_over(self):
        legacy = document.legacy_loop({"LOOPSTART": "44100", "LOOPLENGTH": "88200"}, RATE, 100 * S)
        doc = merge(inherited=[legacy])
        self.assertEqual(document.default_loop(doc["loops"]),
                         {"id": "loop-1", "start": 44100, "end": 132300, "source": "manual", "default": True})
        # ... but not twice
        own = merge(parse([{"id": "mine", "start": 1, "end": 2}]), inherited=[legacy])
        self.assertNotIn("loop-1", [loop["id"] for loop in own["loops"]])


class ParseTests(unittest.TestCase):
    def test_unreadable_documents(self):
        for text in ("", "{not json", "[]", "{}", '{"version": 2, "loops": []}', '{"loops": {}}', '{"loops": [1]}',
                     '{"loops": [{"start": 1}]}', '{"loops": [{"start": 1.5, "end": 3}]}',
                     '{"loops": [{"start": "1", "end": 3}]}', '{"loops": [{"id": 5, "start": 1, "end": 3}]}',
                     '{"sampleRate": -44100, "loops": []}', '{"sampleRate": "44100", "loops": []}', '// comment\n{"loops": []}', b"\xff\xfe\xfa"):
            with self.subTest(text), self.assertRaises(document.UnreadableDocument):
                document.parse(text, RATE)

    def test_names_in_any_case_like_the_plugin(self):
        doc = document.parse('{"Loops": [{"ID": "a", "Start": 1, "END": 9, "Source": "auto", "Status": "rejected", "Mine": 1}],'
                             ' "SampleRate": 22050}', RATE)
        self.assertEqual(doc, {"version": 1, "sampleRate": RATE, "loops": [
            {"id": "a", "start": 2, "end": 18, "source": "auto", "status": "rejected", "Mine": 1}]})

    def test_byte_order_mark(self):
        self.assertEqual(document.parse(b'\xef\xbb\xbf{"loops": []}', RATE)["loops"], [])

    def test_positions_are_rescaled_to_the_rate_of_the_file(self):
        doc = parse([{"id": "a", "start": 44100, "end": 88200}], rate=48000,
                    beats={"tempo": 120, "positions": [0, 22050]})
        self.assertEqual((doc["sampleRate"], doc["loops"][0]["start"], doc["loops"][0]["end"]), (48000, 48000, 96000))
        self.assertEqual(doc["beats"]["positions"], [0, 24000])

    def test_ids_are_those_the_plugin_generates(self):
        loops = [{"id": id_, "start": 1, "end": 2} for id_ in ("a", "not valid", None, "a", "loop-3", "", "x" * 65)]
        self.assertEqual([loop["id"] for loop in parse(loops)["loops"]],
                         ["a", "loop-2", "loop-4", "loop-5", "loop-3", "loop-6", "loop-7"])

    def test_lists_of_numbers_are_written_on_one_line(self):
        doc = merge(beats=BEATS)
        doc["loops"][0]["name"] = "[ 1,\n 2 ]"
        text = document.dumps(doc)
        self.assertIn('"positions": [100, 22150, 44200]', text)
        self.assertEqual(json.loads(text), doc)

    def test_legacy_tags_like_the_plugin(self):
        def read(**tags):
            loop = document.legacy_loop(tags, RATE, 3 * S)
            return loop and (loop["start"], loop["end"])

        self.assertEqual(read(LOOPSTART="44100", LOOPLENGTH="88200"), (44100, 132300))
        self.assertEqual(read(LOOP_START="22050", LOOP_END="110250"), (22050, 110250))
        self.assertEqual(read(LOOPSTART="0.5", LOOPLENGTH="1.5"), (22050, 88200))
        self.assertEqual(read(LOOPSTART="44100"), (44100, 132300))
        self.assertIsNone(read(LOOPSTART="44100", LOOPLENGTH="441000"))  # past the end
        self.assertIsNone(read(LOOPSTART="abc", LOOPLENGTH="5"))
        self.assertIsNone(read(LOOPLENGTH="5"))


if __name__ == "__main__":
    unittest.main()

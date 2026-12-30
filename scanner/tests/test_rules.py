import unittest

from mx_scanner.rules import found_positions, loop_id, loop_length, select

RATE = 1000  # 1 sample = 1 ms


def pick(candidates, kept=(), min_score=0.95, suggest_score=0.85, max_loops=5):
    loops = select(candidates, RATE, list(kept), min_score, suggest_score, max_loops)
    return [(loop["start"], loop["end"], loop["status"]) for loop in loops]


class RulesTests(unittest.TestCase):
    def test_accepted_with_a_high_score_and_three_equal_lengths(self):
        self.assertEqual(
            pick([(1000, 61000, 0.99), (11000, 71050, 0.98), (21000, 81000, 0.95)]),
            [(1000, 61000, "accepted"), (11000, 71050, "accepted"), (21000, 81000, "accepted")])

    def test_only_suggested_when_the_lengths_differ_by_more_than_50_ms(self):
        self.assertEqual(
            pick([(1000, 61000, 0.99), (11000, 71051, 0.98), (21000, 81000, 0.95)]),
            [(1000, 61000, "suggested"), (11000, 71051, "suggested"), (21000, 81000, "suggested")])

    def test_only_suggested_when_there_are_less_than_three_candidates(self):
        self.assertEqual(pick([(1000, 61000, 1.0), (11000, 71000, 1.0)]),
                         [(1000, 61000, "suggested"), (11000, 71000, "suggested")])

    def test_scores_below_the_thresholds(self):
        self.assertEqual(
            pick([(0, 60000, 0.96), (10000, 70000, 0.9499), (20000, 80000, 0.85), (30000, 90000, 0.8499)]),
            [(0, 60000, "accepted"), (10000, 70000, "suggested"), (20000, 80000, "suggested")])

    def test_the_status_agrees_with_the_rounded_score_written_in_the_file(self):
        candidates = [(0, 60000, 0.949996), (10000, 70000, 0.94994), (20000, 80000, 0.9)]
        self.assertEqual([s for _, _, s in pick(candidates)], ["accepted", "suggested", "suggested"])

    def test_another_length_is_only_a_suggestion_even_with_a_high_score(self):
        candidates = [(0, 60000, 0.99), (100, 60100, 0.99), (200, 60200, 0.99), (20000, 77000, 0.98)]
        self.assertEqual(pick(candidates), [(0, 60000, "accepted"), (20000, 77000, "suggested")])

    def test_near_duplicates_are_dropped_but_count_for_the_consistency(self):
        # The three best are one and the same choice: they agree, and only one of them is offered.
        candidates = [(5000, 65000, 0.99), (5500, 65500, 0.98), (7000, 67000, 0.97), (7001, 67001, 0.96)]
        self.assertEqual(loop_length(candidates, RATE), 60000)
        self.assertEqual(pick(candidates), [(5000, 65000, "accepted"), (7001, 67001, "accepted")])

    def test_same_start_with_another_end_is_not_a_duplicate(self):
        candidates = [(5000, 65000, 0.99), (5000, 95000, 0.98), (5000, 65010, 0.97)]
        self.assertEqual([c[:2] for c in pick(candidates)], [(5000, 65000), (5000, 95000)])

    def test_at_most_max_loops_with_the_kept_ones(self):
        candidates = [(i * 5000, 60000 + i * 5000, 0.99) for i in range(10)]
        manual = [{"id": f"m{i}", "start": 1, "end": 100 + i} for i in range(3)]
        self.assertEqual(len(pick(candidates)), 5)
        self.assertEqual(len(pick(candidates, manual)), 2)
        self.assertEqual(len(pick(candidates, manual * 3)), 0)

    def test_a_candidate_similar_to_a_manual_loop_is_not_offered(self):
        candidates = [(5000, 65000, 0.99), (15000, 75000, 0.98), (25000, 85000, 0.97)]
        self.assertEqual([c[0] for c in pick(candidates, [{"id": "mine", "start": 5400, "end": 65400}])], [15000, 25000])

    def test_what_is_similar_to_a_rejected_loop_is_not_played(self):
        candidates = [(5000, 65000, 0.99), (5100, 65100, 0.98), (5101, 65101, 0.98), (25000, 85000, 0.97)]
        for status in ("rejected", "Rejected"):
            rejected = {"id": "auto-5000-65000", "start": 5000, "end": 65000, "source": "auto", "status": status}
            # Within 100 ms, it is the same loop. Within 2 s, somebody may prefer it, but has to say so.
            self.assertEqual(pick(candidates, [rejected]), [(5101, 65101, "suggested"), (25000, 85000, "accepted")])

    def test_the_positions_found_by_a_scan_are_in_the_id(self):
        self.assertEqual(found_positions(loop_id(12, 345)), (12, 345))
        for other in ("mine", "loop-1", "auto-1", "auto-1-2-3"):
            self.assertIsNone(found_positions(other))

    def test_no_candidate(self):
        self.assertEqual(pick([]), [])


if __name__ == "__main__":
    unittest.main()

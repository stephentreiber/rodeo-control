"""Tests for results.py, the single source of placings.

Run from the app folder:  python -m unittest discover tests
Uses a throwaway database file; never touches rodeo_data.db.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import database  # noqa: E402
import results  # noqa: E402


class ResultsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_db = database.DB_PATH
        database.DB_PATH = os.path.join(self.tmp.name, "test.db")
        database.init_db()
        self.conn = database.get_conn()

    def tearDown(self):
        self.conn.close()
        database.DB_PATH = self._old_db
        self.tmp.cleanup()

    # -- helpers
    def event(self, scoring_type="judged", rounds=2):
        cur = self.conn.execute(
            "INSERT INTO events (name, scoring_type) VALUES (?, ?)", ("Test", scoring_type)
        )
        eid = cur.lastrowid
        rids = {}
        for n in range(1, rounds + 1):
            rids[n] = self.conn.execute(
                "INSERT INTO rounds (event_id, name, round_number) VALUES (?, ?, ?)",
                (eid, f"Round {n}", n),
            ).lastrowid
        return eid, rids

    def comp(self, name):
        return self.conn.execute("INSERT INTO competitors (name) VALUES (?)", (name,)).lastrowid

    def add_run(self, round_id, comp_id, value, status="scored"):
        self.conn.execute(
            "INSERT INTO entries (round_id, competitor_id, score_value, status) VALUES (?, ?, ?, ?)",
            (round_id, comp_id, value, status),
        )

    # -- tests
    def test_judged_round_high_wins_with_shared_places(self):
        eid, r = self.event("judged", 1)
        a, b, c, d = (self.comp(n) for n in "ABCD")
        self.add_run(r[1], a, 85.5)
        self.add_run(r[1], b, 88.0)
        self.add_run(r[1], c, 85.5)
        self.add_run(r[1], d, None, "buck_off")
        rows = results.round_results(self.conn, eid, 1, "judged")
        self.assertEqual([x["name"] for x in rows], ["B", "A", "C"])  # tie listed by entry order
        self.assertEqual([x["position"] for x in rows], [1, 2, 3])
        self.assertEqual([x["place"] for x in rows], [1, 2, 2])
        self.assertEqual([x["tied"] for x in rows], [False, True, True])

    def test_place_labels_mark_ties(self):
        eid, r = self.event("judged", 1)
        a, b, c = (self.comp(n) for n in "ABC")
        self.add_run(r[1], a, 88.5)
        self.add_run(r[1], b, 88.5)
        self.add_run(r[1], c, 80.0)
        rows = results.round_results(self.conn, eid, 1, "judged")
        self.assertEqual([results.place_label(x) for x in rows], ["T1", "T1", "3"])
        self.assertEqual([results.place_ordinal(x) for x in rows], ["T1st", "T1st", "3rd"])

    def test_timed_round_low_wins(self):
        eid, r = self.event("timed", 1)
        a, b = self.comp("A"), self.comp("B")
        self.add_run(r[1], a, 9.4)
        self.add_run(r[1], b, 8.1)
        rows = results.round_results(self.conn, eid, 1, "timed")
        self.assertEqual([x["name"] for x in rows], ["B", "A"])

    def test_aggregate_more_head_beats_better_total(self):
        eid, r = self.event("judged", 2)
        a, b = self.comp("A"), self.comp("B")
        self.add_run(r[1], a, 90.0)            # one great ride, then bucked off
        self.add_run(r[2], a, None, "buck_off")
        self.add_run(r[1], b, 70.0)            # two modest rides
        self.add_run(r[2], b, 71.0)
        rows = results.aggregate_results(self.conn, eid, "judged")
        self.assertEqual([(x["name"], x["head"]) for x in rows], [("B", 2), ("A", 1)])

    def test_timed_aggregate_more_head_beats_lower_total(self):
        # The Copper Top bug: one fast run + a no-time must not lead the average.
        eid, r = self.event("timed", 2)
        a, b = self.comp("A"), self.comp("B")
        self.add_run(r[1], a, 8.1)
        self.add_run(r[2], a, None, "no_time")
        self.add_run(r[1], b, 10.0)
        self.add_run(r[2], b, 10.0)
        rows = results.aggregate_results(self.conn, eid, "timed")
        self.assertEqual([x["name"] for x in rows], ["B", "A"])

    def test_float_noise_still_counts_as_tie(self):
        eid, r = self.event("timed", 2)
        a, b = self.comp("A"), self.comp("B")
        self.add_run(r[1], a, 12.4)
        self.add_run(r[2], a, 10.4)   # 22.8 as a float sum: 22.799999...
        self.add_run(r[1], b, 13.2)
        self.add_run(r[2], b, 9.6)    # 22.8 as a float sum: 22.8
        rows = results.aggregate_results(self.conn, eid, "timed")
        self.assertEqual([x["place"] for x in rows], [1, 1])
        self.assertEqual([x["name"] for x in rows], ["A", "B"])  # fixed order: competitor id

    def test_rounds_sharing_a_number_rank_together(self):
        eid, r = self.event("judged", 1)
        slack = self.conn.execute(
            "INSERT INTO rounds (event_id, name, round_number) VALUES (?, ?, ?)", (eid, "Slack", 1)
        ).lastrowid
        a, b = self.comp("A"), self.comp("B")
        self.add_run(r[1], a, 80.0)
        self.add_run(slack, b, 82.0)
        rows = results.round_results(self.conn, eid, 1, "judged")
        self.assertEqual([x["name"] for x in rows], ["B", "A"])


if __name__ == "__main__":
    unittest.main()

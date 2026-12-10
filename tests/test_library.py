"""Tests for library.py. Run from the app folder: python -m unittest discover tests"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import database  # noqa: E402
import library  # noqa: E402


class LibraryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old = (database.DB_PATH, library.LIBRARY_PATH)
        database.DB_PATH = os.path.join(self.tmp.name, "rodeo.db")
        library.LIBRARY_PATH = os.path.join(self.tmp.name, "library.db")
        database.init_db()
        self.rodeo = database.get_conn()
        self.lib = library.get_conn()

    def tearDown(self):
        self.rodeo.close()
        self.lib.close()
        database.DB_PATH, library.LIBRARY_PATH = self._old
        self.tmp.cleanup()

    def comp(self, name, hometown="", sponsor=""):
        return self.rodeo.execute("INSERT INTO competitors (name, hometown, sponsor) VALUES (?, ?, ?)",
                                  (name, hometown, sponsor)).lastrowid

    def test_new_people_wait_for_approval(self):
        self.comp("JOHN SMITH", "PONOKA, AB")
        self.comp("", "")  # blank rows are ignored
        p = library.pending_updates(self.rodeo, self.lib)
        self.assertEqual([n["name"] for n in p["new"]], ["JOHN SMITH"])
        self.assertEqual(library.people(self.lib), [])  # nothing written by looking
        library.add_person(self.lib, "john  smith", "PONOKA, AB")
        self.assertEqual(library.pending_updates(self.rodeo, self.lib), {"new": [], "changes": []})

    def test_likely_typo_is_flagged(self):
        library.add_person(self.lib, "JOHN SMITH", "PONOKA, AB")
        self.comp("JHON SMITH")
        self.comp("CASEY BROWN")
        new = {n["name"]: n for n in library.pending_updates(self.rodeo, self.lib)["new"]}
        self.assertEqual(new["JHON SMITH"]["close"]["name"], "JOHN SMITH")
        self.assertIsNone(new["CASEY BROWN"]["close"])

    def test_near_duplicates_in_one_rodeo_are_flagged(self):
        self.comp("JOHN SMITH")
        self.comp("JHON SMITH")
        self.comp("CASEY BROWN")
        new = {n["name"]: n["close_new"] for n in library.pending_updates(self.rodeo, self.lib)["new"]}
        self.assertEqual(new, {"CASEY BROWN": None, "JHON SMITH": "JOHN SMITH", "JOHN SMITH": "JHON SMITH"})

    def test_differences_are_listed_not_applied(self):
        library.add_person(self.lib, "JOHN SMITH", "PONOKA, AB", "")
        self.comp("JOHN SMITH", "PONOKA, AB")              # same: nothing to do
        p = library.pending_updates(self.rodeo, self.lib)
        self.assertEqual(p["changes"], [])
        self.rodeo.execute("UPDATE competitors SET hometown = 'PONKA, AB', sponsor = 'ACME' WHERE name = 'JOHN SMITH'")
        ch = {c["field"]: c for c in library.pending_updates(self.rodeo, self.lib)["changes"]}
        self.assertEqual((ch["hometown"]["rodeo_value"], ch["hometown"]["library_value"]), ("PONKA, AB", "PONOKA, AB"))
        self.assertEqual(ch["sponsor"]["library_value"], "")
        self.assertEqual(library.person_by_name(self.lib, "JOHN SMITH")["hometown"], "PONOKA, AB")
        # A blank in the rodeo never proposes blanking the library.
        self.rodeo.execute("UPDATE competitors SET hometown = '', sponsor = '' WHERE name = 'JOHN SMITH'")
        self.assertEqual(library.pending_updates(self.rodeo, self.lib)["changes"], [])

    def test_skip_is_remembered(self):
        self.comp("JOHN SMITH")
        key = library.pending_updates(self.rodeo, self.lib)["new"][0]["key"]
        library.dismiss(self.rodeo, key)
        self.assertEqual(library.pending_updates(self.rodeo, self.lib)["new"], [])

    def test_edit_refuses_duplicates_and_blanks(self):
        a = library.add_person(self.lib, "JOHN SMITH")
        library.add_person(self.lib, "JANE DOE")
        self.assertIsNone(library.add_person(self.lib, "John Smith"))
        self.assertIn("already", library.update_person(self.lib, a, name="jane doe"))
        self.assertIn("blank", library.update_person(self.lib, a, name="  "))
        self.assertIsNone(library.update_person(self.lib, a, name="JOHNNY SMITH", hometown="RED DEER, AB"))
        self.assertEqual(library.person_by_name(self.lib, "johnny smith")["hometown"], "RED DEER, AB")



class StockTest(LibraryTest):
    def ride(self, rider, animal, status, score=None, marks=(), event_id=None, rerode=0):
        if event_id is None:
            event_id = self.bronc
        rid = self.rodeo.execute("SELECT id FROM rounds WHERE event_id = ?", (event_id,)).fetchone()[0]
        cid = self.comp(rider)
        eid = self.rodeo.execute(
            "INSERT INTO entries (round_id, competitor_id, draw_order, draw_animal, score_value, status, re_ride_taken, "
            "updated_at) VALUES (?, ?, 1, ?, ?, ?, ?, '2026-12-01 20:00:00')",
            (rid, cid, animal, score, status, rerode)).lastrowid
        for seat, m in enumerate(marks, 1):
            self.rodeo.execute("INSERT INTO judge_scores (entry_id, judge_seat, rider_score, stock_score) "
                               "VALUES (?, ?, 20, ?)", (eid, seat, m))
        return eid

    def setUp(self):
        super().setUp()
        self.bronc = self.rodeo.execute(
            "INSERT INTO events (name, scoring_type, is_team) VALUES ('Saddle Bronc', 'judged', 0)").lastrowid
        self.rodeo.execute("INSERT INTO rounds (event_id, name, round_number) VALUES (?, 'R1', 1)", (self.bronc,))
        self.tdr = self.rodeo.execute(
            "INSERT INTO events (name, scoring_type, is_team) VALUES ('Tie-Down Roping', 'timed', 0)").lastrowid
        self.rodeo.execute("INSERT INTO rounds (event_id, name, round_number) VALUES (?, 'R1', 1)", (self.tdr,))

    def test_parse(self):
        self.assertEqual(library.parse_stock("c5s 840 wild moon"), ("C5S", "840", "WILD MOON"))
        self.assertEqual(library.parse_stock("840 WILD MOON"), ("", "840", "WILD MOON"))
        self.assertEqual(library.parse_stock("WILD MOON"), ("", "", "WILD MOON"))
        self.assertEqual(library.parse_stock("C5S WILD MOON", ["C5S"]), ("C5S", "", "WILD MOON"))

    def test_pending_and_record(self):
        self.ride("A", "C5S 840 WILD MOON", "scored", 86.5, marks=(21.5, 22))
        self.ride("B", "C5S 840 WILD MOON", "buck_off", marks=(22, 22.5))
        self.ride("C", "C5S 840 WILD MOON", "missed_out", marks=(21, 21))
        self.ride("D", "C5S 840 WILD MOON", "no_score", marks=(20, 20))   # too vague: not an out
        self.ride("E", "C5S 840 WILD MOON", "re_ride")                    # not an out
        self.ride("F", "C5S 840 WILD MOON", "scored", 70, rerode=1)        # re-ride taken: not an out
        self.ride("G", "C5S 77 SLIP UP", "slapped", marks=(23, 23))
        self.ride("H", "SMITH 1", "scored", 9.5, event_id=self.tdr)       # timed stock isn't tracked
        p = library.pending_stock(self.rodeo, self.lib)
        self.assertEqual(p["contractors"], ["C5S"])
        self.assertEqual(sorted(n["text"] for n in p["new"]), ["C5S 77 SLIP UP", "C5S 840 WILD MOON"])
        self.assertEqual(p["outs"], [])                 # nothing recorded until the animal is approved
        self.assertEqual(library.stock_list(self.lib), [])
        for n in p["new"]:
            library.add_stock(self.lib, n["contractor"], n["brand"], n["name"])
        p = library.pending_stock(self.rodeo, self.lib)
        self.assertEqual(len(p["outs"]), 4)
        self.assertEqual(library.record_outs(self.rodeo, self.lib, p["outs"], p["changed_outs"]), 4)
        self.assertEqual(library.pending_stock(self.rodeo, self.lib)["outs"], [])   # never twice
        moon = library.find_stock(self.lib, "C5S", "840", "")
        st = library.stock_stats(self.lib, moon["id"], season="")
        self.assertEqual((st["career"]["outs"], st["career"]["buckoffs"], st["career"]["buckoff_pct"]), (3, 1, 33))
        self.assertEqual(st["career"]["avg_mark"], round((43.5 + 44.5 + 42) / 3, 2))
        self.assertIsNone(st["season"])
        slip = library.find_stock(self.lib, "C5S", "77", "")
        self.assertEqual(library.stock_stats(self.lib, slip["id"], "")["career"]["buckoff_pct"], 100)   # SLAP

    def test_corrections_and_renames(self):
        e = self.ride("A", "C5S 840 WILD MOON", "scored", 86.5, marks=(21.5, 22))
        library.add_stock(self.lib, "C5S", "840", "WILD MOON")
        p = library.pending_stock(self.rodeo, self.lib)
        library.record_outs(self.rodeo, self.lib, p["outs"], [])
        self.rodeo.execute("UPDATE entries SET status = 'buck_off', score_value = NULL WHERE id = ?", (e,))
        p = library.pending_stock(self.rodeo, self.lib)
        self.assertEqual(len(p["changed_outs"]), 1)
        library.record_outs(self.rodeo, self.lib, [], p["changed_outs"])
        self.assertEqual(library.outs_for(self.lib, library.find_stock(self.lib, "C5S", "840", "")["id"])[0]["outcome"], "bo")
        # Same brand, new name: offered as a rename, the record (and outs) stay.
        self.rodeo.execute("UPDATE entries SET draw_animal = 'C5S 840 MOON SHOT' WHERE id = ?", (e,))
        p = library.pending_stock(self.rodeo, self.lib)
        self.assertEqual([r["name"] for r in p["renamed"]], ["MOON SHOT"])
        self.assertEqual(p["outs"] + p["changed_outs"], [])

    def test_season_merge_and_contractor_rename(self):
        a = library.add_stock(self.lib, "C5S", "840", "WILD MOON")
        b = library.add_stock(self.lib, "C5S", "", "WILD MOON")
        library.add_out(self.lib, a, "bo", "2025-12-01", "X", stock_mark=44)
        library.add_out(self.lib, b, "scored", "2026-12-01", "Y", stock_mark=42)
        library.merge_stock(self.lib, a, b)
        st = library.stock_stats(self.lib, a, season="2026-10-15")
        self.assertEqual((st["career"]["outs"], st["season"]["outs"], st["season"]["buckoff_pct"]), (2, 1, 0))
        self.assertEqual(st["career"]["rodeos"], 2)
        cid = library.add_contractor(self.lib, "C5S", "C5 Rodeo Company")
        self.assertIsNone(library.update_contractor(self.lib, cid, "C5", "C5 Rodeo Company"))
        self.assertEqual(library.stock_list(self.lib)[0]["contractor"], "C5")

    def test_whos_up_tags(self):
        import xml_export
        sid = library.add_stock(self.lib, "C5S", "840", "WILD MOON")
        library.add_contractor(self.lib, "C5S", "C5 Rodeo Company")
        library.add_out(self.lib, sid, "bo", "2026-12-01", "X", stock_mark=44)
        library.add_out(self.lib, sid, "scored", "2026-12-02", "X", stock_mark=43)
        self.lib.commit()
        v = xml_export._stock_values("C5S 840 WILD MOON", True)
        self.assertEqual((v["stock_contractor"], v["stock_brand"], v["stock_name"]), ("C5 Rodeo Company", "840", "WILD MOON"))
        self.assertEqual((v["stock_outs"], v["stock_buckoff_pct"], v["stock_avg_score"], v["stock_rodeos"]), ("2", "50%", "43.50", "1"))
        self.assertEqual(v["stock_season_outs"], "")
        self.assertEqual(set(xml_export._stock_values("C5S 840 WILD MOON", False).values()), {""})



class ContestantResultsTest(StockTest):
    def test_rides_runs_and_stats(self):
        library.add_person(self.lib, "A")
        library.add_stock(self.lib, "C5S", "840", "WILD MOON")
        self.ride("A", "C5S 840 WILD MOON", "scored", 86.5)
        self.rodeo.execute("UPDATE entries SET competitor_id = (SELECT id FROM competitors WHERE name = 'A' LIMIT 1)")
        a = self.rodeo.execute("SELECT id FROM competitors WHERE name = 'A' LIMIT 1").fetchone()[0]
        rid = self.rodeo.execute("SELECT id FROM rounds WHERE event_id = ?", (self.bronc,)).fetchone()[0]
        for status, score, animal in (("buck_off", None, "C5S 840 WILD MOON"), ("scored", 80.0, "X"),
                                      ("missed_out", None, "Y"), ("no_score", None, "Z")):
            self.rodeo.execute("INSERT INTO entries (round_id, competitor_id, draw_order, draw_animal, score_value, status, "
                               "updated_at) VALUES (?, ?, 2, ?, ?, ?, '2026-12-01')", (rid, a, animal, score, status))
        trid = self.rodeo.execute("SELECT id FROM rounds WHERE event_id = ?", (self.tdr,)).fetchone()[0]
        for status, score in (("scored", 9.1), ("scored", 8.5), ("no_time", None)):
            self.rodeo.execute("INSERT INTO entries (round_id, competitor_id, draw_order, score_value, status, updated_at) "
                               "VALUES (?, ?, 1, ?, ?, '2026-12-01')", (trid, a, score, status))
        self.ride("NOBODY", "C5S 840 WILD MOON", "scored", 70)   # not in the library: not recorded
        p = library.pending_results(self.rodeo, self.lib)
        self.assertEqual(len(p["runs"]), 7)
        library.record_results(self.rodeo, self.lib, p)
        self.assertEqual(library.pending_results(self.rodeo, self.lib)["runs"], [])
        pid = library.person_by_name(self.lib, "A")["id"]
        st = {e["event"]: e["career"] for e in library.person_stats(self.lib, pid, season="")["events"]}
        sb = st["Saddle Bronc"]
        self.assertEqual((sb["outs"], sb["rides"], sb["ride_pct"], sb["buckoffs"], sb["high_score"], sb["avg_score"]),
                         (4, 2, 50, 1, 86.5, 83.25))
        td = st["Tie-Down Roping"]
        self.assertEqual((td["runs"], td["times"], td["no_times"], td["fastest"], td["avg_time"]), (3, 2, 1, 8.5, 8.8))
        runs = library.runs_for(self.lib, pid)
        self.assertTrue(any(r["stock_id"] for r in runs))

    def test_team_roping_header_and_heeler(self):
        ev = self.rodeo.execute("INSERT INTO events (name, scoring_type, is_team) VALUES ('Team Roping', 'timed', 1)").lastrowid
        rid = self.rodeo.execute("INSERT INTO rounds (event_id, name, round_number) VALUES (?, 'R1', 1)", (ev,)).lastrowid
        h, k = self.comp("HEADER GUY"), self.comp("HEELER GUY")
        self.rodeo.execute("INSERT INTO entries (round_id, competitor_id, partner_id, draw_order, score_value, status) "
                           "VALUES (?, ?, ?, 1, 5.5, 'scored')", (rid, h, k))
        library.add_person(self.lib, "HEADER GUY")
        library.add_person(self.lib, "HEELER GUY")
        events = sorted(r["event"] for r in library.pending_results(self.rodeo, self.lib)["runs"])
        self.assertEqual(events, ["Team Roping (Header)", "Team Roping (Heeler)"])

    def test_merge_people(self):
        a = library.add_person(self.lib, "JOHN SMITH", "")
        b = library.add_person(self.lib, "JON SMITH", "PONOKA, AB")
        self.lib.execute("INSERT INTO earnings (person_id, event, amount, out_date) VALUES (?, 'Bareback', 500, '2026-12-01')", (b,))
        library.merge_person(self.lib, a, b)
        self.assertEqual(library.person_stats(self.lib, a, "")["earnings"]["career"], 500)
        self.assertEqual(library.person_by_name(self.lib, "JOHN SMITH")["hometown"], "PONOKA, AB")
        self.assertIsNone(library.person_by_name(self.lib, "JON SMITH"))


if __name__ == "__main__":
    unittest.main()

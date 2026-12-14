"""Tests for money.py. Run from the app folder: python -m unittest discover tests"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import database  # noqa: E402
import money  # noqa: E402


def L(cid, entry_no=1):
    """A solo entry line key (see results.line_key)."""
    return f"{cid}#{entry_no}"


class MoneyBase(unittest.TestCase):
    """Temp database and helpers shared by the money tests."""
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
    def event(self, scoring_type="judged", rounds=2, is_team=0, name="E"):
        eid = self.conn.execute(
            "INSERT INTO events (name, scoring_type, is_team) VALUES (?, ?, ?)", (name, scoring_type, is_team)
        ).lastrowid
        rids = {n: self.conn.execute(
            "INSERT INTO rounds (event_id, name, round_number) VALUES (?, ?, ?)", (eid, f"R{n}", n)
        ).lastrowid for n in range(1, rounds + 1)}
        return eid, rids

    def ev(self, eid):
        return self.conn.execute("SELECT * FROM events WHERE id = ?", (eid,)).fetchone()

    def comp(self, name, partner_id=None):
        return self.conn.execute(
            "INSERT INTO competitors (name, partner_id) VALUES (?, ?)", (name, partner_id)
        ).lastrowid

    def add_run(self, rid, cid, value, status="scored", entry_no=1, partner_id=None):
        return self.conn.execute(
            "INSERT INTO entries (round_id, competitor_id, score_value, status, entry_no, partner_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (rid, cid, value, status, entry_no, partner_id),
        ).lastrowid

    def table(self, values, kind="fixed"):
        pid = self.conn.execute("INSERT INTO paytables (name, kind) VALUES ('T', ?)", (kind,)).lastrowid
        for i, v in enumerate(values, start=1):
            self.conn.execute("INSERT INTO paytable_places VALUES (?, ?, ?)", (pid, i, v))
        return pid

    def assign(self, eid, round_number, pid, purse=None):
        self.conn.execute("INSERT OR REPLACE INTO event_payouts VALUES (?, ?, ?, ?)", (eid, round_number, pid, purse))


class MoneyTest(MoneyBase):
    def test_format_money(self):
        self.assertEqual(money.format_money(1200), "$1,200")
        self.assertEqual(money.format_money(333.333), "$333.33")
        self.assertEqual(money.format_money(None), "")

    def test_percent_paytable_uses_purse(self):
        t = money.paytable(self.conn, self.table([40, 30, 20, 10], "percent"))
        self.assertEqual(money.amounts(t, 4000), [1600.0, 1200.0, 800.0, 400.0])
        self.assertEqual(money.amounts(t, 1000.01), [400.0, 300.0, 200.0, 100.0])
        self.assertEqual(money.amounts(t, None), [0.0, 0.0, 0.0, 0.0])

    def test_tie_pools_and_splits(self):
        rows = [{"line": 1, "place": 1}, {"line": 2, "place": 2},
                {"line": 3, "place": 2}, {"line": 4, "place": 4}]
        self.assertEqual(money.split(rows, [1200, 900, 600, 300]), {1: 1200, 2: 750, 3: 750, 4: 300})

    def test_tie_past_last_paid_place_pools_only_paid(self):
        rows = [{"line": 1, "place": 1}, {"line": 2, "place": 2},
                {"line": 3, "place": 2}]
        self.assertEqual(money.split(rows, [1000, 500]), {1: 1000, 2: 250, 3: 250})

    def test_unclaimed_places_split_among_placers(self):
        rows = lambda n: [{"line": i, "place": i} for i in range(1, n + 1)]
        four = [400, 300, 200, 100]
        # Three placed: 4th money split evenly (IV.I.j).
        self.assertEqual(money.split(rows(3), four, True), {1: 433.33, 2: 333.33, 3: 233.33})
        # Two placed: 3rd + 4th go 60/40 (IV.F.1.e).
        self.assertEqual(money.split(rows(2), four, True), {1: 580, 2: 420})
        # One placed: all of it (IV.F.1.f).
        self.assertEqual(money.split(rows(1), four, True), {1: 1000})
        # Two placed and tied: they share everything evenly.
        self.assertEqual(money.split([{"line": 1, "place": 1}, {"line": 2, "place": 1}], four, True), {1: 500, 2: 500})
        # Switched off: unclaimed places stay unpaid.
        self.assertEqual(money.split(rows(2), four, False), {1: 400, 2: 300})
        # Enough placed: nothing changes.
        self.assertEqual(money.split(rows(5), four, True), {1: 400, 2: 300, 3: 200, 4: 100})

    def test_turnout_loses_average_money(self):
        eid, r = self.event(rounds=2)
        self.assign(eid, money.AVERAGE, self.table([1000, 600, 300]))
        a, b, c, d = (self.comp(n) for n in "ABCD")
        for cid, v1, v2 in ((a, 80, 80), (b, 85, None), (c, 70, 70), (d, 60, 60)):
            self.add_run(r[1], cid, v1)
            if v2 is None:
                self.add_run(r[2], cid, None, "no_show")
            else:
                self.add_run(r[2], cid, v2)
        # B (85 on 1 head, turned out of round 2) is out of the average;
        # D moves up into 3rd money.
        self.assertEqual(money.average_money(self.conn, self.ev(eid)), {L(a): 1000, L(c): 600, L(d): 300})
        # A buck-off is competing, not a turnout: still eligible.
        self.conn.execute("UPDATE entries SET status='buck_off' WHERE competitor_id=? AND status='no_show'", (b,))
        self.assertEqual(money.average_money(self.conn, self.ev(eid)), {L(a): 1000, L(c): 600, L(d): 300})
        self.assign(eid, money.AVERAGE, self.table([1000, 600, 300, 100]))
        self.assertEqual(money.average_money(self.conn, self.ev(eid))[L(b)], 100)

    def test_all_around(self):
        sb, sbr = self.event(rounds=1, name="Saddle Bronc Riding")
        sw, swr = self.event("timed", rounds=1, name="Steer Wrestling")
        lbr, lbrr = self.event("timed", rounds=1, name="Ladies Barrel Racing")
        tr, trr = self.event("timed", rounds=1, is_team=1, name="Team Roping")
        for e, r in ((sb, sbr), (sw, swr), (lbr, lbrr), (tr, trr)):
            self.assign(e, 1, self.table([1000, 500]))
        x, y, z, h, w = (self.comp(n) for n in ("X", "Y", "Z", "H", "W"))
        self.add_run(sbr[1], y, 85); self.add_run(sbr[1], x, 80)          # Y 1000, X 500
        self.add_run(swr[1], x, None, "no_time"); self.add_run(swr[1], z, 5.0)  # X competed, won 0; Z 1500 (only one placed)
        self.add_run(lbrr[1], z, 15.0)                                     # barrels don't count
        self.add_run(trr[1], h, 6.0, partner_id=w); self.add_run(trr[1], y, None, "no_show", partner_id=z)
        self.conn.execute("INSERT INTO starting_earnings VALUES (?, ?, 9999)", (sb, x))  # season money never counts
        self.assertEqual([e["name"] for e in self.conn.execute("SELECT * FROM events") if money.counts_for_all_around(e)],
                         ["Saddle Bronc Riding", "Steer Wrestling", "Team Roping"])
        aa = money.all_around(self.conn)
        # X: SB $500 + SW $0 (competed) -> eligible. Y: SB only (team roping was a No Show) -> not.
        # Z: SW + barrels -> not. H/W: team roping only -> not.
        self.assertEqual([(r["name"], r["total"], r["events_label"]) for r in aa["rows"]],
                         [("X", 500, "Saddle Bronc Riding / Steer Wrestling")])
        # A heeler who also wrestles steers counts both.
        self.add_run(swr[1], w, 4.0)
        names = {r["name"]: r["total"] for r in money.all_around(self.conn)["rows"]}
        self.assertEqual(names, {"W": 1500 + 1000, "X": 500})
        # Switching an event off on its Money page takes it out.
        self.conn.execute("UPDATE events SET all_around = 0 WHERE id = ?", (tr,))
        self.assertEqual([r["name"] for r in money.all_around(self.conn)["rows"]], ["X"])

    def test_short_go_takes_unearned_average_places(self):
        eid, r = self.event(rounds=2)
        self.assign(eid, 1, self.table([400, 300, 200, 100]))
        self.assign(eid, 2, self.table([600, 400]))          # short go pays $1,000
        self.assign(eid, money.AVERAGE, self.table([500, 400, 300, 200, 100]))
        comps = [self.comp(n) for n in "ABCDEF"]
        for i, cid in enumerate(comps):
            self.add_run(r[1], cid, 90 - i)
        for i, cid in enumerate(comps[:3]):                  # only 3 make the short go
            self.add_run(r[2], cid, 80 - i)
        a, b, c = comps[:3]
        # Rule off: the short go pays its own paytable; the average pays 5 places.
        self.assertEqual(money.round_money(self.conn, self.ev(eid), 2), {L(a): 600, L(b): 400})
        self.assertEqual(len(money.average_money(self.conn, self.ev(eid))), 5)
        # Rule on: 4th + 5th average money ($300) moves to the short go,
        # added in proportion (600:400 -> +180/+120); the average pays 3.
        self.conn.execute("UPDATE events SET short_go_round = 2 WHERE id = ?", (eid,))
        # Marking the short go alone doesn't move money; the rule has its own switch.
        self.assertIsNone(money.short_go_transfer(self.conn, self.ev(eid)))
        self.conn.execute("UPDATE events SET short_go_moves = 1 WHERE id = ?", (eid,))
        move = money.short_go_transfer(self.conn, self.ev(eid))
        self.assertEqual((move["active"], move["scheduled"], move["moved"]), (True, 3, 300))
        self.assertEqual(money.round_money(self.conn, self.ev(eid), 2), {L(a): 780, L(b): 520})
        self.assertEqual(money.average_money(self.conn, self.ev(eid)), {L(a): 500, L(b): 400, L(c): 300})
        # Enough in the short go: nothing moves.
        for cid in comps[3:]:
            self.add_run(r[2], cid, 50)
        self.assertFalse(money.short_go_transfer(self.conn, self.ev(eid))["active"])
        # An average paid before the short go isn't touched.
        self.conn.execute("DELETE FROM entries WHERE round_id = ? AND score_value = 50", (r[2],))
        self.conn.execute("UPDATE events SET average_pays_after = 1 WHERE id = ?", (eid,))
        self.assertEqual(money.short_go_transfer(self.conn, self.ev(eid))["reason"], "the average pays before the short go")

    def test_split_shares_follow_the_rulebook(self):
        self.assertEqual(money.split_shares(2, False), (2, 3, 7))   # IV.I.a
        self.assertEqual(money.split_shares(3, False), (2, 3, 9))   # IV.I.b
        self.assertEqual(money.split_shares(4, False), (1, 2, 6))   # IV.I.c
        self.assertEqual(money.split_shares(5, False), (1, 3, 8))   # IV.I.d
        self.assertEqual(money.split_shares(7, False), (1, 3, 10))  # IV.I.e
        self.assertEqual(money.split_shares(1, True), (1, 1, 2))    # IV.I.f
        self.assertEqual(money.split_shares(2, True), (2, 3, 7))    # IV.I.g
        self.assertEqual(money.split_shares(3, True), (1, 2, 5))    # IV.I.h
        self.assertEqual(money.split_shares(4, True), (1, 3, 7))    # IV.I.i
        self.assertEqual(money.split_shares(1, False), (1, 0, 1))   # no average with one go-round

    def test_purse_split(self):
        eid, r = self.event(rounds=3)
        pct = self.table([40, 30, 20, 10], kind="percent")
        for n in (1, 2, money.AVERAGE):
            self.assign(eid, n, pct)
        self.assign(eid, 3, pct, purse=4000)                         # short go money: $4,000
        self.conn.execute("UPDATE events SET purse_split = 1, winning_purse = 32000, short_go_round = 3 WHERE id = ?", (eid,))
        plan = money.purse_plan(self.conn, self.ev(eid))
        # 32,000 - 4,000 = 28,000 / 7 = 4,000: rounds 8,000 each, average 12,000.
        self.assertEqual(plan["purses"], {1: 8000, 2: 8000, money.AVERAGE: 12000})
        self.assertEqual(plan["problems"], [])
        self.assertEqual(money.payout_setting(self.conn, eid, 1)["amounts"], [3200, 2400, 1600, 800])
        self.assertEqual(money.payout_setting(self.conn, eid, money.AVERAGE)["amounts"], [4800, 3600, 2400, 1200])
        self.assertEqual(money.payout_setting(self.conn, eid, 3)["amounts"], [1600, 1200, 800, 400])  # its own purse
        # Off: the typed purses are back.
        self.conn.execute("UPDATE events SET purse_split = 0 WHERE id = ?", (eid,))
        self.assertEqual(money.payout_setting(self.conn, eid, 1)["amounts"], [0, 0, 0, 0])
        # A fixed paytable on a split round is flagged and left alone.
        self.conn.execute("UPDATE events SET purse_split = 1 WHERE id = ?", (eid,))
        self.assign(eid, 2, self.table([500, 300]))
        self.assertIn("Round 2 uses a fixed $ paytable", " ".join(money.purse_plan(self.conn, self.ev(eid))["problems"]))
        self.assertEqual(money.payout_setting(self.conn, eid, 2)["amounts"], [500, 300])

    def test_team_purse_split_is_per_man(self):
        eid, r = self.event("timed", rounds=2, is_team=1)
        pct = self.table([40, 30, 20, 10], kind="percent")
        for n in (1, 2, money.AVERAGE):
            self.assign(eid, n, pct)
        self.conn.execute("UPDATE events SET purse_split = 1, winning_purse = 14000 WHERE id = ?", (eid,))
        plan = money.purse_plan(self.conn, self.ev(eid))
        # 14,000 / 2 per man = 7,000 / 7 = 1,000: rounds 2,000, average 3,000.
        self.assertTrue(plan["per_man"])
        self.assertEqual(plan["purses"], {1: 2000, 2: 2000, money.AVERAGE: 3000})

    def test_round_money_waits_for_everyone(self):
        eid, r = self.event(rounds=1)
        self.assign(eid, 1, self.table([1000, 500]))
        a, b = self.comp("A"), self.comp("B")
        self.add_run(r[1], a, 85)
        last = self.add_run(r[1], b, None, "pending")
        self.assertEqual(money.round_money(self.conn, self.ev(eid), 1), {})
        self.conn.execute("UPDATE entries SET status='buck_off' WHERE id=?", (last,))
        # Only A placed, so A also gets the unclaimed 2nd money (IV.F.1.f).
        self.assertEqual(money.round_money(self.conn, self.ev(eid), 1), {L(a): 1500})

    def test_video_review_holds_the_round(self):
        eid, r = self.event(rounds=1)
        self.assign(eid, 1, self.table([1000]))
        a, b = self.comp("A"), self.comp("B")
        self.add_run(r[1], a, 85)
        self.add_run(r[1], b, None, "video_review")
        self.assertFalse(money.round_status(self.conn, eid, 1)["complete"])

    def test_re_ride_holds_the_round_until_ridden(self):
        eid, r = self.event(rounds=1)
        slack = self.conn.execute(
            "INSERT INTO rounds (event_id, name, round_number) VALUES (?, 'Slack', 1)", (eid,)).lastrowid
        self.assign(eid, 1, self.table([1000]))
        a, b = self.comp("A"), self.comp("B")
        self.add_run(r[1], a, 85)
        self.add_run(r[1], b, None, "re_ride")
        st = money.round_status(self.conn, eid, 1)
        self.assertFalse(st["complete"])
        self.assertEqual(st["waiting"], 1)
        self.add_run(slack, b, 88)  # the re-ride, later performance, same round number
        self.assertTrue(money.round_status(self.conn, eid, 1)["complete"])
        self.assertEqual(money.round_money(self.conn, self.ev(eid), 1), {L(b): 1000})

    def test_unused_re_ride_stock_does_not_hold_the_round(self):
        eid, r = self.event(rounds=1)
        self.assign(eid, 1, self.table([1000]))
        a, b = self.comp("A"), self.comp("B")
        blank1, blank2 = self.comp(""), self.comp("")
        self.add_run(r[1], a, 85)
        self.add_run(r[1], b, 80)
        rr1 = self.add_run(r[1], blank1, None, "pending")
        rr2 = self.add_run(r[1], blank2, None, "pending")
        # Not marked as re-ride stock: two blank rows still hold it up.
        self.assertFalse(money.round_status(self.conn, eid, 1)["complete"])
        self.conn.execute("UPDATE entries SET is_reserve = 1 WHERE id IN (?, ?)", (rr1, rr2))
        st = money.round_status(self.conn, eid, 1)
        self.assertTrue(st["complete"])
        self.assertEqual(money.round_money(self.conn, self.ev(eid), 1), {L(a): 1000})
        # A rider put on the re-ride stock: that row counts again until ridden.
        c = self.comp("C")
        self.conn.execute("UPDATE entries SET competitor_id = ? WHERE id = ?", (c, rr1))
        self.assertFalse(money.round_status(self.conn, eid, 1)["complete"])
        self.conn.execute("UPDATE entries SET score_value = 86, status = 'scored' WHERE id = ?", (rr1,))
        self.assertTrue(money.round_status(self.conn, eid, 1)["complete"])

    def test_old_rodeos_mark_imported_rr_rows(self):
        # A database from before is_reserve existed: blank-name, un-numbered
        # rows (how RR rows were imported) get marked by the migration.
        eid, r = self.event(rounds=1)
        a, blank = self.comp("A"), self.comp("")
        named = self.add_run(r[1], a, None, "pending")
        rr = self.add_run(r[1], blank, None, "pending")
        self.conn.commit()
        self.conn.execute("ALTER TABLE entries DROP COLUMN is_reserve")
        self.conn.commit()
        database.init_db()
        flags = dict(self.conn.execute("SELECT id, is_reserve FROM entries").fetchall())
        self.assertEqual(flags[rr], 1)
        self.assertEqual(flags[named], 0)

    def test_short_go_pays_its_own_table(self):
        eid, r = self.event(rounds=2)
        self.assign(eid, 1, self.table([1000]))
        self.assign(eid, 2, self.table([5000]))
        a = self.comp("A")
        self.add_run(r[1], a, 80)
        self.add_run(r[2], a, 82)
        m = money.event_money(self.conn, self.ev(eid))
        self.assertEqual(m["rounds"], {1: {L(a): 1000}, 2: {L(a): 5000}})

    def test_average_after_last_round_by_default(self):
        eid, r = self.event(rounds=2)
        self.assign(eid, money.AVERAGE, self.table([2000, 1000]))
        a, b = self.comp("A"), self.comp("B")
        self.add_run(r[1], a, 80); self.add_run(r[1], b, 85)
        self.assertEqual(money.average_money(self.conn, self.ev(eid)), {})  # round 2 not run
        self.add_run(r[2], a, 80); self.add_run(r[2], b, None, "buck_off")
        # A has 2 head, B has 1: more head ranks first whatever the totals.
        self.assertEqual(money.average_money(self.conn, self.ev(eid)), {L(a): 2000, L(b): 1000})

    def test_average_after_chosen_round_covers_only_those_rounds(self):
        eid, r = self.event(rounds=3)
        self.conn.execute("UPDATE events SET average_pays_after = 2 WHERE id = ?", (eid,))
        self.assign(eid, money.AVERAGE, self.table([2000]))
        a, b = self.comp("A"), self.comp("B")
        for n, (sa, sb) in {1: (80, 79), 2: (80, 79)}.items():
            self.add_run(r[n], a, sa); self.add_run(r[n], b, sb)
        self.add_run(r[3], b, 95)  # short go: not part of this average
        self.add_run(r[3], a, None, "pending")
        self.assertEqual(money.average_money(self.conn, self.ev(eid)), {L(a): 2000})

    def test_live_average_pays_as_it_stands(self):
        eid, r = self.event(rounds=2)
        self.conn.execute("UPDATE events SET average_pays_live = 1 WHERE id = ?", (eid,))
        self.assign(eid, money.AVERAGE, self.table([2000]))
        a = self.comp("A")
        self.add_run(r[1], a, 80)
        self.add_run(r[2], a, None, "pending")
        self.assertEqual(money.average_money(self.conn, self.ev(eid)), {L(a): 2000})

    def test_team_roping_pays_per_man(self):
        eid, r = self.event("timed", rounds=1, is_team=1)
        self.assign(eid, 1, self.table([1000]))
        heeler = self.comp("HEELER")
        header = self.comp("HEADER", partner_id=heeler)
        self.add_run(r[1], header, 5.2)
        m = money.event_money(self.conn, self.ev(eid))
        won = {p["name"]: p["total"] for p in m["people"]}
        self.assertEqual(won, {"HEADER": 1000, "HEELER": 1000})

    def test_total_includes_starting_earnings(self):
        eid, r = self.event(rounds=1)
        self.assign(eid, 1, self.table([1000]))
        a, b = self.comp("A"), self.comp("B")
        self.add_run(r[1], a, 85); self.add_run(r[1], b, 80)
        self.conn.execute("INSERT INTO starting_earnings VALUES (?, ?, ?)", (eid, b, 2500))
        m = money.event_money(self.conn, self.ev(eid))
        self.assertEqual([(p["name"], p["total"]) for p in m["people"]], [("B", 2500), ("A", 1000)])

    def test_double_entry_places_and_pays_each_entry(self):
        eid, r = self.event(rounds=2)
        self.assign(eid, 1, self.table([1000, 500]))
        self.assign(eid, money.AVERAGE, self.table([2000, 1000]))
        a, b = self.comp("A"), self.comp("B")
        self.add_run(r[1], a, 85, entry_no=1); self.add_run(r[1], a, 80, entry_no=2); self.add_run(r[1], b, 75)
        self.add_run(r[2], a, 70, entry_no=1); self.add_run(r[2], a, 86, entry_no=2); self.add_run(r[2], b, 90)
        m = money.event_money(self.conn, self.ev(eid))
        self.assertEqual(m["rounds"][1], {L(a, 1): 1000, L(a, 2): 500})
        # Average per entry: A(2) 166, B 165, A(1) 155 -- each on 2 head.
        self.assertEqual(m["average"], {L(a, 2): 2000, L(b): 1000})
        # Total money won adds both of A's entries together.
        won = {p["name"]: p["total"] for p in m["people"]}
        self.assertEqual(won["A"], 1000 + 500 + 2000)  # both R1 entries + A(2)'s average
        agg = __import__("results").aggregate_results(self.conn, eid, "judged")
        self.assertEqual([(x["name"], x["entry_label"], x["total"]) for x in agg],
                         [("A", "(2)", 166), ("B", "", 165), ("A", "(1)", 155)])

    def test_re_ride_matches_the_same_entry(self):
        eid, r = self.event(rounds=1)
        self.assign(eid, 1, self.table([1000]))
        a = self.comp("A")
        self.add_run(r[1], a, 85, entry_no=1)
        self.add_run(r[1], a, None, "re_ride", entry_no=2)
        # Entry 1 being finished doesn't answer entry 2's re-ride.
        self.assertFalse(money.round_status(self.conn, eid, 1)["complete"])
        self.add_run(r[1], a, 88, entry_no=2)
        self.assertTrue(money.round_status(self.conn, eid, 1)["complete"])
        self.assertEqual(money.round_money(self.conn, self.ev(eid), 1), {L(a, 2): 1000})

    def test_header_with_two_heelers(self):
        eid, r = self.event("timed", rounds=1, is_team=1)
        self.assign(eid, 1, self.table([1000, 600]))
        h1, h2 = self.comp("HEELER ONE"), self.comp("HEELER TWO")
        header = self.comp("HEADER", partner_id=h1)
        self.add_run(r[1], header, 5.2, partner_id=h1)
        self.add_run(r[1], header, 6.0, entry_no=2, partner_id=h2)
        m = money.event_money(self.conn, self.ev(eid))
        self.assertEqual(m["rounds"][1], {f"{header}/{h1}": 1000, f"{header}/{h2}": 600})
        won = {p["name"]: p["total"] for p in m["people"]}
        self.assertEqual(won, {"HEADER": 1600, "HEELER ONE": 1000, "HEELER TWO": 600})

    def test_no_paytable_no_money(self):
        eid, r = self.event(rounds=1)
        a = self.comp("A")
        self.add_run(r[1], a, 85)
        m = money.event_money(self.conn, self.ev(eid))
        self.assertEqual(m["rounds"], {1: {}})
        self.assertEqual(m["people"][0]["total"], 0)


if __name__ == "__main__":
    unittest.main()


class LeaderboardXmlMoneyTest(MoneyBase):
    """round_leaderboard.xml / aggregate_leaderboard.xml carry money from the
    same pass as the placings, so a graphic needs only one file."""

    def export(self, eid, round_number):
        import xml.etree.ElementTree as ET
        import xml_export
        out = os.path.join(self.tmp.name, "exports")
        for k, v in (("export_folder", out), ("live_event_id", str(eid)),
                     ("active_round_number", str(round_number))):
            database.set_setting(k, v)
        xml_export.export_round_leaderboard()
        xml_export.export_aggregate_leaderboard()
        return (ET.parse(os.path.join(out, "round_leaderboard.xml")).getroot(),
                ET.parse(os.path.join(out, "aggregate_leaderboard.xml")).getroot())

    def setup_event(self):
        eid, rids = self.event(rounds=1)
        a, b, c = self.comp("A"), self.comp("B"), self.comp("C")
        for cid, v in ((a, 80), (b, 75), (c, 75)):
            self.add_run(rids[1], cid, v)
        self.assign(eid, 1, self.table([1000, 600]))
        self.assign(eid, 0, self.table([500]))
        self.conn.execute("INSERT INTO starting_earnings VALUES (?, ?, 100)", (eid, b))
        self.conn.commit()
        return eid

    def test_money_in_regular_leaderboards(self):
        eid = self.setup_event()
        database.set_setting("money_enabled", "1")
        rnd, agg = self.export(eid, 1)
        self.assertEqual([e.findtext("money") for e in rnd.findall("entry")], ["$1,000", "$300", "$300"])
        self.assertEqual([e.findtext("total_money") for e in rnd.findall("entry")], ["$1,500", "$400", "$300"])
        self.assertEqual(rnd.findtext("all_money"), "$1,000\r$300\r$300")
        self.assertEqual(rnd.findtext("money_2"), "$300")
        self.assertEqual(rnd.findtext("total_money_1"), "$1,500")
        self.assertEqual(rnd.findtext("money_9"), "")  # fixed slots, blank past the field
        self.assertEqual([e.findtext("money") for e in agg.findall("entry")], ["$500", "", ""])
        self.assertEqual(agg.findtext("all_total_money"), "$1,500\r$400\r$300")

    def test_money_off_leaves_tags_blank(self):
        eid = self.setup_event()
        rnd, agg = self.export(eid, 1)
        for root in (rnd, agg):
            self.assertEqual(root.findtext("all_money"), "")
            self.assertEqual(root.findtext("all_total_money"), "")
            self.assertIsNotNone(root.find("money_1"))
            self.assertEqual({e.findtext("money") for e in root.findall("entry")}, {""})
            self.assertEqual({e.findtext("total_money") for e in root.findall("entry")}, {""})


class PrcaRulesTest(MoneyBase):
    """Settings > Money > Payout rules: PRCA."""
    def setUp(self):
        super().setUp()
        self.book("prca")

    def book(self, value):
        self.conn.commit()  # set_setting writes on its own connection
        database.set_setting("money_rulebook", value)

    def test_default_is_cpra(self):
        self.book("")
        self.assertEqual(money.rulebook(), "cpra")
        self.assertEqual(money.split([{"line": 1, "place": 1}, {"line": 2, "place": 2}], [400, 300, 200, 100], True),
                         {1: 580, 2: 420})

    def test_unclaimed_split_evenly_no_60_40(self):
        rows = [{"line": 1, "place": 1}, {"line": 2, "place": 2}]
        self.assertEqual(money.split(rows, [400, 300, 200, 100], True), {1: 550, 2: 450})  # R5.5.3

    def test_split_shares(self):
        self.assertEqual(money.split_shares(2, False, prca=True), (1, 1, 3))              # R5.2.2
        self.assertEqual(money.split_shares(2, False, prca=True, roping=True), (2, 3, 7))  # R5.2.2.1
        self.assertEqual(money.split_shares(1, True, prca=True), (1, 1, 2))               # R5.3.2.1
        self.assertEqual(money.split_shares(1, True, prca=True, roping=True), (2, 3, 5))   # R5.3.2.1.1
        self.assertEqual(money.split_shares(3, False, prca=True), (2, 3, 9))              # same as CPRA
        eid, r = self.event(rounds=2, name="Saddle Bronc Riding")
        pct = self.table([40, 30, 20, 10], kind="percent")
        for n in (1, 2, money.AVERAGE):
            self.assign(eid, n, pct)
        self.conn.execute("UPDATE events SET purse_split = 1, winning_purse = 9000 WHERE id = ?", (eid,))
        self.assertEqual(money.purse_plan(self.conn, self.ev(eid))["purses"], {1: 3000, 2: 3000, money.AVERAGE: 3000})

    def test_fewer_than_four_entered(self):
        eid, r = self.event(rounds=1)
        self.assign(eid, 1, self.table([400, 300, 200, 100]))
        a, b, c = (self.comp(n) for n in "ABC")
        for cid, v in ((a, 80), (b, 75), (c, 70)):
            self.add_run(r[1], cid, v)
        self.assertEqual(money.small_field(self.conn, self.ev(eid)), [50, 30, 20])   # R5.4.3.1
        self.assertEqual(money.round_money(self.conn, self.ev(eid), 1), {L(a): 500, L(b): 300, L(c): 200})
        self.conn.execute("DELETE FROM entries WHERE competitor_id = ?", (c,))
        self.assertEqual(money.round_money(self.conn, self.ev(eid), 1), {L(a): 600, L(b): 400})
        d, e = self.comp("D"), self.comp("E")
        self.add_run(r[1], d, None, "buck_off")
        self.add_run(r[1], e, None, "buck_off")
        self.assertIsNone(money.small_field(self.conn, self.ev(eid)))
        self.book("cpra")
        self.assertIsNone(money.small_field(self.conn, self.ev(eid)))

    def test_ground_money_when_nobody_qualifies(self):
        eid, r = self.event("timed", rounds=1, name="Tie-Down Roping")
        self.assign(eid, 1, self.table([400, 300, 200, 100]))
        cs = [self.comp(n) for n in "ABCDE"]
        for cid in cs[:4]:
            self.add_run(r[1], cid, None, "no_time")
        self.add_run(r[1], cs[4], None, "no_show")   # turned out: didn't compete
        self.assertEqual(money.round_money(self.conn, self.ev(eid), 1), {L(c): 250 for c in cs[:4]})  # R5.5.3
        # Bull riding holds it (R5.5.3.1); CPRA holds it too.
        self.conn.execute("UPDATE events SET name = 'Bull Riding' WHERE id = ?", (eid,))
        self.assertEqual(money.round_money(self.conn, self.ev(eid), 1), {})
        self.conn.execute("UPDATE events SET name = 'Tie-Down Roping' WHERE id = ?", (eid,))
        self.book("cpra")
        self.assertEqual(money.round_money(self.conn, self.ev(eid), 1), {})

    def test_all_around_needs_every_head(self):
        sb, rs = self.event(rounds=2, name="Saddle Bronc Riding")
        sw, rw = self.event("timed", rounds=2, name="Steer Wrestling")
        self.assign(sb, 1, self.table([1000]))
        self.assign(sw, 1, self.table([1000]))
        x, y = self.comp("X"), self.comp("Y")
        for cid in (x, y):
            self.add_run(rs[1], cid, 80 if cid == x else 70)
            self.add_run(rw[1], cid, 4.0 if cid == y else 5.0)
            self.add_run(rs[2], cid, 75)
            self.add_run(rw[2], cid, 5.0)
        self.assertEqual({r["name"] for r in money.all_around(self.conn)["rows"]}, {"X", "Y"})
        self.conn.execute("UPDATE entries SET status = 'no_show', score_value = NULL WHERE competitor_id = ? AND round_id = ?",
                          (x, rw[2]))
        self.assertEqual([r["name"] for r in money.all_around(self.conn)["rows"]], ["Y"])
        self.book("cpra")
        self.assertEqual({r["name"] for r in money.all_around(self.conn)["rows"]}, {"X", "Y"})

    def test_standard_paytables(self):
        self.assertEqual(money.add_standard_paytables(self.conn), len(money.STANDARD_PAYTABLES_PRCA))
        names = {r[0] for r in self.conn.execute("SELECT name FROM paytables")}
        self.assertIn("PRCA Riding 8 places", names)
        for _, splits in money.STANDARD_PAYTABLES_PRCA:
            self.assertAlmostEqual(sum(splits), 100)

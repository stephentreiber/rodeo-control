"""JudgeDesk server (judgedesk_server.py): the message protocol, tested
with stand-in connections. Run from the app folder: python -m unittest discover tests"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import judgedesk_server as jd  # noqa: E402


class FakeWS:
    def __init__(self):
        self.sent = []
        self.closed = False

    def send(self, text):
        self.sent.append(json.loads(text))

    def close(self):
        self.closed = True


class JudgeDeskTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old = (jd.DATA_DIR, jd.HISTORY_FILE)
        jd.DATA_DIR = self.tmp.name
        jd.HISTORY_FILE = os.path.join(self.tmp.name, "event-history.json")
        self.desk = jd.JudgeDesk(lambda: "4321")

    def tearDown(self):
        jd.DATA_DIR, jd.HISTORY_FILE = self._old
        self.tmp.cleanup()

    def dev(self, role=None):
        c = jd.Conn(FakeWS())
        self.desk.clients.add(c)
        if role:
            self.desk.handle_message(c, {"type": "hello", "role": role})
        return c

    @staticmethod
    def got(c, kind):
        return [m for m in c.ws.sent if m["type"] == kind]

    def start_ride(self, admin, event="saddle-bronc"):
        self.desk.handle_message(admin, {"type": "admin:setEvent", "eventId": event})
        self.desk.handle_message(admin, {"type": "run:set"})
        return self.desk.state["currentRun"]

    def submit(self, c, run, role, sid, payload, ts=1):
        self.desk.handle_message(c, {"type": "submit", "runId": run["runId"], "role": role, "submissionId": sid,
                                     "timestamp": ts, "payload": payload})

    def test_configs_and_pin(self):
        self.assertEqual(len(self.desk.configs), 11)
        a = self.dev("admin")
        self.desk.handle_message(a, {"type": "admin:auth", "pin": "1234"})
        self.desk.handle_message(a, {"type": "admin:auth", "pin": "4321"})
        self.assertEqual([m["ok"] for m in self.got(a, "admin:auth:result")], [False, True])

    def test_blind_judging_and_viewers(self):
        a, j1, j2, sec = self.dev("admin"), self.dev("judge1"), self.dev("judge2"), self.dev("secretary")
        run = self.start_ride(a)
        self.submit(j1, run, "judge1", "s1", {"riderScore": 21, "stockScore": 22, "total": 43, "flags": []})
        self.submit(j1, run, "judge1", "s1", {"riderScore": 21, "stockScore": 22, "total": 43, "flags": []})
        self.assertEqual(len(self.got(j1, "submission:ack")), 2)                 # duplicate still acked
        self.assertEqual(len(self.got(sec, "submission:update")), 1)             # ...but sent on once
        self.assertEqual(self.got(j2, "submission:update"), [])                  # judges never see scores
        self.assertEqual([m["role"] for m in self.got(j2, "submission:status")], ["judge1"])
        self.submit(j2, run, "judge2", "s2", {"riderScore": 20, "stockScore": 21.5, "total": 41.5, "flags": []})
        self.desk.handle_message(a, {"type": "run:set"})
        hist = self.got(sec, "ride:history")[-1]["history"]
        self.assertEqual((hist[0]["runNumber"], hist[0]["official"]), (1, 84.5))
        self.assertEqual(self.got(j1, "ride:history"), [])

    def test_older_retry_never_overwrites_newer(self):
        a, j1 = self.dev("admin"), self.dev("judge1")
        run = self.start_ride(a)
        self.submit(j1, run, "judge1", "new", {"total": 40, "flags": []}, ts=20)
        self.submit(j1, run, "judge1", "old", {"total": 30, "flags": []}, ts=10)
        self.assertEqual(self.desk.state["submissions"][run["runId"]]["judge1"]["payload"]["total"], 40)

    def test_no_score_keeps_stock_and_reride_keeps_score(self):
        a, j1, j2 = self.dev("admin"), self.dev("judge1"), self.dev("judge2")
        run = self.start_ride(a)
        for c, role, st in ((j1, "judge1", 22), (j2, "judge2", 23)):
            self.submit(c, run, role, role, {"riderScore": 0, "stockScore": st, "total": st, "flags": ["noscore"],
                                             "officialResult": "NO SCORE"})
        entry = self.desk.build_history_entry(run)
        self.assertEqual((entry["officialResult"], entry["stockOfficial"], entry["official"]), ("NO SCORE", 45, None))
        self.desk.handle_message(a, {"type": "run:set"})
        run = self.desk.state["currentRun"]
        for c, role in ((j1, "judge1"), (j2, "judge2")):
            self.submit(c, run, role, role + "r", {"riderScore": 20, "stockScore": 20, "total": 40, "flags": ["reride"],
                                                   "officialResult": "RE-RIDE"})
        entry = self.desk.build_history_entry(run)
        self.assertEqual((entry["official"], entry["rerideBy"]), (80, ["judge1", "judge2"]))

    def test_one_device_per_seat(self):
        old = self.dev("judge1")
        new = self.dev("judge1")
        self.assertEqual([m["type"] for m in old.ws.sent if m["type"] == "role:taken"], ["role:taken"])
        self.assertTrue(old.ws.closed)
        self.assertIs(self.desk.connections["judge1"], new)

    def test_late_viewer_gets_replay_and_archive_survives_restart(self):
        a, j1 = self.dev("admin"), self.dev("judge1")
        run = self.start_ride(a)
        self.submit(j1, run, "judge1", "s1", {"total": 40, "flags": []})
        late = self.dev("announcer1")
        self.assertEqual([m["role"] for m in self.got(late, "submission:update")], ["judge1"])
        self.desk.handle_message(a, {"type": "admin:endEvent"})
        self.assertEqual(len(jd.JudgeDesk().state["pastEvents"]), 1)


    def test_network_test(self):
        self.desk.NETWORK_TEST_SECONDS = 0.05
        a, j1, j2 = self.dev("admin"), self.dev("judge1"), self.dev("judge2")
        self.desk.handle_message(a, {"type": "admin:networkTest"})
        test_id = self.got(j1, "net:test")[0]["testId"]
        self.desk.handle_message(j1, {"type": "net:test:reply", "testId": test_id})   # judge 2 never answers
        self.assertEqual(list(self.got(a, "net:test:update")[0]["results"]), ["judge1"])
        import time
        time.sleep(0.2)
        self.assertEqual(list(self.got(a, "net:test:result")[0]["results"]), ["judge1"])

    def test_seat_screen_gets_judge_mode(self):
        seat = jd.Conn(FakeWS())
        self.desk.clients.add(seat)
        a = self.dev("admin")
        self.desk.handle_message(a, {"type": "admin:setMode", "mode": "4-judge"})
        self.assertEqual(self.got(seat, "roster")[-1]["mode"], "4-judge")


if __name__ == "__main__":
    unittest.main()

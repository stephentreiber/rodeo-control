"""Deleting rounds, events, competitors and entries that Who's Up or judge
scores point at (used to fail the database's foreign-key check)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import database  # noqa: E402


class DeleteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old = database.DB_PATH
        database.DB_PATH = os.path.join(self.tmp.name, "rodeo.db")
        database.init_db()
        database.set_setting("export_folder", os.path.join(self.tmp.name, "exp"))
        import app as app_module
        app_module._startup_choice_made = True
        self.client = app_module.app.test_client()
        c = database.get_conn()
        self.event = c.execute("INSERT INTO events (name, scoring_type, is_team) VALUES ('Bareback', 'judged', 0)").lastrowid
        self.round = c.execute("INSERT INTO rounds (event_id, name, round_number) VALUES (?, 'R1', 1)", (self.event,)).lastrowid
        self.comp = c.execute("INSERT INTO competitors (name) VALUES ('A')").lastrowid
        self.entry = c.execute("INSERT INTO entries (round_id, competitor_id, draw_order) VALUES (?, ?, 1)",
                               (self.round, self.comp)).lastrowid
        c.execute("INSERT OR REPLACE INTO whos_up (id, entry_id) VALUES (1, ?)", (self.entry,))
        c.execute("INSERT INTO judge_scores (entry_id, judge_seat, rider_score, stock_score) VALUES (?, 1, 20, 21)",
                  (self.entry,))
        c.commit()
        c.close()

    def tearDown(self):
        database.DB_PATH = self._old
        self.tmp.cleanup()

    def left(self):
        c = database.get_conn()
        out = (c.execute("SELECT COUNT(*) FROM entries").fetchone()[0],
               c.execute("SELECT COUNT(*) FROM judge_scores").fetchone()[0],
               c.execute("SELECT entry_id FROM whos_up WHERE id = 1").fetchone()[0])
        c.close()
        return out

    def test_delete_round(self):
        self.assertEqual(self.client.post(f"/rounds/{self.round}/delete").status_code, 302)
        self.assertEqual(self.left(), (0, 0, None))

    def test_delete_event(self):
        self.assertEqual(self.client.post(f"/events/{self.event}/delete").status_code, 302)
        self.assertEqual(self.left(), (0, 0, None))

    def test_delete_competitor(self):
        self.assertEqual(self.client.post(f"/competitors/{self.comp}/delete").status_code, 302)
        self.assertEqual(self.left(), (0, 0, None))

    def test_remove_entry(self):
        self.assertEqual(self.client.post(f"/entries/{self.entry}/remove").status_code, 302)
        self.assertEqual(self.left(), (0, 0, None))


if __name__ == "__main__":
    unittest.main()


class DeleteRodeoTest(unittest.TestCase):
    """Start screen: Delete moves a saved rodeo to saved_rodeos/deleted,
    Recover moves it back, and anything deleted 30+ days ago is removed."""
    def setUp(self):
        import app as app_module
        self.app = app_module
        self.tmp = tempfile.TemporaryDirectory()
        self._old = (app_module.SAVED_RODEOS_DIR, app_module.DELETED_RODEOS_DIR)
        app_module.SAVED_RODEOS_DIR = self.tmp.name
        app_module.DELETED_RODEOS_DIR = os.path.join(self.tmp.name, "deleted")
        open(os.path.join(self.tmp.name, "Ponoka_backup_2026-06-30_2210.db"), "wb").close()
        os.makedirs(app_module.DELETED_RODEOS_DIR)
        open(os.path.join(app_module.DELETED_RODEOS_DIR, "20200101-000000__Old_backup_2020-01-01_0000.db"), "wb").close()
        self.client = app_module.app.test_client()

    def tearDown(self):
        self.app.SAVED_RODEOS_DIR, self.app.DELETED_RODEOS_DIR = self._old
        self.tmp.cleanup()

    def test_delete_recover_purge(self):
        self.assertEqual([f["label"] for f in self.app._deleted_rodeo_files()], [])   # the 2020 one is purged
        self.client.post("/start/delete", data={"filename": "Ponoka_backup_2026-06-30_2210.db"})
        self.assertEqual([f["filename"] for f in self.app._saved_rodeo_files()], [])
        deleted = self.app._deleted_rodeo_files()
        self.assertEqual(([f["label"] for f in deleted], deleted[0]["days_left"]), (["Ponoka"], 30))
        self.client.post("/start/recover", data={"filename": deleted[0]["filename"]})
        self.assertEqual([f["filename"] for f in self.app._saved_rodeo_files()], ["Ponoka_backup_2026-06-30_2210.db"])
        self.assertEqual(self.app._deleted_rodeo_files(), [])

    def test_only_saved_rodeos_can_be_deleted(self):
        for name in ("../rodeo_data.db", "library.db", "nope.db"):
            self.client.post("/start/delete", data={"filename": name})
        self.assertEqual(len(self.app._saved_rodeo_files()), 1)

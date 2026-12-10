"""Importing a simple single-event "day sheet" workbook (see
importer.parse_day_sheet)."""
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import openpyxl  # noqa: E402

import importer  # noqa: E402


def _workbook():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Long-Go 1"
    ws["J2"] = "Day Sheet"
    ws["G5"] = "123  •  TOUR  •  Town, AB  •  Sep 6, 2026"
    ws["B8"] = "Round 1  (Long-Go)"
    for col, text in zip("BDFHIK", ["#", "Side", "Rank", "Rider Name", "Rider Hometown", "Bull Name"]):
        ws[f"{col}9"] = text
    riders = [(1, "Aaron Roy", "Yellow Grass, SK, CAN", "Lucifer"),
              (2, "Jordan Hansen", "Amisk, AB , CAN", "Slip Up"),
              (3, "Jordan Hansen", "Amisk, AB, CAN", "Free Willie")]
    for i, (n, name, home, bull) in enumerate(riders, start=10):
        ws[f"B{i}"], ws[f"H{i}"], ws[f"I{i}"], ws[f"K{i}"] = n, name, home, bull
    rr = wb.create_sheet("RR & SG")
    rr["B7"] = "Round 1  (Long-Go)  Re-Rides"
    for col, text in zip("BDFHJM", ["#", "Side", "Rank", "Rider Name", "Rider Hometown", "Bull Name"]):
        rr[f"{col}8"] = text
    rr["B9"], rr["M9"] = 1, "Ranahan"
    rr["B10"] = 2                                 # empty slot
    rr["B12"] = "Round 2  (Short-Go)"
    for col, text in zip("BDFHJM", ["#", "Side", "Rank", "Rider Name", "Rider Hometown", "Bull Name"]):
        rr[f"{col}13"] = text
    rr["B14"] = 1                                 # not drawn yet
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class DaySheetTest(unittest.TestCase):
    def test_reads_one_event_and_asks_which(self):
        result = importer.parse_xlsx_draw_sheet(_workbook())
        self.assertEqual(len(result["events"]), 1)
        ev = result["events"][0]
        self.assertTrue(ev["ask_event"])           # never guessed
        self.assertEqual(ev["name"], "")
        self.assertEqual([r["name"] for r in ev["rounds"]], ["Round 1 (Long-Go)"])
        entries = ev["rounds"][0]["entries"]
        self.assertEqual([(e["draw_number"], e["name"], e["hometown"], e["draw_animal"]) for e in entries], [
            (1, "AARON ROY", "YELLOW GRASS, SK, CAN", "LUCIFER"),
            (2, "JORDAN HANSEN", "AMISK, AB, CAN", "SLIP UP"),
            (3, "JORDAN HANSEN", "AMISK, AB, CAN", "FREE WILLIE"),
            (None, "", "", "RANAHAN"),             # re-ride bull -> reserve row
        ])
        self.assertIn("Round 2 (Short-Go) has no contestants drawn yet", " ".join(result["notes"]))

    def test_rodeocanada_sheets_unchanged(self):
        wb = openpyxl.Workbook()
        ws = wb.active
        for row in (["EVENT: SADDLE BRONC"], ["PERFORMANCE #1", "Thu Jun 25 2026"],
                    ["1 Kyle Wanchuk", "Stettler AB", "C5S 3371 Devils Son"]):
            ws.append(row)
        buf = io.BytesIO()
        wb.save(buf)
        result = importer.parse_xlsx_draw_sheet(buf.getvalue())
        self.assertEqual(result["events"][0]["name"], "Saddle Bronc")
        self.assertNotIn("ask_event", result["events"][0])


if __name__ == "__main__":
    unittest.main()


class DrawTableTest(unittest.TestCase):
    """The flat EVENT / PERF # / DRAW # / NAME ... table (CPRA "Rodeo Draw" export)."""
    ROWS = [
        ["EVENT", "PERF #", None, "DRAW #", "NAME", "HOMETOWN", "STOCK / HEELER NAME", "HEELER HOMETOWN"],
        ["SADDLE BRONC", "1", None, "1", "DYLAN YOUNG", "STURGEON COUNTY", "C5S 5616 NDN CAR", None],
        ["SADDLE BRONC", "1", None, "RR", None, None, "C5S 184 HIGH VALLEY", None],
        ["SADDLE BRONC", "1", None, "2", "CARTER SANDBERG", "NANTON,AB", "C5S 15G CLASSIC BEAR", None],
        [None] * 8,
        ["TEAM ROPING", "1", None, "1", "COLE ROBERTSON", "FOOTHILLS, AB", "COLT CORNET", "BRANT, AB"],
        ["TEAM ROPING", "5", None, "1", "TADE TONNESON", "X, TX", "SUTTON SENTER", "WOLFFORTH, TX"],
    ]

    def test_parse(self):
        r = importer.parse_draw_table(self.ROWS)
        self.assertEqual(r["warnings"], [])
        sb, tr = r["events"]
        self.assertEqual((sb["name"], sb["scoring_type"]), ("Saddle Bronc", "judged"))
        names = [e["name"] for e in sb["rounds"][0]["entries"]]
        self.assertEqual(names, ["DYLAN YOUNG", "CARTER SANDBERG", ""])     # RR row at the bottom
        self.assertEqual(sb["rounds"][0]["entries"][2]["draw_animal"], "C5S 184 HIGH VALLEY")
        self.assertEqual([(x["name"], x["round_number"]) for x in tr["rounds"]], [("Perf #1", 1), ("Perf #5", 5)])
        e = tr["rounds"][0]["entries"][0]
        self.assertEqual((e["partner"], e["partner_hometown"], e["draw_animal"]), ("COLT CORNET", "BRANT, AB", ""))

    def test_other_layouts_pass_through(self):
        self.assertIsNone(importer.parse_draw_table([["EVENT: SADDLE BRONC"], ["1 JOHN", "TOWN", "STOCK"]]))

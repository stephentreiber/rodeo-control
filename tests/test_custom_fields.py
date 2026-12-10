"""Tests for custom_fields.py. Run from the app folder: python -m unittest discover tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import custom_fields as cf  # noqa: E402


class RenderTest(unittest.TestCase):
    V = {"name": "JOHN MCKENZIE", "stock": "C5S 840 WILD MOON", "stock_name": "WILD MOON", "score": "86.50",
         "hometown": "PONOKA, AB"}

    def test_basic(self):
        self.assertEqual(cf.render("{name} on {stock_name:title} - {score}", self.V),
                         "JOHN MCKENZIE on Wild Moon - 86.50")

    def test_empty_chips_drop_their_text(self):
        t = "{name} on {stock} - {score}"
        self.assertEqual(cf.render(t, {"name": "A", "score": "8.45"}), "A - 8.45")      # timed: no stock
        self.assertEqual(cf.render(t, {"name": "A", "stock": "S"}), "A on S")          # not scored yet
        self.assertEqual(cf.render("#{draw} {name}", {"name": "A"}), "A")
        self.assertEqual(cf.render("{name} pts {score} pts", {"name": "A"}), "A")
        self.assertEqual(cf.render(t, {}), "")

    def test_brackets_close_with_their_chip(self):
        t = "{name} ({hometown}) - {score}"
        self.assertEqual(cf.render(t, self.V), "JOHN MCKENZIE (PONOKA, AB) - 86.50")
        self.assertEqual(cf.render(t, {"name": "A", "score": "8"}), "A - 8")

    def test_unknown_keys_stay_visible(self):
        self.assertEqual(cf.render("{nme} {name}", {"name": "A"}), "{nme} A")

    def test_title_case(self):
        self.assertEqual(cf.title_case("SHANE O'BRIEN"), "Shane O'Brien")
        self.assertEqual(cf.title_case("JEAN-LUC MCKENZIE III"), "Jean-Luc McKenzie III")
        self.assertEqual(cf.title_case("C5S 15G CLASSIC BEAR"), "C5S 15G Classic Bear")
        self.assertEqual(cf.title_case("ROCKY VIEW CTY, AB", hometown=True), "Rocky View Cty, AB")
        self.assertEqual(cf.title_case("WARWICK, AUSTRALIA", hometown=True), "Warwick, Australia")
        # Only chips that allow it: a brand never changes.
        self.assertEqual(cf.render("{brand:title}", {"brand": "F58X"}), "F58X")

    def test_row_values(self):
        r = {"name": "JOHN SMITH", "partner": "", "entry_label": "(2)", "hometown": "X", "draw_animal": "C5S 840 WILD MOON",
             "draw_number": 4, "place": 1, "tied": False, "position": 1, "money_text": "$500", "total_text": "$900"}
        v = cf.row_values(r, "86.50")
        self.assertEqual((v["name"], v["lastname"], v["brand"], v["stock_name"], v["draw"], v["money"]),
                         ("JOHN SMITH (2)", "SMITH (2)", "840", "WILD MOON", "4", "$500"))
        team = dict(r, partner="JIM JONES", partner_hometown="Y", entry_label="")
        self.assertEqual(cf.row_values(team, "5.5")["name"], "JOHN SMITH/JIM JONES")


if __name__ == "__main__":
    unittest.main()

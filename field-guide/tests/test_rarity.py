import json
import sys
import unittest
from pathlib import Path

GUIDE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GUIDE))
from rarity import rarity_catalog, rating_on, season_index


class ChecklistRarityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        seasons = json.loads((GUIDE / "data" / "seasons.json").read_text())
        cls.catalog = rarity_catalog(seasons, seasons["species"])

    def test_checklist_season_boundaries(self):
        cases = [
            ("chicago", "2024-02-29", "Winter"),
            ("chicago", "2024-03-01", "Early spring"),
            ("chicago", "2024-04-20", "Early spring"),
            ("chicago", "2024-04-21", "Late spring"),
            ("chicago", "2024-06-11", "Summer"),
            ("chicago", "2024-08-21", "Early fall"),
            ("chicago", "2024-10-01", "Late fall"),
            ("chicago", "2024-12-01", "Winter"),
            ("boston", "2024-01-01", "Winter"),
            ("boston", "2024-03-01", "Spring"),
            ("boston", "2024-06-01", "Summer"),
            ("boston", "2024-09-01", "Fall"),
            ("boston", "2024-12-01", "Winter"),
        ]
        for station, day, expected in cases:
            with self.subTest(station=station, day=day):
                region = self.catalog["regions"][station]
                index = season_index(region, day)
                self.assertEqual(region["seasons"][index]["label"], expected)

    def test_seasonal_rating_takes_precedence_over_annual_designation(self):
        winter = rating_on(self.catalog, "bargol", "boston", "2024-12-05")
        summer = rating_on(self.catalog, "bargol", "boston", "2024-07-05")
        self.assertEqual((winter["code"], winter["basis"]), ("R", "seasonal"))
        self.assertEqual((summer["code"], summer["basis"]), ("vagrant", "checklist-wide"))

    def test_unknown_absent_and_historical_forms_remain_unrated(self):
        for code, station, day in [
            ("aldfly", "chicago", "2024-09-01"),
            ("acafly", "chicago", "2024-12-01"),
            ("redpol1", "chicago", "2024-12-01"),
            ("redpol1", "boston", "2024-12-01"),
        ]:
            with self.subTest(code=code, station=station, day=day):
                self.assertIsNone(rating_on(self.catalog, code, station, day))

    def test_every_rarity_label_has_the_intended_numeric_order(self):
        expected = {
            "chicago": {"A": 0, "C": 1, "F": 2, "U": 3, "R": 4, "O": 5, "a": 6, "appendix": 6},
            "boston": {"A": 0, "C": 1, "U": 3, "R": 4, "O": 5, "vagrant": 5},
        }
        for station, levels in expected.items():
            region = self.catalog["regions"][station]
            self.assertEqual({code: level["rank"] for code, level in region["levels"].items()}, levels)
            for code, areas in self.catalog["species"].items():
                with self.subTest(station=station, species=code):
                    self.assertEqual(len(areas[station]), len(region["seasons"]))
                    self.assertTrue(all(symbol is None or symbol in levels for symbol in areas[station]))

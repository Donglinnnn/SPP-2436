"""Use synthetic quantities and an in-memory copy of the Brightway table structure."""
from contextlib import closing
import pickle
import sqlite3
import unittest
from unittest.mock import patch

from src.recipes import background as bg
from src.recipes.sorting_inventory import ACTIVITY_CODE, DATABASE, read_sorting_inventory
from sorting_helpers import fixture


class SortingInventoryTests(unittest.TestCase):
    def read(self, sql=None, params=()):
        with closing(sqlite3.connect(":memory:")) as conn:
            fixture(conn)
            if sql:
                conn.execute(sql, params)
            conn.execute("PRAGMA query_only = ON")
            with patch.object(bg, "DATABASE", DATABASE), patch.object(bg, "connection", return_value=conn):
                return read_sorting_inventory()

    def test_only_selected_direct_inputs_are_aggregated(self):
        amounts, source = self.read()
        self.assertEqual(amounts, dict(electricity_kwh=45, diesel_burned_mj=2,
                                       hydraulic_digger_m3=3, sorting_facility_unit=4))
        self.assertEqual(source["exchange_counts"], dict(electricity_kwh=9, diesel_burned_mj=1,
                                                         hydraulic_digger_m3=1, sorting_facility_unit=1))
        self.assertEqual(source["inventory_basis"], "processed_input")
        self.assertEqual(source["reference_amount"], -1)
        self.assertEqual(source["activity_code"], "8d427e73fe795fc56e449519ceca049e")

    def test_missing_duplicate_and_wrong_identity_fail(self):
        for sql in (
            "DELETE FROM exchangedataset WHERE type='production'",
            "UPDATE activitydataset SET location='CH' WHERE product='waste concrete gravel'",
            "DELETE FROM exchangedataset WHERE input_code='grid-2'",
            "UPDATE activitydataset SET location='area-1' WHERE code='grid-2'",
            "DELETE FROM activitydataset WHERE code='excavation'",
            "UPDATE activitydataset SET name='unrelated' WHERE code='diesel'",
            "UPDATE exchangedataset SET type='biosphere' WHERE input_code='facility'",
            "INSERT INTO exchangedataset SELECT * FROM exchangedataset WHERE input_code='diesel'",
        ):
            with self.subTest(sql=sql), self.assertRaises(bg.BackgroundUnavailable):
                self.read(sql)

    def test_sign_units_and_corrupt_data_fail(self):
        for code, data in (
            (ACTIVITY_CODE, dict(unit="kilogram", amount=1)),
            ("excavation", dict(unit="kilogram", amount=5)),
            ("diesel", dict(unit="megajoule", amount=-2)),
            ("grid-3", dict(unit="kilowatt hour", amount=float("nan"))),
            ("facility", dict(unit="unit", amount=True)),
            ("facility", None),
        ):
            with self.subTest(code=code, data=data), self.assertRaises(bg.BackgroundUnavailable):
                self.read("UPDATE exchangedataset SET data=? WHERE input_code=?",
                          (pickle.dumps(data) if data else b"invalid", code))

    def test_no_project_or_other_database_has_no_fallback(self):
        with patch.object(bg, "DATABASE", DATABASE), patch.object(bg, "PROJECT", None):
            with self.assertRaisesRegex(bg.BackgroundUnavailable, "Sorting"):
                read_sorting_inventory()
        with patch.object(bg, "DATABASE", "another-version"), patch.object(bg, "connection") as opened:
            with self.assertRaises(bg.BackgroundUnavailable):
                read_sorting_inventory()
            opened.assert_not_called()


if __name__ == "__main__":
    unittest.main()

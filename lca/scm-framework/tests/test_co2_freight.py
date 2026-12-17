"""Use synthetic market exchanges. No local Brightway project is needed."""
import copy
import json
from pathlib import Path
import pickle
import sqlite3
import unittest
from unittest.mock import patch

from examples.paper_cases.case_runtime import supply_with_freight
from examples.paper_cases.co2_freight import DATABASE, FREIGHT, MARKET, read_common_freight
from src.recipes import background as bg, examples
from src.recipes.co2_sources import activity_rows


PAPER = Path(__file__).resolve().parents[1] / "examples" / "paper_cases"


def fixture():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE activitydataset (id INTEGER PRIMARY KEY, database, code, name, location, product, data);
        CREATE TABLE exchangedataset (output_database, output_code, input_database, input_code, type, data);
    """)

    def add(code, name, unit, kind, amount):
        db.execute("INSERT INTO activitydataset VALUES (NULL,?,?,?,?,?,?)",
                   (DATABASE, code, name, "RER", "fixture", pickle.dumps(dict(unit=unit))))
        db.execute("INSERT INTO exchangedataset VALUES (?,?,?,?,?,?)",
                   (DATABASE, MARKET["code"], DATABASE, code, kind,
                    pickle.dumps(dict(amount=amount, type=kind, unit=unit))))

    add(MARKET["code"], MARKET["name"], "kilogram", "production", 1)
    add("plant", "Synthetic CO2 production", "kilogram", "technosphere", 42)
    for (code, name), amount in zip(FREIGHT.items(), (.123456, .654321)):
        add(code, name, "ton kilometer", "technosphere", amount)
    return db


class FreightTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(bg, "DATABASE", DATABASE))

    def test_paper_uses_native_amounts_and_preserves_input(self):
        for case in ("BOFS-AQU", "BOFS-DRY", "CSS-PWC"):
            supply = json.loads((PAPER / (case + ".json")).read_text())["background"]["co2_supply"]
            original = copy.deepcopy(supply)
            with self.subTest(case=case), patch.object(bg, "connection", side_effect=fixture):
                result = supply_with_freight(supply, bg)
                self.assertEqual(supply, original)
                self.assertEqual(result["technosphere"][:-2], supply["technosphere"])
                rows = result["technosphere"][-2:]
                self.assertEqual([r["amount"] for r in rows], [.123456, .654321])
                self.assertEqual([r["code"] for r in rows], list(FREIGHT))
                supply["common_freight"]["exchanges"][0]["amount"] = 7
                with self.assertRaises(ValueError):
                    supply_with_freight(supply, bg)

    def test_only_the_web_scenarios_with_explicit_freight_read_the_market(self):
        with patch.object(bg, "connection", side_effect=fixture) as connection, \
                patch.object(bg, "exact_activity", return_value={}):
            for key in ("C0", "C1", "C2"):
                freight = [amount for amount, unit, _ in activity_rows(key) if unit == "ton kilometer"]
                self.assertEqual(freight, [] if key == "C2" else [.1235, .6543])
            self.assertEqual(connection.call_count, 2)

    def test_invalid_freight_does_not_silently_change_the_inventory(self):
        for sql in (
            "DELETE FROM exchangedataset WHERE type='production'",
            "DELETE FROM exchangedataset WHERE input_code=?",
            "INSERT INTO exchangedataset SELECT * FROM exchangedataset WHERE input_code=?",
            "UPDATE activitydataset SET location='CH' WHERE code=?",
            "UPDATE exchangedataset SET data=? WHERE type='technosphere'",
        ):
            conn = fixture()
            invalid = pickle.dumps(dict(type="technosphere", unit="kilogram", amount=2))
            param = invalid if "SET data" in sql else next(iter(FREIGHT))
            conn.execute(sql, (param,) if "?" in sql else ())
            with self.subTest(sql=sql), patch.object(bg, "connection", return_value=conn):
                with self.assertRaises(bg.BackgroundUnavailable):
                    read_common_freight(bg)

    def test_no_database_or_wrong_version_has_no_default_amount(self):
        with patch.object(bg, "PROJECT", None), self.assertRaises(bg.BackgroundUnavailable):
            read_common_freight(bg)
        with patch.object(bg, "DATABASE", "other"), patch.object(bg, "connection") as opened:
            with self.assertRaises(bg.BackgroundUnavailable):
                read_common_freight(bg)
            opened.assert_not_called()

    def test_older_example_download_omits_amounts_without_rewriting_the_file(self):
        source = examples.WEB_EXAMPLES / "production" / "BOFS-DRY.json"
        data = json.loads(source.read_text())
        old = copy.deepcopy(data)
        old["sources"]["COMMON_FREIGHT"]["note"] = "Example road and rail tonne-km per kg supplied CO2"
        with patch.object(Path, "read_text", return_value=json.dumps(old)), patch.object(Path, "write_text") as write:
            self.assertEqual(examples._read("production", "BOFS-DRY"), data)
            write.assert_not_called()

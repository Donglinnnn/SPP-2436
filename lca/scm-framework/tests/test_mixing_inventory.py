"""Ordinary mixing with synthetic local exchanges and no licensed input files."""
import pickle
import sqlite3
import unittest
from unittest.mock import patch

from src.recipes import background as bg
from src.recipes import mixing_inventory as mixing


def project():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE activitydataset (id INTEGER PRIMARY KEY, database, code, name, location, product, type, data);
        CREATE TABLE exchangedataset (id INTEGER PRIMARY KEY, input_database, input_code,
                                      output_database, output_code, type, data);
    """)

    def add(code, product, unit, amount, kind="technosphere", name=None, region="XX", **attributes):
        biosphere = kind == "biosphere"
        database = "test-emissions" if biosphere else bg.DATABASE
        activity = dict(unit=unit, categories=("air",), **{"production amount": -1 if amount < 0 else 1})
        db.execute("INSERT INTO activitydataset VALUES (NULL,?,?,?,?,?,?,?)", (
            database, code, name or product, region, product, "emission" if biosphere else "process",
            pickle.dumps(activity)))
        exchange = dict(unit=unit, amount=amount, type=kind, **attributes)
        db.execute("INSERT INTO exchangedataset VALUES (NULL,?,?,?,?,?,?)", (
            database, code, bg.DATABASE, mixing.SOURCE_CODE, kind, pickle.dumps(exchange)))

    add(mixing.SOURCE_CODE, "concrete, 50MPa", "cubic meter", 1, "production", mixing.SOURCE_NAME, "RoW")
    add("cement", "cement, Portland", "kilogram", 500)
    add("sand", "sand", "kilogram", 800)
    add(mixing.MV, "electricity, medium voltage", "kilowatt hour", 1,
        name="market for electricity, medium voltage", region="DE")
    for i in range(7):
        add(f"power-{i}", "electricity, medium voltage", "kilowatt hour", 2)
    for i in range(6):
        add(f"tap-{i}", "tap water", "kilogram", (i + 1) * 5,
            properties={"non-process water, net": {"amount": 21, "unit": "kg"}})
    for i in range(3):
        add(f"waste-{i}", "waste concrete", "kilogram", -2)
    for i in range(2):
        add(f"treatment-{i}", "wastewater from concrete production", "cubic meter", -0.009)
    add("factory", "concrete mixing factory", "unit", 0.1)
    add("fuel", "diesel, burned in building machine", "megajoule", 5)
    add("rubber", "synthetic rubber", "kilogram", 1)
    add("steel", "steel, low-alloyed, hot rolled", "kilogram", 1)
    for i in range(2):
        add(f"oil-{i}", "lubricating oil", "kilogram", 0.2)
        add(f"heat-{i}", "heat, district or industrial, natural gas", "megajoule", 3)
    add("evaporation", None, "cubic meter", 0.003, "biosphere", "Water")
    for i in range(5):
        add(f"emission-{i}", None, "kilogram", 0.01, "biosphere", f"Test flow {i}")
    db.commit()
    return db


def scores(inputs, emissions):
    return dict(scores={p["code"]: -1 if p["code"].startswith(("waste-", "treatment-")) else 1
                        for p in inputs}, elementary_scores={p["code"]: 2 for p in emissions})


class MixingTests(unittest.TestCase):
    def setUp(self):
        mixing.characterized.cache_clear()
        self.addCleanup(mixing.characterized.cache_clear)
        self.connection = self.enterContext(patch.object(bg, "connection", side_effect=project))
        self.fingerprint = self.enterContext(patch.object(bg, "fingerprint", return_value="test-project"))
        self.worker = self.enterContext(patch.object(bg, "run_worker", side_effect=scores))

    def test_signed_operation_and_cache(self):
        self.assertEqual(bg.preparation_status(), {"available": True})
        self.worker.assert_not_called()
        rows = bg.preparation()["retained_exchanges"]
        amounts = {r["input_code"]: r["amount"] for r in rows}
        self.assertEqual(len(amounts), 26)
        self.assertEqual([len(group) for group in self.worker.call_args.args], [20, 6])
        self.assertFalse({"cement", "sand", "power-0"} & amounts.keys())
        self.assertEqual(amounts[mixing.MV], 15)
        self.assertEqual([amounts[f"tap-{i}"] for i in range(6)], [1, 2, 3, 4, 5, 6])
        self.assertEqual(amounts["waste-0"], -2)
        self.assertEqual(amounts["treatment-0"], -0.009)
        rows.clear()  # A caller cannot change the cached inventory.
        total = bg.preparation_gwp()
        self.assertEqual(total["exchange_count"], 26)
        self.assertAlmostEqual(total["gwp_kg_co2e_m3"], sum(abs(q) for q in amounts.values()) + 0.053)
        self.worker.assert_called_once()
        self.fingerprint.return_value = "updated-project"
        bg.preparation()
        self.assertEqual(self.worker.call_count, 2)

    def test_incomplete_project_or_bad_water_balance_has_no_file_fallback(self):
        for code in ("tap-2", "power-4", "waste-2", "treatment-1", "evaporation"):
            def partial():
                db = project()
                db.execute("DELETE FROM exchangedataset WHERE input_code=?", (code,))
                return db
            with self.subTest(missing=code):
                self.connection.side_effect = partial
                self.assertFalse(bg.preparation_status()["available"])
                with self.assertRaises(bg.BackgroundUnavailable):
                    bg.preparation_gwp()
        self.worker.assert_not_called()

    def test_missing_elementary_score_is_not_silently_zero(self):
        self.worker.side_effect = lambda a, b: scores(a, b[1:])
        with self.assertRaises(bg.BackgroundUnavailable):
            bg.preparation_gwp()


if __name__ == "__main__":
    unittest.main()

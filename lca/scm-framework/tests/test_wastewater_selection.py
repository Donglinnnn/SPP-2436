"""Route-specific wastewater selection, with real APIs and synthetic LCIA data."""
import copy
import json
import pickle
import sqlite3
import unittest
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

from boundary_helpers import boundary_material, current_settings, synthetic_co2_freight, temporary_database

from src import db
from src.application import create_app
from src.recipes import background as bg, calculation as calc


AVERAGE = "synthetic-average-wastewater"
CONCRETE = "synthetic-concrete-wastewater"


def wet_route(*, wastewater_code=None, water_ratio=2):
    settings = current_settings(carbon_accounting={"mode": "legacy_release_minus_storage"})
    if wastewater_code is not None:
        settings["wastewater_code"] = wastewater_code
    return dict(product_type="SCM", pathway_name="Synthetic wet route",
                reference_product="Synthetic dry product", functional_unit_kg=1,
                material=boundary_material(), lca_settings=settings,
                processes=[dict(process_name="Carbonation", process_order=1, parameters=[
                    dict(parameter_code="carbonation_model", value="general_operating_v2"),
                    dict(parameter_code="co2_uptake_kg", value=.1),
                    dict(parameter_code="t_reaction_h", value=2),
                    dict(parameter_code="condition_inputs", value=dict(
                        water_mode="wet", water_powder_ratio=water_ratio,
                        gas_mode="none", separation=True, drying=True)),
                ])])


@contextmanager
def synthetic_wastewater_background():
    """Keep the real selector and calculation; replace only external data access."""
    units = dict(electricity="kilowatt hour", heat="megajoule", water="kilogram",
                 wastewater="cubic meter", diesel="megajoule", machine="kilogram",
                 digger="cubic meter", sorting="unit", thermal_factory="unit",
                 carbonation_factory="unit", cement="kilogram", sand="kilogram",
                 aggregate="kilogram")
    providers = {key: dict(database="synthetic-test", code=key, name=f"Synthetic {key}",
                          location="XX", unit=unit, reference_product=key)
                 for key, unit in units.items()}
    providers["wastewater"].update(code=AVERAGE, name="market for wastewater, average")
    concrete = dict(providers["wastewater"], code=CONCRETE,
                    name="market for wastewater from concrete production", location="YY")
    with ExitStack() as stack:
        stack.enter_context(synthetic_co2_freight())
        stack.enter_context(patch.object(bg, "catalogue", return_value=dict(
            providers=providers, cements=[providers["cement"]])))
        stack.enter_context(patch.object(bg, "wastewater_providers", return_value=[
            providers["wastewater"], concrete]))
        stack.enter_context(patch.object(bg, "sensitivity_energy", return_value=(
            providers["electricity"], None, providers["heat"], None)))
        stack.enter_context(patch.object(bg, "fingerprint", return_value="synthetic-wastewater"))
        stack.enter_context(patch.object(bg, "exact_activity", side_effect=lambda name, location, unit:
            dict(database="synthetic-test", code=name, name=name, location=location,
                 unit=unit, reference_product=name)))
        scores = stack.enter_context(patch.object(bg, "factors", side_effect=lambda rows: {
            row["code"]: {AVERAGE: -.4, CONCRETE: -.15}.get(row["code"], .5)
            for row in rows}))
        # A wastewater choice must not require unrelated freight catalogue access.
        stack.enter_context(patch.object(bg, "lca_catalogue", side_effect=AssertionError(
            "Wastewater selection unexpectedly accessed the full transport catalogue")))
        yield providers, scores


def wastewater_row(snapshot):
    return next(row for row in snapshot["contributions"]
                if row["flow"] == "wastewater_treatment_kg")


class WastewaterSelectionTests(unittest.TestCase):
    def setUp(self):
        self.client = create_app().test_client()

    def test_explicit_choice_changes_only_wastewater_and_does_not_leak_to_other_routes(self):
        first = wet_route()
        selected = wet_route(wastewater_code=CONCRETE)
        other = wet_route(water_ratio=3)
        original_selected = copy.deepcopy(selected)
        with synthetic_wastewater_background() as (providers, _):
            baseline = calc.characterize_scm(first)
            other_before = calc.characterize_scm(other)
            actual = calc.characterize_scm(selected)
            other_after = calc.characterize_scm(other)

            self.assertEqual(selected, original_selected)
            self.assertEqual(actual["foreground"]["summary"]["allocated_totals"],
                             baseline["foreground"]["summary"]["allocated_totals"])
            self.assertEqual(actual["energy"], baseline["energy"])
            before_rows = {row["flow"]: row for row in baseline["contributions"]}
            after_rows = {row["flow"]: row for row in actual["contributions"]}
            self.assertEqual(before_rows.keys(), after_rows.keys())
            for flow in before_rows.keys() - {"wastewater_treatment_kg"}:
                self.assertEqual(before_rows[flow], after_rows[flow], flow)
            before = wastewater_row(baseline)
            after = wastewater_row(actual)
            self.assertEqual(before["amount"], after["amount"])
            self.assertLess(after["amount"], 0)
            self.assertGreater(after["gwp"], 0)
            self.assertEqual(after["provider"]["code"], CONCRETE)
            volume = baseline["foreground"]["summary"]["allocated_totals"]["wastewater_treatment_kg"] / 1000
            self.assertAlmostEqual(actual["gwp_kg_co2e_kg"] - baseline["gwp_kg_co2e_kg"],
                                   volume * (.15 - .4), places=12)
            self.assertEqual(actual["pathway"]["lca_settings"]["wastewater_code"], CONCRETE)
            self.assertNotIn("wastewater_code", baseline["pathway"]["lca_settings"])
            self.assertEqual(other_before, other_after)
            self.assertEqual(providers["wastewater"]["code"], AVERAGE)

    def test_selection_survives_project_snapshot_export_and_recipe_reuse(self):
        with temporary_database(), synthetic_wastewater_background():
            payload = wet_route(wastewater_code=CONCRETE)
            saved = self.client.post("/api/v1/projects", json=payload)
            self.assertEqual(saved.status_code, 201, saved.get_json())
            project_id = saved.get_json()["id"]
            reopened = self.client.get(f"/api/v1/projects/{project_id}").get_json()
            self.assertEqual(reopened["pathway"]["lca_settings"]["wastewater_code"], CONCRETE)
            reopened_input = dict(reopened["pathway"], material=reopened["material"],
                                  processes=reopened["processes"])

            exported = self.client.post("/api/v1/calculate/export", json=reopened_input)
            self.assertEqual(exported.status_code, 200, exported.get_json())
            exported_record = json.loads(exported.data)
            self.assertEqual(exported_record["route"]["lca_settings"]["wastewater_code"], CONCRETE)

            # Packaging must use the saved selection, not the client's forged pathway.
            packaged = self.client.post(f"/api/v1/scm-items/from-project/{project_id}", json=dict(
                name="Selected wastewater SCM", density_kg_m3=2500, pathway=wet_route()))
            self.assertEqual(packaged.status_code, 201, packaged.get_json())
            item = packaged.get_json()
            snapshot = item["snapshot"]
            self.assertEqual(snapshot["pathway"]["lca_settings"]["wastewater_code"], CONCRETE)
            self.assertEqual(snapshot["lcia_recording"]["scenario_settings"]["wastewater_code"], CONCRETE)
            link = next(row for row in snapshot["lcia_recording"]["provider_links"]
                        if row["flow_key"] == "wastewater_treatment_kg")
            self.assertEqual(link["provider"]["code"], CONCRETE)
            self.assertEqual(link["quantity"], wastewater_row(snapshot)["amount"])
            self.assertEqual(self.client.get(f"/api/v1/scm-items/{item['id']}").get_json(), item)

            calculated = self.client.post("/api/v1/lca/calculate", json=reopened_input)
            self.assertEqual(calculated.status_code, 200, calculated.get_json())
            resolution = calculated.get_json()["records"]["C"]["lcia_resolution"]
            self.assertEqual(resolution["scenario_settings"]["wastewater_code"], CONCRETE)
            self.assertEqual(next(row["provider"]["code"] for row in resolution["provider_links"]
                                  if row["flow_key"] == "wastewater_treatment_kg"), CONCRETE)

            with db.get_connection() as conn:
                original_snapshot = conn.execute(
                    "SELECT snapshot_json,snapshot_hash FROM scm_items WHERE id=?", (item["id"],)
                ).fetchone()
            recipe = self.client.post("/api/v1/recipes", json=dict(
                name="Selected wastewater recipe", specimen_class="paste", basis="per_m3",
                amounts=dict(cement=400, scm=100, water=200), scm_item_id=item["id"],
                preparation_mode="none", scm_transport=dict(enabled=False)))
            self.assertEqual(recipe.status_code, 201, recipe.get_json())
            record = recipe.get_json()
            scm = next(row for row in record["result"]["ingredients"] if row["ingredient"] == "scm")
            self.assertEqual(scm["source"]["snapshot_hash"], item["snapshot_hash"])
            self.assertAlmostEqual(scm["gwp_kg_co2e_m3"], 100 * snapshot["gwp_kg_co2e_kg"])
            self.assertEqual(self.client.get(f"/api/v1/recipes/{record['id']}").get_json(), record)
            with db.get_connection() as conn:
                self.assertEqual(tuple(conn.execute(
                    "SELECT snapshot_json,snapshot_hash FROM scm_items WHERE id=?", (item["id"],)
                ).fetchone()), tuple(original_snapshot))

    def test_invalid_selection_types_are_rejected_before_background_calculation(self):
        with temporary_database(), synthetic_wastewater_background() as (_, factors):
            for invalid in (None, "", "  ", 3, False, [], {}):
                with self.subTest(value=invalid):
                    payload = wet_route()
                    payload["lca_settings"]["wastewater_code"] = invalid
                    saved = self.client.post("/api/v1/projects", json=payload)
                    self.assertEqual(saved.status_code, 400, saved.get_json())
                    result = self.client.post("/api/v1/lca/calculate", json=payload)
                    self.assertEqual(result.status_code, 422, result.get_json())
                    self.assertIn("wastewater", result.get_data(as_text=True))
            factors.assert_not_called()
            with db.get_connection() as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM pathways").fetchone()[0], 0)

    def test_unknown_selection_has_no_fallback_or_saved_snapshot(self):
        with temporary_database(), synthetic_wastewater_background() as (_, factors):
            invalid = wet_route(wastewater_code="unavailable-wastewater")
            result = self.client.post("/api/v1/scm-items", json=dict(
                name="Invalid selection", density_kg_m3=2500, pathway=invalid))
            self.assertEqual(result.status_code, 422, result.get_json())
            self.assertIn("wastewater", result.get_data(as_text=True))
            factors.assert_not_called()
            with db.get_connection() as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM scm_items").fetchone()[0], 0)

    def test_catalogue_excludes_incompatible_unit_and_production_sign(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE activitydataset (id INTEGER, database TEXT, code TEXT, "
                     "name TEXT, location TEXT, product TEXT, data BLOB)")
        candidates = [
            ("average", "market for wastewater, average", "XX", "cubic meter", -1, bg.DATABASE),
            ("concrete", "market for wastewater from concrete production", "YY", "cubic meter", -1, bg.DATABASE),
            ("concrete-other-region", "market for wastewater from concrete production", "ZZ", "cubic meter", -1, bg.DATABASE),
            ("wrong-unit", "market for wastewater, average", "XX", "kilogram", -1, bg.DATABASE),
            ("wrong-sign", "market for wastewater, average", "XX", "cubic meter", 1, bg.DATABASE),
            ("unknown-sign", "market for wastewater, average", "XX", "cubic meter", None, bg.DATABASE),
            ("other-product", "market for tap water", "XX", "cubic meter", -1, bg.DATABASE),
            ("other-database", "market for wastewater, average", "XX", "cubic meter", -1, "unrelated"),
        ]
        for index, (code, name, location, unit, production, database) in enumerate(candidates):
            conn.execute("INSERT INTO activitydataset VALUES (?,?,?,?,?,?,?)", (
                index, database, code, name, location, "wastewater",
                pickle.dumps({"unit": unit, "production amount": production})))
        bg.wastewater_providers.cache_clear()
        try:
            with patch.object(bg, "connection", return_value=conn):
                actual = bg.wastewater_providers()
                self.assertEqual({row["code"] for row in actual},
                                 {"average", "concrete", "concrete-other-region"})
                self.assertEqual(bg.selected_provider("wastewater", "concrete")["location"], "YY")
                for code in ("wrong-unit", "wrong-sign", "unknown-sign", "other-product", "other-database"):
                    with self.subTest(code=code), self.assertRaisesRegex(ValueError, "wastewater"):
                        bg.selected_provider("wastewater", code)
        finally:
            bg.wastewater_providers.cache_clear()
            conn.close()


if __name__ == "__main__":
    unittest.main()

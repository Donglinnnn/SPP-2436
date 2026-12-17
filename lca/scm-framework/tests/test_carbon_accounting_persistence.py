"""Accounting choices survive APIs and immutable snapshots, without real databases."""
import copy
import hashlib
import json
import unittest

from boundary_helpers import boundary_material, current_settings, synthetic_background, temporary_database

from src import db
from src.application import create_app


LEGACY = {"mode": "legacy_release_minus_storage"}
NO_CREDIT = {"mode": "no_additional_source_credit"}
C0_AVOIDED = {"mode": "c0_source_avoided_once", "credit_owner": "this_route",
              "counterfactual": "source_release_without_capture"}
SOURCE_AVOIDED = {"mode": "source_avoided_once", "credit_owner": "this_route",
                  "counterfactual": "source_release_without_capture",
                  "source_product_accounting": "reference_emissions_unchanged",
                  "supply_credit": "not_included"}


def carbonation_request(accounting=None, *, source="C0"):
    settings = current_settings(co2_source=source)
    if accounting is not None:
        settings["carbon_accounting"] = copy.deepcopy(accounting)
    return dict(product_type="SCM", pathway_name="Synthetic carbonation accounting route",
                reference_product="Synthetic dry carbonated material", functional_unit_kg=3,
                material=boundary_material(), lca_settings=settings,
                processes=[dict(process_name="Carbonation", process_order=1, parameters=[
                    dict(parameter_code="carbonation_model", value="general_operating_v2"),
                    dict(parameter_code="co2_uptake_kg", value=.1),
                    dict(parameter_code="t_reaction_h", value=2),
                    dict(parameter_code="condition_inputs", value={"water_mode": "dry"}),
                ])])


def recipe_request(item_id):
    return dict(name="Synthetic accounting paste", specimen_class="paste", basis="per_m3",
                amounts=dict(cement=400, scm=100, water=200), scm_item_id=item_id,
                preparation_mode="none", scm_transport=dict(enabled=False))


class CarbonAccountingPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.client = create_app().test_client()

    def create_material(self, pathway):
        response = self.client.post("/api/v1/scm-items", json=dict(
            name="Synthetic accounted SCM", density_kg_m3=2500, pathway=pathway))
        self.assertEqual(response.status_code, 201, response.get_json())
        return response.get_json()

    def test_project_save_reopen_and_history_keep_explicit_accounting(self):
        with temporary_database(), synthetic_background():
            for config in (LEGACY, NO_CREDIT, C0_AVOIDED):
                with self.subTest(mode=config["mode"]):
                    payload = carbonation_request(config)
                    saved = self.client.post("/api/v1/projects", json=payload)
                    self.assertEqual(saved.status_code, 201, saved.get_json())
                    project_id = saved.get_json()["id"]
                    reopened = self.client.get(f"/api/v1/projects/{project_id}").get_json()
                    self.assertEqual(reopened["pathway"]["lca_settings"]["carbon_accounting"], config)
                    history = self.client.get("/api/v1/scm-history").get_json()
                    listed = next(row for row in history["projects"] if row["id"] == project_id)
                    self.assertEqual(listed["lca_settings"]["carbon_accounting"], config)
                    # The history action uses saved inputs, not a forged newer choice.
                    forged = carbonation_request(NO_CREDIT if config != NO_CREDIT else LEGACY)
                    response = self.client.post(f"/api/v1/scm-items/from-project/{project_id}", json=dict(
                        name="SCM from saved settings", density_kg_m3=2500, pathway=forged))
                    self.assertEqual(response.status_code, 201, response.get_json())
                    item = response.get_json()
                    self.assertEqual(item["snapshot"]["pathway"]["lca_settings"]["carbon_accounting"], config)
                    self.assertEqual(item["carbon_accounting"]["mode"], config["mode"])

    def test_switch_creates_a_new_snapshot_without_relabelling_the_old_score(self):
        with temporary_database(), synthetic_background():
            old = self.create_material(carbonation_request(LEGACY))
            with db.get_connection() as conn:
                stored = tuple(conn.execute("SELECT snapshot_json,snapshot_hash FROM scm_items WHERE id=?",
                                            (old["id"],)).fetchone())
            new = self.create_material(carbonation_request(C0_AVOIDED))
            self.assertNotEqual(old["id"], new["id"])
            self.assertNotEqual(old["snapshot_hash"], new["snapshot_hash"])
            self.assertNotEqual(old["gwp_kg_co2e_kg"], new["gwp_kg_co2e_kg"])
            self.assertEqual(old["snapshot"]["foreground"]["summary"]["totals"],
                             new["snapshot"]["foreground"]["summary"]["totals"])
            self.assertEqual(self.client.get(f"/api/v1/scm-items/{old['id']}").get_json(), old)
            with db.get_connection() as conn:
                self.assertEqual(tuple(conn.execute("SELECT snapshot_json,snapshot_hash FROM scm_items WHERE id=?",
                                                    (old["id"],)).fetchone()), stored)
            history = self.client.get("/api/v1/scm-history").get_json()["materials"]
            direct_list = self.client.get("/api/v1/scm-items").get_json()["items"]
            for item in (old, new):
                ledger = item["snapshot"]["carbon_accounting"]
                self.assertEqual(item["carbon_accounting"], ledger)
                self.assertTrue(item["carbon_accounting_version"])
                for listing in (history, direct_list):
                    listed = next(row for row in listing if row["id"] == item["id"])
                    self.assertEqual(listed["carbon_accounting"], ledger)
                    self.assertEqual(listed["carbon_accounting_version"], item["carbon_accounting_version"])
                    self.assertEqual(listed["boundary_record"], item["boundary_record"])
                encoded = json.dumps(item["snapshot"], sort_keys=True, ensure_ascii=False, allow_nan=False)
                self.assertEqual(hashlib.sha256(encoded.encode()).hexdigest(), item["snapshot_hash"])

    def test_missing_historical_choice_is_not_rewritten_on_open(self):
        with temporary_database(), synthetic_background():
            payload = carbonation_request()
            saved = self.client.post("/api/v1/projects", json=payload)
            self.assertEqual(saved.status_code, 201, saved.get_json())
            project_id = saved.get_json()["id"]
            with db.get_connection() as conn:
                raw = conn.execute("SELECT lca_settings_json FROM pathways WHERE id=?", (project_id,)).fetchone()[0]
            opened = self.client.get(f"/api/v1/projects/{project_id}").get_json()
            self.assertNotIn("carbon_accounting", opened["pathway"]["lca_settings"])
            self.client.get("/api/v1/scm-history")
            with db.get_connection() as conn:
                self.assertEqual(conn.execute("SELECT lca_settings_json FROM pathways WHERE id=?", (project_id,)).fetchone()[0], raw)
            result = self.client.post("/api/v1/lca/calculate", json=payload)
            self.assertEqual(result.status_code, 200, result.get_json())
            self.assertEqual(result.get_json()["lca"]["carbon_accounting"]["mode"], LEGACY["mode"])

    def test_incomplete_or_wrong_source_credit_cannot_be_saved_or_packaged(self):
        with temporary_database(), synthetic_background():
            for source, config in (("C0", {"mode": C0_AVOIDED["mode"]}),
                                   ("C1", C0_AVOIDED), ("C2", C0_AVOIDED)):
                with self.subTest(source=source, config=config):
                    payload = carbonation_request(config)
                    payload["lca_settings"]["co2_source"] = source
                    self.assertEqual(self.client.post("/api/v1/projects", json=payload).status_code, 400)
                    self.assertEqual(self.client.post("/api/v1/lca/calculate", json=payload).status_code, 422)
                    self.assertEqual(self.client.post("/api/v1/scm-items", json=dict(
                        name="Invalid credit fixture", density_kg_m3=2500, pathway=payload)).status_code, 422)
            with db.get_connection() as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM pathways").fetchone()[0], 0)
                self.assertEqual(conn.execute("SELECT count(*) FROM scm_items").fetchone()[0], 0)

    def test_recipe_save_reopen_preserves_the_scm_ledger_and_boundary(self):
        with temporary_database(), synthetic_background():
            item = self.create_material(carbonation_request(C0_AVOIDED))
            response = self.client.post("/api/v1/recipes", json=recipe_request(item["id"]))
            self.assertEqual(response.status_code, 201, response.get_json())
            saved = response.get_json()
            reopened = self.client.get(f"/api/v1/recipes/{saved['id']}").get_json()
            self.assertEqual(reopened, saved)
            result = saved["result"]
            row = next(row for row in result["ingredients"] if row["ingredient"] == "scm")
            self.assertEqual(row["source"]["snapshot_hash"], item["snapshot_hash"])
            self.assertEqual(row["source"]["carbon_accounting"], item["carbon_accounting"])
            self.assertEqual(result["scm_carbon_accounting"], item["carbon_accounting"])
            self.assertEqual(row["source"]["carbon_accounting_version"], item["carbon_accounting_version"])
            self.assertEqual(result["scm_carbon_accounting_version"], item["carbon_accounting_version"])
            self.assertEqual(row["source"]["boundary_record"], item["boundary_record"])
            self.assertAlmostEqual(row["gwp_kg_co2e_m3"], 100 * item["gwp_kg_co2e_kg"])
            listed = self.client.get("/api/v1/recipes").get_json()["items"][0]
            self.assertEqual(listed["scm_carbon_accounting"], item["carbon_accounting"])
            self.assertEqual(listed["scm_carbon_accounting_version"], item["carbon_accounting_version"])

    def test_foreground_export_identifies_policy_and_lca_records_keep_mass_basis(self):
        with temporary_database(), synthetic_background():
            records = []
            for config in (LEGACY, NO_CREDIT, C0_AVOIDED):
                payload = carbonation_request(config)
                exported = self.client.post("/api/v1/calculate/export", json=payload)
                self.assertEqual(exported.status_code, 200, exported.get_json())
                record = json.loads(exported.data)
                records.append(record)
                self.assertEqual(record["route"]["lca_settings"]["carbon_accounting"], config)
                self.assertEqual(record["C"]["carbon_accounting"], config)
                self.assertEqual(record["C"]["carbon_accounting_status"], "declared_not_characterized")
                self.assertTrue(record["C"]["carbon_accounting_version"])
            self.assertEqual(len({record["run_id"] for record in records}), 3)
            self.assertEqual(records[0]["B"]["physical_totals"], records[2]["B"]["physical_totals"])
            payload = carbonation_request(C0_AVOIDED)
            response = self.client.post("/api/v1/lca/calculate", json=payload)
            self.assertEqual(response.status_code, 200, response.get_json())
            result = response.get_json()
            item = self.create_material(payload)
            snapshot = item["snapshot"]
            self.assertEqual(result["lca"]["physical_co2_functional_unit_kg"], 3)
            self.assertEqual(snapshot["physical_co2_functional_unit_kg"], 1)
            for field in ("physical_co2_makeup_kg", "physical_co2_released_kg", "physical_co2_retained_kg"):
                self.assertAlmostEqual(result["lca"][field], 3 * snapshot[field])
            resolution = result["records"]["C"]["lcia_resolution"]
            self.assertEqual(resolution["functional_unit_kg"], 1)
            self.assertEqual(resolution["carbon_accounting"], C0_AVOIDED)
            # This is the data object used by the browser's JSON download.
            download = json.loads(json.dumps(dict(request=payload, response=result)))
            self.assertEqual(download["request"]["lca_settings"]["carbon_accounting"], C0_AVOIDED)
            self.assertEqual(download["response"]["lca"]["carbon_accounting"], C0_AVOIDED)

    def test_generic_policy_source_and_version_survive_every_public_record(self):
        with temporary_database(), synthetic_background():
            for source in ("C0", "C1", "C2"):
                with self.subTest(source=source):
                    payload = carbonation_request(SOURCE_AVOIDED, source=source)
                    saved = self.client.post("/api/v1/projects", json=payload)
                    self.assertEqual(saved.status_code, 201, saved.get_json())
                    project_id = saved.get_json()["id"]
                    opened = self.client.get(f"/api/v1/projects/{project_id}").get_json()
                    self.assertEqual(opened["pathway"]["lca_settings"]["carbon_accounting"], SOURCE_AVOIDED)
                    self.assertEqual(opened["pathway"]["lca_settings"]["co2_source"], source)
                    exported = self.client.post("/api/v1/calculate/export", json=payload)
                    self.assertEqual(exported.status_code, 200, exported.get_json())
                    record = json.loads(exported.data)
                    self.assertEqual(record["route"]["lca_settings"]["carbon_accounting"], SOURCE_AVOIDED)
                    self.assertEqual(record["route"]["lca_settings"]["co2_source"], source)
                    self.assertEqual(record["C"]["carbon_accounting"], SOURCE_AVOIDED)
                    version = record["C"]["carbon_accounting_version"]
                    self.assertEqual(version, "carbon-accounting-v2")

                    forged = carbonation_request(NO_CREDIT, source="C0")
                    response = self.client.post(f"/api/v1/scm-items/from-project/{project_id}", json=dict(
                        name="Saved generic source route", density_kg_m3=2500, pathway=forged))
                    self.assertEqual(response.status_code, 201, response.get_json())
                    item = response.get_json()
                    reopened = self.client.get(f"/api/v1/scm-items/{item['id']}").get_json()
                    self.assertEqual(reopened, item)
                    for material in (item, item["snapshot"]):
                        self.assertEqual(material["carbon_accounting"], SOURCE_AVOIDED)
                        self.assertEqual(material["carbon_accounting_version"], version)
                        self.assertEqual(material["co2_source"], source)
                    self.assertEqual(item["snapshot"]["pathway"]["lca_settings"]["carbon_accounting"], SOURCE_AVOIDED)
                    history = self.client.get("/api/v1/scm-history").get_json()
                    project = next(row for row in history["projects"] if row["id"] == project_id)
                    self.assertEqual(project["lca_settings"]["carbon_accounting"], SOURCE_AVOIDED)
                    self.assertEqual(project["lca_settings"]["co2_source"], source)
                    listed = next(row for row in history["materials"] if row["id"] == item["id"])
                    self.assertEqual(listed["carbon_accounting"], SOURCE_AVOIDED)
                    self.assertEqual(listed["carbon_accounting_version"], version)
                    self.assertEqual(listed["co2_source"], source)

                    calculation = self.client.post("/api/v1/lca/calculate", json=payload)
                    self.assertEqual(calculation.status_code, 200, calculation.get_json())
                    result = calculation.get_json()
                    self.assertEqual(result["lca"]["carbon_accounting"], SOURCE_AVOIDED)
                    self.assertEqual(result["lca"]["co2_source"], source)
                    self.assertEqual(result["lca"]["carbon_accounting_version"], version)
                    resolution = result["records"]["C"]["lcia_resolution"]
                    credit = next(row for row in resolution["carbon_accounting_terms"]
                                  if row["kind"] == "source_avoided_emission")
                    self.assertEqual(credit["carbon_accounting"], SOURCE_AVOIDED)
                    self.assertEqual(credit["carbon_accounting_version"], version)
                    self.assertEqual(credit["co2_source"], source)

                    recipe = self.client.post("/api/v1/recipes", json=recipe_request(item["id"]))
                    self.assertEqual(recipe.status_code, 201, recipe.get_json())
                    recipe = recipe.get_json()
                    self.assertEqual(self.client.get(f"/api/v1/recipes/{recipe['id']}").get_json(), recipe)
                    result = recipe["result"]
                    ingredient = next(row for row in result["ingredients"] if row["ingredient"] == "scm")
                    self.assertEqual(ingredient["source"]["carbon_accounting"], SOURCE_AVOIDED)
                    self.assertEqual(ingredient["source"]["carbon_accounting_version"], version)
                    self.assertEqual(ingredient["source"]["co2_source"], source)
                    self.assertEqual(ingredient["source"]["snapshot_hash"], item["snapshot_hash"])
                    self.assertEqual(result["scm_carbon_accounting"], SOURCE_AVOIDED)
                    self.assertEqual(result["scm_co2_source"], source)
                    listed = next(row for row in self.client.get("/api/v1/recipes").get_json()["items"]
                                  if row["id"] == recipe["id"])
                    self.assertEqual(listed["scm_carbon_accounting"], SOURCE_AVOIDED)
                    self.assertEqual(listed["scm_carbon_accounting_version"], version)
                    self.assertEqual(listed["scm_co2_source"], source)

    def test_generic_credit_rejects_missing_declarations_and_duplicate_credit(self):
        invalid = []
        for field in ("credit_owner", "counterfactual", "source_product_accounting", "supply_credit"):
            config = copy.deepcopy(SOURCE_AVOIDED)
            config.pop(field)
            invalid.append(config)
        invalid.extend((dict(SOURCE_AVOIDED, supply_credit="already_included"),
                        dict(SOURCE_AVOIDED, source_product_accounting="capture_credit_already_claimed")))
        with temporary_database(), synthetic_background():
            candidates = [(source, config) for source in ("C0", "C1", "C2") for config in invalid]
            candidates.append(("C9", SOURCE_AVOIDED))
            for source, config in candidates:
                with self.subTest(source=source, config=config):
                    payload = carbonation_request(config, source=source)
                    self.assertEqual(self.client.post("/api/v1/projects", json=payload).status_code, 400)
                    for endpoint in ("/api/v1/calculate/export", "/api/v1/lca/calculate"):
                        self.assertEqual(self.client.post(endpoint, json=payload).status_code, 422)
                    self.assertEqual(self.client.post("/api/v1/scm-items", json=dict(
                        name="Invalid generic credit", density_kg_m3=2500, pathway=payload)).status_code, 422)
            with db.get_connection() as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM pathways").fetchone()[0], 0)
                self.assertEqual(conn.execute("SELECT count(*) FROM scm_items").fetchone()[0], 0)

    def test_same_muv_across_sources_changes_only_the_supply_contribution(self):
        with temporary_database(), synthetic_background():
            calculated = []
            for source in ("C0", "C1", "C2"):
                response = self.client.post("/api/v1/lca/calculate", json=carbonation_request(SOURCE_AVOIDED, source=source))
                self.assertEqual(response.status_code, 200, response.get_json())
                result = response.get_json()
                calculated.append(result)
                lca = result["lca"]
                supply = next(row for row in lca["contributions"] if row["flow"] == "co2_makeup_kg")
                credit = next(row for row in lca["contributions"] if row["flow"] == "co2_source_avoided_emission_kg")
                self.assertAlmostEqual(credit["gwp"], -supply["amount"])
                self.assertEqual(lca["legacy_retention_credit_gwp_kg_co2e_kg"], 0)
                self.assertFalse(any(row["flow"] == "co2_stored_kg" for row in lca["contributions"]))
            reference = calculated[0]
            baseline = reference["lca"]
            self.assertEqual(len({result["lca"]["co2_supply_factor"] for result in calculated}), 3,
                             "The synthetic sources must have distinct supply factors")
            for result in calculated[1:]:
                lca = result["lca"]
                self.assertEqual(result["summary"]["totals"], reference["summary"]["totals"])
                for field in ("physical_co2_makeup_kg", "physical_co2_released_kg", "physical_co2_retained_kg"):
                    self.assertEqual(lca[field], baseline[field])
                self.assertEqual([row for row in lca["contributions"] if row["flow"] != "co2_makeup_kg"],
                                 [row for row in baseline["contributions"] if row["flow"] != "co2_makeup_kg"])
                makeup_per_kg = lca["physical_co2_makeup_kg"] / lca["functional_unit_kg"]
                self.assertAlmostEqual(lca["gwp_kg_co2e_kg"] - baseline["gwp_kg_co2e_kg"],
                                       makeup_per_kg * (lca["co2_supply_factor"] - baseline["co2_supply_factor"]))

    def test_generic_mode_does_not_upgrade_historical_c0_snapshot_or_hash(self):
        with temporary_database(), synthetic_background():
            old = self.create_material(carbonation_request(C0_AVOIDED))
            snapshot = copy.deepcopy(old["snapshot"])
            snapshot["carbon_accounting_version"] = "carbon-accounting-v1"
            raw = json.dumps(snapshot, sort_keys=True, ensure_ascii=False, allow_nan=False)
            digest = hashlib.sha256(raw.encode()).hexdigest()
            with db.get_connection() as conn:
                conn.execute("UPDATE scm_items SET snapshot_json=?,snapshot_hash=? WHERE id=?", (raw, digest, old["id"]))
            new = self.create_material(carbonation_request(SOURCE_AVOIDED))
            self.assertAlmostEqual(new["gwp_kg_co2e_kg"], old["gwp_kg_co2e_kg"])
            self.assertNotEqual(new["snapshot_hash"], digest)
            historical = self.client.get(f"/api/v1/scm-items/{old['id']}").get_json()
            self.assertEqual(historical["snapshot"], snapshot)
            self.assertEqual(historical["snapshot_hash"], digest)
            self.assertEqual(historical["carbon_accounting"], C0_AVOIDED)
            self.assertEqual(historical["carbon_accounting_version"], "carbon-accounting-v1")
            with db.get_connection() as conn:
                self.assertEqual(tuple(conn.execute("SELECT snapshot_json,snapshot_hash FROM scm_items WHERE id=?",
                                                    (old["id"],)).fetchone()), (raw, digest))


if __name__ == "__main__":
    unittest.main()

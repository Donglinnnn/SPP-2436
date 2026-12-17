"""Draft migration, immutable SCM snapshots and recipe boundary provenance."""
import copy
import hashlib
import json
import sqlite3
import unittest
from unittest.mock import patch

from boundary_helpers import (
    MATERIAL_STRING_FIELDS, characterization_rows, current_settings, grinding_request,
    synthetic_background, temporary_database,
)
from src import db
from src.application import create_app
from src.boundary import BOUNDARY_FIELDS
from src.recipes import background as bg, service


def recipe_request(item_id, *, delivery=False):
    return dict(name="Synthetic paste", specimen_class="paste", basis="per_m3",
                amounts=dict(cement=400, scm=100, water=200), scm_item_id=item_id,
                preparation_mode="none", scm_transport=dict(
                    enabled=delivery, distance_km=50, moisture_percent=0))


def old_snapshot():
    return dict(pathway=dict(lca_settings=current_settings()), gwp_kg_co2e_kg=.123,
                electricity_source=dict(unit="kilowatt hour"), heat_source=dict(unit="megajoule"),
                transport=[], method=bg.METHOD, boundary="Historical saved scope; no entry declaration.")


def v1_snapshot():
    """Frozen v1 shape: deliberately no material_form or v2 characterization data."""
    snapshot = old_snapshot()
    snapshot["boundary_record"] = dict(version="input-boundary-v1", declaration_complete=True,
        missing_fields=[], declared=dict(
            entry_state="Synthetic supplied powder.", pre_entry_processing="Earlier preparation excluded.",
            boundary_source="Explicit historical synthetic fixture."),
        computed=dict(stage="scm_lcia", processes=[dict(process_name="Grinding", process_order=1)],
            output=dict(reference_product="Synthetic SCM", functional_unit_kg=1, basis="dry_final_product"),
            feedstock_burdens=dict(rule="excluded waste burden", pre_entry_processing="not_automatically_inventoried"),
            transport=dict(feedstock_to_process=dict(enabled=False, status="excluded", distance_km=None),
                co2_supply=dict(source=None, status="not_needed", freight_scope="not_applicable"),
                scm_to_recipe=dict(status="outside_scm_stage"))),
        summary=["Historical synthetic boundary summary; retain unchanged."])
    return snapshot


class BoundaryPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.client = create_app().test_client()

    def create_material(self, pathway):
        response = self.client.post("/api/v1/scm-items", json=dict(
            name="Synthetic SCM", density_kg_m3=2500, pathway=pathway))
        self.assertEqual(response.status_code, 201, response.get_json())
        return response.get_json()

    def test_project_save_reopen_preserves_complete_declarations_and_allows_draft_blanks(self):
        with temporary_database(), synthetic_background():
            for complete in (False, True):
                payload = grinding_request()
                for field in MATERIAL_STRING_FIELDS:
                    if complete:
                        payload["material"][field] = "  " + payload["material"][field] + "  "
                    else:
                        payload["material"].pop(field)
                with self.subTest(complete=complete):
                    saved = self.client.post("/api/v1/projects", json=payload)
                    self.assertEqual(saved.status_code, 201, saved.get_json())
                    project_id = saved.get_json()["id"]
                    reopened = self.client.get(f"/api/v1/projects/{project_id}").get_json()
                    expected = {key: payload["material"].get(key, "").strip() for key in MATERIAL_STRING_FIELDS}
                    self.assertEqual({key: reopened["material"][key] for key in MATERIAL_STRING_FIELDS}, expected)
                    listing = self.client.get("/api/v1/projects").get_json()
                    listed = next(row for row in listing if row["id"] == project_id)
                    self.assertEqual({key: listed[key] for key in MATERIAL_STRING_FIELDS}, expected)
                    # The packaging endpoint must use saved input, ignoring a forged client pathway.
                    packaged = self.client.post(f"/api/v1/scm-items/from-project/{project_id}", json=dict(
                        name="From saved project", density_kg_m3=2500, pathway=grinding_request()))
                    self.assertEqual(packaged.status_code, 201 if complete else 422, packaged.get_json())
                    if complete:
                        item = packaged.get_json()
                        self.assertEqual(item["boundary_record"]["declared"], dict(expected, characterizations=[]))
                        self.assertEqual(item["source_project"]["id"], project_id)
                        self.assertEqual(item["boundary_record"]["computed"]["output"]["functional_unit_kg"], 1)
                    else:
                        self.assertIn("Material description is incomplete", packaged.get_data(as_text=True))

    def test_nonstring_draft_declarations_are_rejected_without_database_insert(self):
        with temporary_database():
            for field in MATERIAL_STRING_FIELDS:
                for value in (0, False, [], {}):
                    payload = grinding_request()
                    payload["material"][field] = value
                    with self.subTest(field=field, value=value):
                        response = self.client.post("/api/v1/projects", json=payload)
                        self.assertEqual(response.status_code, 400)
                        self.assertIn("must be a string", response.get_data(as_text=True))
            with db.get_connection() as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM pathways").fetchone()[0], 0)

    def test_unicode_units_and_multiple_characterizations_survive_save_reopen_and_packaging(self):
        with temporary_database(), synthetic_background():
            payload = grinding_request()
            payload["material"].update(material_form="Custom platelets / grade α",
                particle_size="D₅₀ ≈ 75 µm, < 80 μm", moisture_condition="Dried at 105 °C, H₂O < 0.1 wt%",
                entry_state="Synthetic material – sample α\nFor save and reload tests only.", characterizations=characterization_rows())
            expected = {key: payload["material"][key] for key in (*MATERIAL_STRING_FIELDS, "characterizations")}
            response = self.client.post("/api/v1/projects", json=payload)
            self.assertEqual(response.status_code, 201, response.get_json())
            project_id = response.get_json()["id"]
            reopened = self.client.get(f"/api/v1/projects/{project_id}").get_json()["material"]
            self.assertEqual({key: reopened[key] for key in expected}, expected)
            listed = self.client.get("/api/v1/projects").get_json()[0]
            self.assertEqual({key: listed[key] for key in expected}, expected)
            self.assertNotIn("characterizations_json", reopened)
            with db.get_connection() as conn:
                stored = conn.execute("SELECT characterizations_json FROM materials WHERE pathway_id=?", (project_id,)).fetchone()[0]
                self.assertEqual(json.loads(stored), characterization_rows())
            packed = self.client.post(f"/api/v1/scm-items/from-project/{project_id}", json=dict(
                name="Unicode material card", density_kg_m3=2500))
            self.assertEqual(packed.status_code, 201, packed.get_json())
            self.assertEqual(packed.get_json()["boundary_record"]["declared"], expected)
            self.assertEqual(self.client.get(f"/api/v1/projects/{project_id}").get_json()["material"], reopened)

    def test_partial_and_empty_characterization_draft_rows_are_preserved_until_completed(self):
        with temporary_database(), patch.object(bg, "catalogue") as catalogue:
            payload = grinding_request()
            payload["material"]["characterizations"] = [{}, dict(method=" XRD ", reference=" draft note ")]
            response = self.client.post("/api/v1/projects", json=payload)
            self.assertEqual(response.status_code, 201, response.get_json())
            project_id = response.get_json()["id"]
            expected = [dict(method="", result="", reference=""),
                        dict(method="XRD", result="", reference="draft note")]
            reopened = self.client.get(f"/api/v1/projects/{project_id}").get_json()["material"]
            self.assertEqual(reopened["characterizations"], expected)
            self.assertEqual(self.client.get("/api/v1/projects").get_json()[0]["characterizations"], expected)
            failed = self.client.post(f"/api/v1/scm-items/from-project/{project_id}", json=dict(
                name="Incomplete draft", density_kg_m3=2500))
            self.assertEqual(failed.status_code, 422)
            self.assertIn("Material description is incomplete", failed.get_data(as_text=True))
            catalogue.assert_not_called()

    def test_additive_migration_keeps_legacy_fields_blank_and_saved_snapshots_byte_identical(self):
        snapshot_raw = json.dumps(old_snapshot(), indent=1)
        snapshot_hash = hashlib.sha256(snapshot_raw.encode()).hexdigest()
        recipe_raw = json.dumps(dict(current_settings(), gwp_kg_co2e_m3=42, legacy_note="Unmodified history"), indent=1)
        with temporary_database(initialize=False) as directory:
            with db.get_connection() as conn:
                conn.executescript("""
                    CREATE TABLE pathways (id INTEGER PRIMARY KEY, product_type TEXT NOT NULL,
                        pathway_name TEXT NOT NULL, reference_product TEXT NOT NULL,
                        system_boundary TEXT, location TEXT, flow_chart_json TEXT NOT NULL,
                        functional_unit_kg REAL NOT NULL DEFAULT 1, lca_settings_json TEXT,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
                    CREATE TABLE materials (id INTEGER PRIMARY KEY, pathway_id INTEGER,
                        material_type TEXT, material_name TEXT, feedstock_burden_rule TEXT, note TEXT);
                    CREATE TABLE scm_items (id TEXT PRIMARY KEY, name TEXT, density_kg_m3 REAL,
                        snapshot_json TEXT, snapshot_hash TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
                    CREATE TABLE recipe_records (id TEXT PRIMARY KEY, name TEXT, payload_json TEXT,
                        result_json TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
                """)
                conn.execute("INSERT INTO pathways (id,product_type,pathway_name,reference_product,flow_chart_json,lca_settings_json) VALUES (1,'SCM','Old route','SCM','[]',?)",
                             (json.dumps(current_settings()),))
                conn.execute("INSERT INTO materials VALUES (1,1,'Waste','Old powder','excluded waste burden','Original note')")
                conn.execute("INSERT INTO scm_items (id,name,density_kg_m3,snapshot_json,snapshot_hash) VALUES ('old','Old SCM',2500,?,?)", (snapshot_raw, snapshot_hash))
                conn.execute("INSERT INTO recipe_records (id,name,payload_json,result_json) VALUES ('old-recipe','Old recipe','{}',?)", (recipe_raw,))
            db.init_db()
            db.init_db()  # Additive migration is idempotent.
            backup = directory / "scm_projects.before-entry-boundary.sqlite3"
            self.assertTrue(backup.exists())
            with sqlite3.connect(backup) as conn:
                self.assertFalse(set(MATERIAL_STRING_FIELDS) & {row[1] for row in conn.execute("PRAGMA table_info(materials)")})
            with db.get_connection() as conn:
                material = dict(conn.execute("SELECT * FROM materials WHERE id=1").fetchone())
                self.assertEqual({key: material[key] for key in MATERIAL_STRING_FIELDS}, dict.fromkeys(MATERIAL_STRING_FIELDS, ""))
                self.assertEqual(material["characterizations_json"], "[]")
                self.assertEqual(material["note"], "Original note")
                snapshot = conn.execute("SELECT snapshot_json,snapshot_hash FROM scm_items WHERE id='old'").fetchone()
                self.assertEqual(tuple(snapshot), (snapshot_raw, snapshot_hash))
                self.assertEqual(conn.execute("SELECT result_json FROM recipe_records WHERE id='old-recipe'").fetchone()[0], recipe_raw)
            with patch.object(bg, "catalogue") as catalogue, \
                    patch.object(service, "calculate_recipe") as calculate:
                reopened = self.client.get("/api/v1/projects/1").get_json()
                self.assertEqual({key: reopened["material"][key] for key in MATERIAL_STRING_FIELDS}, dict.fromkeys(MATERIAL_STRING_FIELDS, ""))
                self.assertEqual(reopened["material"]["characterizations"], [])
                item = self.client.get("/api/v1/scm-items/old").get_json()
                self.assertIsNone(item["boundary_record"])
                self.assertFalse(item["ready_for_recipe"])
                self.assertTrue(item["issues"])
                self.assertEqual(item["snapshot_hash"], snapshot_hash)
                self.assertNotIn("boundary_record", item["snapshot"])
                historical = self.client.get("/api/v1/recipes/old-recipe")
                self.assertEqual(historical.status_code, 200)
                self.assertEqual(historical.get_json()["result"], json.loads(recipe_raw))
                catalogue.assert_not_called()
                calculate.assert_not_called()
            with patch.object(bg, "catalogue") as catalogue:
                rejected = self.client.post("/api/v1/recipes/calculate", json=recipe_request("old"))
                self.assertEqual(rejected.status_code, 422)
                self.assertIn("create a new SCM snapshot", rejected.get_data(as_text=True))
                catalogue.assert_not_called()
            with db.get_connection() as conn:
                self.assertEqual(conn.execute("SELECT snapshot_json FROM scm_items WHERE id='old'").fetchone()[0], snapshot_raw)

    def test_v1_migration_opens_old_project_and_reuses_old_snapshot_without_upgrading_hash(self):
        legacy = v1_snapshot()
        legacy_fields = legacy["boundary_record"]["declared"]
        raw = json.dumps(legacy, ensure_ascii=False, indent=1)
        digest = hashlib.sha256(raw.encode()).hexdigest()
        with temporary_database(initialize=False) as directory:
            with db.get_connection() as conn:
                conn.executescript("""
                    CREATE TABLE pathways (id INTEGER PRIMARY KEY, product_type TEXT NOT NULL,
                        pathway_name TEXT NOT NULL, reference_product TEXT NOT NULL,
                        system_boundary TEXT, location TEXT, flow_chart_json TEXT NOT NULL,
                        functional_unit_kg REAL NOT NULL DEFAULT 1, lca_settings_json TEXT,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
                    CREATE TABLE materials (id INTEGER PRIMARY KEY, pathway_id INTEGER,
                        material_type TEXT, material_name TEXT, feedstock_burden_rule TEXT, note TEXT,
                        entry_state TEXT NOT NULL DEFAULT '', pre_entry_processing TEXT NOT NULL DEFAULT '',
                        boundary_source TEXT NOT NULL DEFAULT '');
                    CREATE TABLE scm_items (id TEXT PRIMARY KEY, name TEXT, density_kg_m3 REAL,
                        snapshot_json TEXT, snapshot_hash TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
                    CREATE TABLE process_instances (id INTEGER PRIMARY KEY, pathway_id INTEGER,
                        process_name TEXT, process_order INTEGER, is_active INTEGER);
                    CREATE TABLE parameter_values (id INTEGER PRIMARY KEY, process_instance_id INTEGER,
                        parameter_code TEXT, parameter_label TEXT, value TEXT, unit TEXT,
                        provenance TEXT, source_note TEXT);
                """)
                conn.execute("INSERT INTO pathways (id,product_type,pathway_name,reference_product,flow_chart_json,lca_settings_json) VALUES (1,'SCM','Old v1 route','Synthetic SCM','[]',?)",
                             (json.dumps(current_settings()),))
                conn.execute("INSERT INTO materials VALUES (1,1,'Waste','Old powder','excluded waste burden','Original note',?,?,?)",
                             tuple(legacy_fields[key] for key in ("entry_state", "pre_entry_processing", "boundary_source")))
                conn.execute("INSERT INTO scm_items (id,name,density_kg_m3,snapshot_json,snapshot_hash) VALUES ('v1','Old v1 SCM',2500,?,?)", (raw, digest))
                conn.execute("INSERT INTO process_instances VALUES (1,1,'Grinding',1,1)")
                for index, parameter in enumerate(grinding_request()["processes"][0]["parameters"], 1):
                    conn.execute("INSERT INTO parameter_values VALUES (?,1,?,'',?,'','','')",
                                 (index, parameter["parameter_code"], str(parameter["value"])))
            db.init_db()
            db.init_db()
            backup = directory / "scm_projects.before-material-description-v2.sqlite3"
            self.assertTrue(backup.exists())
            with sqlite3.connect(backup) as conn:
                old_columns = {row[1] for row in conn.execute("PRAGMA table_info(materials)")}
                self.assertIn("entry_state", old_columns)
                self.assertNotIn("material_form", old_columns)
                self.assertNotIn("characterizations_json", old_columns)
            with db.get_connection() as conn:
                row = dict(conn.execute("SELECT * FROM materials WHERE id=1").fetchone())
                self.assertEqual({key: row[key] for key in ("material_form", "particle_size", "moisture_condition")},
                                 dict(material_form="", particle_size="", moisture_condition=""))
                self.assertEqual(row["characterizations_json"], "[]")
                self.assertEqual({key: row[key] for key in legacy_fields}, legacy_fields)
                request = service.project_input(conn, 1)
            with patch.object(bg, "catalogue") as catalogue:
                reopened = self.client.get("/api/v1/projects/1")
                self.assertEqual(reopened.status_code, 200)
                self.assertEqual(reopened.get_json()["material"]["material_form"], "")
                self.assertEqual(reopened.get_json()["material"]["characterizations"], [])
                invalid = self.client.post("/api/v1/calculate", json=request)
                self.assertEqual(invalid.status_code, 422)
                self.assertIn("Material form", invalid.get_data(as_text=True))
                failed_save = self.client.post("/api/v1/scm-items/from-project/1", json=dict(
                    name="New item from unchanged v1 input", density_kg_m3=2500))
                self.assertEqual(failed_save.status_code, 422)
                catalogue.assert_not_called()
            # Filling the new form permits a new run while preserving both legacy fields.
            request["material"]["material_form"] = "powder"
            calculated = self.client.post("/api/v1/calculate", json=request)
            self.assertEqual(calculated.status_code, 200, calculated.get_json())
            new_boundary = calculated.get_json()["summary"]["boundary_record"]
            self.assertEqual(new_boundary["version"], "input-boundary-v2")
            self.assertEqual({key: new_boundary["declared"][key] for key in legacy_fields}, legacy_fields)
            saved_input = self.client.post("/api/v1/projects", json=request)
            self.assertEqual(saved_input.status_code, 201, saved_input.get_json())
            new_id = saved_input.get_json()["id"]
            new_material = self.client.get(f"/api/v1/projects/{new_id}").get_json()["material"]
            self.assertEqual({key: new_material[key] for key in legacy_fields}, legacy_fields)
            self.assertEqual(self.client.get("/api/v1/projects/1").get_json()["material"]["material_form"], "")
            with synthetic_background():
                old_item = self.client.get("/api/v1/scm-items/v1").get_json()
                self.assertTrue(old_item["ready_for_recipe"])
                self.assertEqual(old_item["snapshot"], legacy)
                self.assertEqual(old_item["snapshot_hash"], digest)
                self.assertNotIn("material_form", old_item["boundary_record"]["declared"])
                recipe = self.client.post("/api/v1/recipes", json=recipe_request("v1"))
                self.assertEqual(recipe.status_code, 201, recipe.get_json())
                result = recipe.get_json()["result"]
                self.assertEqual(result["scm_boundary_record"], legacy["boundary_record"])
                source = next(row["source"] for row in result["ingredients"] if row["ingredient"] == "scm")
                self.assertEqual(source["snapshot_hash"], digest)
                self.assertEqual(source["boundary_record"], legacy["boundary_record"])
            with db.get_connection() as conn:
                self.assertEqual(tuple(conn.execute("SELECT snapshot_json,snapshot_hash FROM scm_items WHERE id='v1'").fetchone()), (raw, digest))

    def test_description_edit_creates_new_hash_and_never_mutates_previous_snapshot(self):
        with temporary_database(), synthetic_background():
            pathway = grinding_request()
            first = self.create_material(pathway)
            with db.get_connection() as conn:
                original_raw = conn.execute("SELECT snapshot_json FROM scm_items WHERE id=?", (first["id"],)).fetchone()[0]
            for field, value in (("material_form", "Synthetic flakes / grade γ"),
                                 ("characterizations", characterization_rows()),
                                 ("boundary_source", "Revised explicit synthetic test assumption.")):
                edited = copy.deepcopy(pathway)
                edited["material"][field] = value
                with self.subTest(field=field):
                    second = self.create_material(edited)
                    self.assertNotEqual(first["id"], second["id"])
                    self.assertNotEqual(first["snapshot_hash"], second["snapshot_hash"])
                    self.assertEqual(first["gwp_kg_co2e_kg"], second["gwp_kg_co2e_kg"])
                    self.assertEqual(first["snapshot"]["energy"], second["snapshot"]["energy"])
                    self.assertEqual(first["snapshot"]["contributions"], second["snapshot"]["contributions"])
                    for item in (first, second):
                        self.assertTrue(item["ready_for_recipe"])
                        self.assertEqual(item["boundary_record"], item["snapshot"]["boundary_record"])
                        raw = service.encoded(item["snapshot"])
                        self.assertEqual(hashlib.sha256(raw.encode()).hexdigest(), item["snapshot_hash"])
                        self.assertEqual(item["boundary_record"]["computed"]["output"]["functional_unit_kg"], 1)
                    reopened = self.client.get(f"/api/v1/scm-items/{first['id']}").get_json()
                    self.assertEqual(reopened, first)
                    with db.get_connection() as conn:
                        self.assertEqual(conn.execute("SELECT snapshot_json FROM scm_items WHERE id=?", (first["id"],)).fetchone()[0], original_raw)

    def test_formal_reuse_checks_declared_fields_even_when_complete_flag_is_true(self):
        with temporary_database(), synthetic_background():
            item = self.create_material(grinding_request())
            for field in MATERIAL_STRING_FIELDS:
                for value in (("", 7) if field == "material_form" else (7,)):
                    snapshot = copy.deepcopy(item["snapshot"])
                    snapshot["boundary_record"]["declared"][field] = value
                    self.assertTrue(snapshot["boundary_record"]["declaration_complete"])
                    raw = service.encoded(snapshot)
                    digest = hashlib.sha256(raw.encode()).hexdigest()
                    with db.get_connection() as conn:
                        conn.execute("INSERT OR REPLACE INTO scm_items (id,name,density_kg_m3,snapshot_json,snapshot_hash) VALUES ('incomplete','Incomplete fixture',2500,?,?)", (raw, digest))
                    with self.subTest(field=field, value=value), patch.object(bg, "catalogue") as catalogue:
                        read = self.client.get("/api/v1/scm-items/incomplete").get_json()
                        self.assertFalse(read["ready_for_recipe"])
                        self.assertEqual(read["snapshot_hash"], digest)
                        response = self.client.post("/api/v1/recipes/calculate", json=recipe_request("incomplete"))
                        self.assertEqual(response.status_code, 422)
                        self.assertIn("create a new SCM snapshot", response.get_data(as_text=True))
                        catalogue.assert_not_called()

    def test_recipe_save_reopen_keeps_scm_boundary_hash_and_separate_delivery_scope(self):
        with temporary_database(), synthetic_background():
            for inbound in (False, True):
                pathway = grinding_request()
                pathway["lca_settings"]["transport"] = dict(waste_to_process=dict(
                    enabled=inbound, distance_km=25, moisture_percent=0))
                item = self.create_material(pathway)
                results = []
                for delivery in (False, True):
                    with self.subTest(inbound=inbound, delivery=delivery):
                        response = self.client.post("/api/v1/recipes", json=recipe_request(item["id"], delivery=delivery))
                        self.assertEqual(response.status_code, 201, response.get_json())
                        saved = response.get_json()
                        reopened = self.client.get(f"/api/v1/recipes/{saved['id']}").get_json()
                        self.assertEqual(reopened, saved)
                        result = saved["result"]
                        results.append(result)
                        self.assertEqual(result["scm_boundary_record"], item["boundary_record"])
                        row = next(row for row in result["ingredients"] if row["ingredient"] == "scm")
                        self.assertEqual(row["source"]["snapshot_hash"], item["snapshot_hash"])
                        self.assertEqual(row["source"]["boundary_record"], item["boundary_record"])
                        self.assertEqual(row["source"]["transport"], item["snapshot"]["transport"])
                        self.assertEqual(row["source"]["recipe_delivery_included"], delivery)
                        self.assertEqual(result["scm_transport"]["included"], delivery)
                        scope = result["scm_boundary_record"]["computed"]["transport"]
                        self.assertEqual(scope["feedstock_to_process"]["status"], "included" if inbound else "excluded")
                        self.assertEqual(scope["scm_to_recipe"]["status"], "outside_scm_stage")
                        self.assertEqual(row["gwp_kg_co2e_m3"], 100 * item["gwp_kg_co2e_kg"])
                self.assertAlmostEqual(results[1]["gwp_kg_co2e_m3"] - results[0]["gwp_kg_co2e_m3"],
                                       100 / 1000 * 50 * .5)
                self.assertEqual(self.client.get(f"/api/v1/scm-items/{item['id']}").get_json(), item)


if __name__ == "__main__":
    unittest.main()

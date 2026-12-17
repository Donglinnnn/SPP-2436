"""Boundary declarations constrain formal runs without generating inventory."""
import copy
import csv
import io
import json
import unittest
from unittest.mock import patch

from boundary_helpers import (
    MATERIAL_STRING_FIELDS, characterization_rows, grinding_request,
    synthetic_background, temporary_database,
)
from src.application import create_app
from src.boundary import BOUNDARY_FIELDS, BOUNDARY_VERSION, build_boundary_record
from src.calculation.engine import run_calculation
from src.calculation.recording import export_record_csv, export_record_json
from src.recipes import background as bg
from src.recipes.calculation import calculate_scm_lca


class BoundaryContractTests(unittest.TestCase):
    def setUp(self):
        self.client = create_app().test_client()

    def test_formal_endpoints_reject_each_missing_or_blank_declaration_before_background(self):
        with temporary_database(), patch.object(bg, "catalogue") as catalogue:
            for field in ("material_form",):
                for missing in (True, False):
                    payload = grinding_request()
                    if missing:
                        payload["material"].pop(field)
                    else:
                        payload["material"][field] = " \n\t "
                    result = run_calculation(payload)
                    self.assertFalse(result.ok)
                    self.assertIn("Material description is incomplete", " ".join(result.errors))
                    for endpoint in ("calculate", "calculate/export", "lca/calculate", "scm-items"):
                        body = (dict(name="Missing boundary", density_kg_m3=2500, pathway=payload)
                                if endpoint == "scm-items" else payload)
                        with self.subTest(field=field, missing=missing, endpoint=endpoint):
                            response = self.client.post("/api/v1/" + endpoint, json=body)
                            self.assertEqual(response.status_code, 422, response.get_json())
                            self.assertIn("Material description is incomplete", response.get_data(as_text=True))
            catalogue.assert_not_called()

    def test_draft_preview_accepts_empty_fields_but_rejects_nonstring_values(self):
        payload = grinding_request()
        for field in BOUNDARY_FIELDS:
            payload["material"].pop(field, None)
        for prefix in ("/api", "/api/v1"):
            response = self.client.post(prefix + "/boundary-preview", json=payload)
            self.assertEqual(response.status_code, 200)
            record = response.get_json()["boundary_record"]
            self.assertFalse(record["declaration_complete"])
            self.assertEqual(record["missing_fields"], ["material_form"])
            self.assertEqual(record["declared"], dict(dict.fromkeys(MATERIAL_STRING_FIELDS, ""), characterizations=[]))
        for field in MATERIAL_STRING_FIELDS:
            for value in (0, False, [], {}):
                invalid = copy.deepcopy(payload)
                invalid["material"][field] = value
                with self.subTest(field=field, value=value):
                    response = self.client.post("/api/v1/boundary-preview", json=invalid)
                    self.assertEqual(response.status_code, 400)
                    self.assertIn("must be a string", response.get_data(as_text=True))
                    self.assertFalse(run_calculation(invalid).ok)

    def test_only_material_form_is_required_and_custom_form_is_supported(self):
        payload = grinding_request()
        payload["material"] = dict(material_name="Synthetic feed", material_form="Custom platelets / grade α")
        result = run_calculation(payload)
        self.assertTrue(result.ok, result.errors)
        record = result.summary["boundary_record"]
        self.assertEqual(record["version"], "input-boundary-v2")
        self.assertTrue(record["declaration_complete"])
        self.assertEqual(record["missing_fields"], [])
        expected = dict.fromkeys(MATERIAL_STRING_FIELDS, "")
        expected.update(material_form="Custom platelets / grade α", characterizations=[])
        self.assertEqual(record["declared"], expected)
        self.assertEqual({key for key, field in BOUNDARY_FIELDS.items() if field["required"]}, {"material_form"})

    def test_characterization_rows_are_optional_but_added_rows_need_method_and_result(self):
        payload = grinding_request()
        for rows in ([], characterization_rows(), [dict(method="TGA", result="Synthetic loss 5 wt%")]):
            payload["material"]["characterizations"] = rows
            result = run_calculation(payload)
            self.assertTrue(result.ok, result.errors)
            self.assertEqual(len(result.summary["boundary_record"]["declared"]["characterizations"]), len(rows))
            if rows:
                self.assertEqual(result.summary["boundary_record"]["declared"]["characterizations"][-1]["reference"], "")
        # A draft row is retained even before both required cells have been filled.
        payload["material"]["characterizations"] = [{}, dict(method=" TGA "), dict(result=" 5 wt% ")]
        response = self.client.post("/api/v1/boundary-preview", json=payload)
        self.assertEqual(response.status_code, 200)
        record = response.get_json()["boundary_record"]
        self.assertFalse(record["declaration_complete"])
        self.assertTrue(record["missing_fields"])
        self.assertEqual(record["declared"]["characterizations"], [
            dict(method="", result="", reference=""), dict(method="TGA", result="", reference=""),
            dict(method="", result="5 wt%", reference="")])
        with temporary_database(), patch.object(bg, "catalogue") as catalogue:
            for endpoint in ("calculate", "calculate/export", "lca/calculate", "scm-items"):
                body = (dict(name="Partial row", density_kg_m3=2500, pathway=payload)
                        if endpoint == "scm-items" else payload)
                with self.subTest(endpoint=endpoint):
                    response = self.client.post("/api/v1/" + endpoint, json=body)
                    self.assertEqual(response.status_code, 422, response.get_json())
            catalogue.assert_not_called()

    def test_characterization_collection_rows_and_cells_reject_invalid_types(self):
        invalid_rows = [None, "TGA", 0, False, {}, [None], ["TGA"], [[]], [0], [False],
                        [dict(method="TGA", result="Synthetic result", unsupported="would be lost")]]
        invalid_rows.extend([dict(method="TGA", result="Synthetic result", **{field: value})]
                            for field in ("reference",) for value in (None, 0, False, [], {}))
        for field in ("method", "result"):
            for value in (None, 0, False, [], {}):
                row = dict(method="TGA", result="Synthetic result", reference="")
                row[field] = value
                invalid_rows.append([row])
        with temporary_database():
            for rows in invalid_rows:
                payload = grinding_request()
                payload["material"]["characterizations"] = rows
                with self.subTest(rows=rows):
                    self.assertFalse(run_calculation(payload).ok)
                    self.assertEqual(self.client.post("/api/v1/boundary-preview", json=payload).status_code, 400)
                    self.assertEqual(self.client.post("/api/v1/projects", json=payload).status_code, 400)

    def test_record_uses_executed_process_order_and_dry_output_not_descriptive_flow_chart(self):
        payload = grinding_request()
        payload["processes"][0]["process_order"] = 2
        payload["processes"].append(dict(process_name="Crushing", process_order=1))
        payload["flow_chart"] = ["Drying", "Blending"]
        original = copy.deepcopy(payload)
        result = run_calculation(payload)
        self.assertTrue(result.ok, result.errors)
        record = result.summary["boundary_record"]
        self.assertEqual(payload, original)
        self.assertEqual(record["version"], BOUNDARY_VERSION)
        self.assertEqual(record["declared"], {key: payload["material"][key] for key in BOUNDARY_FIELDS})
        self.assertEqual(record["computed"]["processes"], [
            dict(process_name="Crushing", process_order=1),
            dict(process_name="Grinding", process_order=2)])
        self.assertEqual(record["computed"]["output"], dict(reference_product="Synthetic SCM",
            functional_unit_kg=3, basis="dry_final_product"))
        self.assertEqual(record["computed"]["feedstock_burdens"], dict(
            rule="excluded waste burden", pre_entry_processing="not_automatically_inventoried"))
        self.assertEqual(result.records["boundary_record"], record)
        self.assertEqual(result.records["route"]["boundary_record"], record)

    def test_unimplemented_step_is_not_claimed_as_calculated_in_partial_record(self):
        payload = grinding_request()
        payload["processes"].append(dict(process_name="Drying", process_order=2))
        result = run_calculation(payload)
        self.assertFalse(result.ok)
        self.assertEqual(result.summary["boundary_record"]["computed"]["processes"],
                         [dict(process_name="Grinding", process_order=1)])

    def test_metadata_only_edit_changes_run_id_without_changing_foreground_or_gwp(self):
        payload = grinding_request()
        with synthetic_background():
            first = calculate_scm_lca(payload)
            for field, value in (
                ("material_form", "Synthetic granules / grade β"),
                ("particle_size", "D₅₀ ≈ 75 µm, < 80 μm"),
                ("moisture_condition", "Synthetic wet cake; 12 wt% H₂O"),
                ("entry_state", "Supplied powder at the declared process inlet."),
                ("pre_entry_processing", "Prior milling excluded by the explicit test assumption."),
                ("characterizations", characterization_rows()),
            ):
                edited = copy.deepcopy(payload)
                edited["material"][field] = value
                with self.subTest(field=field):
                    second = calculate_scm_lca(edited)
                    self.assertTrue(first["ok"] and second["ok"])
                    self.assertNotEqual(first["records"]["run_id"], second["records"]["run_id"])
                    self.assertNotEqual(first["boundary_record"]["declared"], second["boundary_record"]["declared"])
                    self.assertEqual(first["items"], second["items"])
                    for key in ("totals", "allocated_totals", "initial_feed_required_kg"):
                        self.assertEqual(first["summary"][key], second["summary"][key])
                    for key in ("gwp_kg_co2e", "gwp_kg_co2e_kg", "contributions", "energy"):
                        self.assertEqual(first["lca"][key], second["lca"][key])
        # A declaration cannot silently change the existing cut-off allocation policy.
        edited["material"]["feedstock_burden_rule"] = "allocate upstream milling"
        self.assertFalse(run_calculation(edited).ok)

    def test_json_and_every_csv_table_retain_complete_boundary_record(self):
        payload = grinding_request()
        payload["material"]["characterizations"] = characterization_rows()
        with synthetic_background():
            result = calculate_scm_lca(payload)
        record = result["records"]
        boundary = result["summary"]["boundary_record"]
        self.assertEqual(json.loads(export_record_json(record))["boundary_record"], boundary)
        for table in ("inputs", "A", "B", "C", "providers"):
            rows = list(csv.DictReader(io.StringIO(export_record_csv(record, table))))
            self.assertTrue(rows, table)
            for row in rows:
                self.assertEqual(json.loads(row["boundary_record"]), boundary)
                self.assertEqual(row["run_id"], record["run_id"])
        self.assertEqual(boundary["computed"]["output"]["functional_unit_kg"], 3)
        self.assertEqual(result["lca"]["boundary_record"]["computed"]["output"]["functional_unit_kg"], 3)

    def test_inbound_transport_is_only_included_after_characterization_and_accepts_form_distance(self):
        payload = grinding_request()
        payload["lca_settings"]["transport"] = dict(waste_to_process=dict(
            enabled=True, distance_km="25", moisture_percent=0))
        preview = build_boundary_record(payload)
        foreground = run_calculation(payload)
        self.assertTrue(foreground.ok, foreground.errors)
        for record, status in ((preview, "configured"),
                               (foreground.summary["boundary_record"], "awaiting_lcia")):
            leg = record["computed"]["transport"]["feedstock_to_process"]
            self.assertEqual(leg["status"], status)
            self.assertEqual(leg["distance_km"], 25)
            self.assertFalse(any("is included" in line for line in record["summary"]))
        with synthetic_background():
            actual = calculate_scm_lca(payload)
        transport = actual["boundary_record"]["computed"]["transport"]
        self.assertEqual(transport["feedstock_to_process"], dict(enabled=True, status="included", distance_km=25))
        self.assertEqual(transport["co2_supply"]["status"], "not_needed")
        self.assertEqual(transport["scm_to_recipe"]["status"], "outside_scm_stage")

    def test_co2_source_freight_is_separate_from_inbound_waste_and_scm_delivery(self):
        payload = grinding_request()
        payload["processes"] = [dict(process_name="Carbonation", process_order=1, parameters=[
            dict(parameter_code=key, value=value) for key, value in (
                ("carbonation_model", "general_operating_v2"), ("co2_uptake_kg", .1),
                ("t_reaction_h", 2),
                ("condition_inputs", dict(water_mode="dry", gas_mode="none")))])]
        for source, freight in (("C0", "explicit_common_freight"),
                                ("C1", "explicit_common_freight"),
                                ("C2", "provider_inventory_only")):
            payload["lca_settings"]["co2_source"] = source
            with self.subTest(source=source), synthetic_background():
                preview = build_boundary_record(payload)["computed"]["transport"]["co2_supply"]
                self.assertEqual(preview["freight_scope"], freight)
                actual = calculate_scm_lca(payload)
            self.assertTrue(actual["ok"], actual.get("errors"))
            scope = actual["boundary_record"]["computed"]["transport"]
            self.assertEqual(scope["co2_supply"], dict(source=source, status="included", freight_scope=freight))
            self.assertEqual(scope["feedstock_to_process"]["status"], "excluded")
            self.assertEqual(scope["scm_to_recipe"]["status"], "outside_scm_stage")
            self.assertEqual(actual["lca"]["transport"], [])


if __name__ == "__main__":
    unittest.main()

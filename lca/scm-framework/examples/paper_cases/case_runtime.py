"""Paper-model execution and exact-background linking for the case collection."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import math
from decimal import Decimal, ROUND_DOWN
from pathlib import Path
import sys


def require(condition, message):
    if not condition:
        raise ValueError(message)


def value(record):
    return record["value"] if isinstance(record, dict) and "value" in record else record


def calculate_paper_model(case, directory):
    """Run the bundled, hash-verified paper equations from explicit input values."""
    spec = case["paper_model"]
    require(spec["kind"] == "carbonation", "Unsupported paper model")
    relative = Path(spec["model_file"])
    require(not relative.is_absolute() and ".." not in relative.parts, "Invalid paper-model path")
    model_path = (directory / relative).resolve()
    require(model_path.is_relative_to(directory), "Paper model escapes case directory")
    manifest_path = directory / spec.get("manifest", "paper_model_manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    digest = hashlib.sha256(model_path.read_bytes()).hexdigest()
    require(manifest["files"][relative.as_posix()] == digest, "Paper-model source hash mismatch")
    if "sha256" in spec:
        require(spec["sha256"] == digest, "Case paper-model hash mismatch")
    module_spec = importlib.util.spec_from_file_location("frozen_paper_carbonation", model_path)
    module = importlib.util.module_from_spec(module_spec)
    sys.modules[module_spec.name] = module
    module_spec.loader.exec_module(module)
    material = {key: value(record) for key, record in spec["material"].items()}
    process = {key: value(record) for key, record in spec["process"].items()}
    route = {key: value(record) for key, record in spec["route"].items()}
    model = module.GeneralCarbonationProcess(
        material=module.CarbonationMaterialSettings(**material),
        process=module.CarbonationProcessSettings(**process),
        route=module.CarbonationRouteSettings(**route))
    inventory = model.inventory_per_kg_dry_input()
    product = inventory["product_mass_kg"]
    require(math.isfinite(product) and product > 0, "Invalid dry-product mass")
    electric_keys = ("mixing_kwh", "pressurization_kwh", "gas_circulation_kwh",
                     "clarifier_kwh", "centrifuge_kwh", "filtration_kwh")
    coefficient = value(spec["infrastructure"]["carbonation_factory_unit_per_kg_product_h"])
    totals = {
        "electricity_kwh": math.fsum(inventory[key] for key in electric_keys) / product,
        "heat_MJ": (inventory["heating_kwh"] + inventory["drying_kwh"]) * 3.6 / product,
        "water_input_kg": inventory["freshwater_makeup_kg"] / product,
        "wastewater_treatment_m3": inventory["wastewater_kg"] / (1000 * product),
        "co2_makeup_kg": inventory["co2_makeup_kg"] / product,
        "co2_emitted_kg": inventory["co2_lost_kg"] / product,
        "co2_stored_kg": inventory["co2_uptake_effective_kg"] / product,
        "carbonation_factory_unit": coefficient * process["t_reaction_h"],
    }
    units = {key: ("kWh" if key == "electricity_kwh" else "MJ" if key == "heat_MJ"
                  else "m³" if key == "wastewater_treatment_m3"
                  else "unit" if key == "carbonation_factory_unit" else "kg") for key in totals}
    require(all(math.isfinite(v) and v >= 0 for v in totals.values()), "Invalid generated exchange")
    summary = {"status": "complete", "calculation_kind": "foreground_inventory",
               "basis": "requested_final_dry_product", "functional_unit_kg": 1,
               "initial_feed_required_kg": 1 / product, "allocated_totals": totals,
               "steps": [{"process_name": "Carbonation", "process_order": 1,
                          "required_input_kg": 1 / product, "required_output_kg": 1,
                          "allocated_contributions": totals}], "lcia_status": "not_calculated"}
    response = {"ok": True, "errors": [], "warnings": [], "items": [], "summary": summary,
                "records": {"model": relative.as_posix(), "model_sha256": digest,
                            "inputs": {"material": material, "process": process, "route": route},
                            "intermediates_per_kg_dry_feed": inventory,
                            "C": {"exchanges": [{"flow_key": key, "amount": amount, "unit": units[key]}
                                                  for key, amount in totals.items()]}}}
    return response, inventory


def cdw_grinding_intermediates(case):
    """Reconstruct the size intervals and the SI S1.1 reference calibration."""
    grinding = next(p for p in case["request"]["processes"] if p["process_name"] == "Grinding")
    params = {p["parameter_code"]: p["value"] for p in grinding["parameters"]}
    source = {k: value(v) for k, v in case["source_inputs"].items()}
    transition, wi = params["transition_um"], params["Wi_value"]
    require(params["grinding_model"] == "hybrid" and params["fine_n"] == 2
            and transition > 0 and wi > 0, "Invalid Bond–Rittinger calibration")
    if case["case_id"] == "CDW-MA":
        feed = source["screen_cut_mm"] * 1000
        product = source["product_curve_P80_um"]
        require(0 < product < transition < feed,
                "CDW-MA requires both Bond and Rittinger grinding intervals")
    else:
        z = source["normal_quantiles"]
        def size80(stage):
            sizes = source["grinding_psd"][stage]
            d50, d90 = sizes["d50_um"], sizes["d90_um"]
            require(0 < d50 < d90 and 0 < z["z80"] < z["z90"], "Invalid size distribution")
            return math.exp(math.log(d50) + z["z80"] / z["z90"] * (math.log(d90) - math.log(d50)))
        feed, product = size80("before_milling"), size80("after_5h_milling")
        require(0 < product < feed <= transition, "CDWP uses the fine-grinding interval only")
    require(math.isclose(feed, params["F80_um"], rel_tol=1e-10)
            and math.isclose(product, params["P80_um"], rel_tol=1e-10),
            "Grinding parameters differ from the source particle sizes")
    coefficient = 5 * wi * math.sqrt(transition)
    require(math.isclose(coefficient, params["fine_K"], rel_tol=1e-10),
            "fine_K differs from the slope-matched coefficient in SI S1.1")
    fine_in = min(feed, transition)
    bond = 10 * wi * (1 / math.sqrt(fine_in) - 1 / math.sqrt(feed))
    fine = coefficient * (1 / product - 1 / fine_in)
    scale = params["material_factor"] * params["auxiliaries_factor"] / 1000
    return {"F80_um": feed, "P80_um": product, "fine_K": coefficient,
            "bond_raw_kwh_per_t": bond, "fine_raw_kwh_per_t": fine,
            "bond_with_aux_kwh_per_kg": bond * scale, "fine_with_aux_kwh_per_kg": fine * scale}


def model_intermediates(case, response):
    """Read generated intermediates; expected values never supply calculations."""
    if "paper_model" in case:
        return response["records"]["intermediates_per_kg_dry_feed"]
    if case["case_id"] == "BOFS-DRY":
        process = next(p for p in case["request"]["processes"] if p["process_name"] == "Carbonation")
        params = {p["parameter_code"]: p["value"] for p in process["parameters"]}
        conditions = params["condition_inputs"]
        background = conditions["background_overrides"]
        product = 1 + params["co2_uptake_kg"]
        volume = conditions["chamber_volume_m3"]
        batch = volume * background["chamber_loading_kg_per_m3"]
        energy = volume * background["chamber_control_kwh_per_m3_h"] * params["t_reaction_h"]
        return {"product_mass_per_kg_dry_feed": product,
                "chamber_batch_kg_dry_feed": batch,
                "chamber_batch_kg_dry_product": batch * product,
                "chamber_electricity_kwh_per_batch": energy,
                "chamber_electricity_kwh_per_kg_dry_feed": energy / batch,
                "co2_makeup_per_kg_dry_feed": params["co2_uptake_kg"] / (1 - background["co2_loss_fraction"]),
                "carbonation_factory_unit_per_kg_dry_product": background["carbonation_factory_unit_per_kg_product_h"] * params["t_reaction_h"]}
    result = {}
    def collect(node):
        if isinstance(node, dict):
            for key, item in node.items():
                if isinstance(item, (int, float)) and not isinstance(item, bool):
                    result.setdefault(key, item)
                else:
                    collect(item)
    for item in response["items"]:
        if item["process_name"] == "Thermal activation":
            collect(item["metadata"]["details"])
    if case["case_id"] in ("CDW-MA", "CDWP-T600", "CDWP-T700", "CDWP-T800"):
        result.update(cdw_grinding_intermediates(case))
    return result


def check_carbon_balance(case, response):
    """Keep external supply, retention and release distinct on the dry product basis."""
    config = case["background"]
    policy = config.get("carbon_accounting")
    if "co2_supply" not in config:
        require(policy is None, "A CO2 credit requires a supply inventory")
        return
    require(policy == dict(mode="source_avoided_once", credit_owner="this_route",
                           counterfactual="source_release_without_capture",
                           source_product_accounting="reference_emissions_unchanged",
                           supply_credit="not_included"), "Expected the paper's single source credit")
    supply = config["co2_supply"]
    emissions = {r["flow"]: r for r in config["foreground_biosphere"]}
    require(supply["basis_flow"] == "co2_makeup_kg"
            and set(emissions) == {"co2_emitted_kg", "co2_source_credit"}
            and emissions["co2_source_credit"]["basis_flow"] == supply["basis_flow"]
            and emissions["co2_source_credit"]["amount_multiplier"] == -1
            and emissions["co2_emitted_kg"]["amount_multiplier"] == 1
            and "basis_flow" not in emissions["co2_emitted_kg"]
            and "co2_stored_kg" in config["excluded_from_characterization"],
            "Expected +V for release and -M at the source, with retention recorded separately")
    totals = response["summary"]["allocated_totals"]
    m, u, v = (totals[k] for k in ("co2_makeup_kg", "co2_stored_kg", "co2_emitted_kg"))
    require(min(m, u, v) >= 0 and math.isclose(m, u + v, rel_tol=1e-10, abs_tol=1e-14),
            "External CO2 supply must equal retention plus release")


def figure4_contributions(case, response, derived, lcia, checks, assert_close):
    """Group freshly characterized flows by paper operation, per kg dry product."""
    flows = lcia["flow_contributions"]
    code = case["case_id"]

    def impact(key):
        # Includes the signed demand for wastewater treatment and the source credit.
        return flows[key]["gwp_kg_co2e"]

    # The paper factor already includes any case-specific precision convention.
    electricity = flows["electricity_kwh"]["paper_factor"]
    if code == "CDW-MA":
        screening, = (step for step in response["summary"]["steps"] if step["process_name"] == "Screening")
        screen_kwh = screening["allocated_contributions"]["electricity_kwh"]
        local = {
            "screening": screen_kwh * electricity + impact("heavy_machine_kg"),
            "bond": derived["bond_with_aux_kwh_per_kg"] * electricity,
            "fine": derived["fine_with_aux_kwh_per_kg"] * electricity,
            "equipment": impact("grinding_machine_kg"),
        }
        other = {}
    elif code in ("RC-T650", "CDWP-T600", "CDWP-T700", "CDWP-T800"):
        # Thermal intermediates are kJ/kg dry product. The supplier delivers MJ.
        heat = flows["heat_kwh"]["paper_factor"]
        grinding = "bond" if code == "RC-T650" else "fine"
        local = {
            grinding: impact("electricity_kwh"),
            "heat_up": derived["Q_heatup_adjusted_kJ_per_kg_product"] / 1000 * heat,
            "holding": derived["Q_hold_loss_kJ_per_kg_product"] / 1000 * heat,
            "equipment": impact("grinding_machine_kg") + impact("thermal_factory_unit"),
        }
        other = {"process_co2": impact("co2_emitted_kg")}
        if code == "RC-T650":
            local["crushing"] = impact("water_input_kg") + impact("diesel_burned_mj")
    elif code in ("BOFS-AQU", "BOFS-DRY", "CSS-PWC"):
        local = {
            "equipment": impact("carbonation_factory_unit"),
            "co2_supply": impact("co2_makeup_kg"),
        }
        other = {
            "unrecovered_co2": impact("co2_emitted_kg"),
            "co2_source_credit": impact("co2_source_credit"),
        }
        if code == "BOFS-DRY":
            local["gas_handling"] = impact("electricity_kwh")
        else:
            # Wet-route energy is in kWh per kg dry feed. Product mass includes uptake.
            product = derived["product_mass_kg"]
            heat = flows["heat_MJ"]["paper_factor"]
            separation = math.fsum(derived[k] for k in ("clarifier_kwh", "centrifuge_kwh", "filtration_kwh"))
            local.update(freshwater=impact("water_input_kg"), wastewater=impact("wastewater_treatment_m3"),
                         mixing=derived["mixing_kwh"] / product * electricity,
                         separation=separation / product * electricity,
                         drying=derived["drying_kwh"] / product * 3.6 * heat)
            if code == "BOFS-AQU":
                local["heating"] = derived["heating_kwh"] / product * 3.6 * heat
                local["gas_handling"] = derived["gas_circulation_kwh"] / product * electricity
            else:
                local["pressurization"] = derived["pressurization_kwh"] / product * electricity
    else:
        raise ValueError(f"No Figure 4 contribution mapping for {code}")

    names = case["background"]["local_gwp_contributions"]
    benchmarks = case["expected"]["gwp_contributions"]
    require(isinstance(names, list) and len(names) == len(local) and set(names) == set(local),
            "Local GWP contribution names do not match the case")
    require(set(benchmarks) == set(other), "Unexpected or missing retained GWP benchmark")
    for key, amount in other.items():
        assert_close(checks, "licensed_lcia.gwp_contributions." + key, amount, benchmarks[key], gwp=True)
    result = {key: local[key] for key in names}
    result.update(other)
    assert_close(checks, "licensed_lcia.gwp_contributions.sum", math.fsum(result.values()),
                 lcia["gwp_kg_co2e_per_kg"], gwp=True)
    return result


def supply_with_freight(supply, bg):
    """Resolve the paper C0 transport inputs at native precision for this run only."""
    if __package__:
        from .co2_freight import MARKET, FREIGHT, read_common_freight
    else:
        from co2_freight import MARKET, FREIGHT, read_common_freight

    freight = supply.get("common_freight", {})
    require(freight.get("source_activity") == MARKET, "Expected the RER liquid CO2 freight proxy")
    entries = supply["technosphere"]
    require(not any(row["code"] in FREIGHT or row["unit"] == "ton kilometer" for row in entries),
            "C0 freight must only be supplied by the local market")
    exchanges = freight.get("exchanges", [])
    require(len(exchanges) == len(FREIGHT) and {row["code"] for row in exchanges} == set(FREIGHT),
            "Expected one road and one rail provider for C0")
    amounts = {provider["code"]: amount for amount, provider in read_common_freight(bg)}
    resolved = []
    for row in exchanges:
        require("amount" not in row, "Do not supply a fixed CO2 freight amount")
        resolved.append(dict(row, amount=amounts[row["code"]]))
    return dict(supply, technosphere=entries + resolved)


def characterize(case, response, checks, assert_close):
    """Recalculate all selected providers and C0 in an isolated Brightway worker."""
    from src.recipes import background as bg
    config = case["background"]
    require(bg.DATABASE == config["database"], "Background database differs from case")
    require(bg.METHOD == config["method"], "LCIA method differs from case")
    tech_records, bio_records = {}, {}

    def resolve(row, elementary=False):
        actual = (bg.exact_elementary(row["name"], tuple(row["categories"]), row["unit"])
                  if elementary else bg.activity(row["code"]))
        fields = ("code", "name", "unit", "database") if elementary else ("code", "name", "unit", "database", "location")
        for field in fields:
            require(actual.get(field) == row[field], f"Provider {row['name']}: mismatched {field}")
        (bio_records if elementary else tech_records)[actual["code"]] = actual
        return actual

    providers = {row["key"]: resolve(row) for row in config["providers"]}
    require(len(providers) == len(config["providers"]), "Duplicate provider key")
    supply = config.get("co2_supply")
    if supply:
        require(supply["reference_amount"] == 1, "C0 inventory must refer to 1 kg CO2")
        require("paper_factor" not in supply and "expected_components" not in supply,
                "C0 supply must be calculated from local exchange scores")
        supply = supply_with_freight(supply, bg)
        for row in supply["technosphere"]:
            resolve(row)
        for row in supply["biosphere"]:
            resolve(row, True)
    foreground_bio = config.get("foreground_biosphere", [])
    for row in foreground_bio:
        resolve(row, True)
    answer = bg.run_worker(list(tech_records.values()), list(bio_records.values()))
    solver = answer["validation"]
    require(solver.get("method_has_characterization") is True, "Missing LCIA characterization")
    require(solver.get("original_database_written") is False, "Background source was not isolated")
    require(math.isfinite(solver["max_absolute_solver_residual"])
            and 0 <= solver["max_absolute_solver_residual"] <= 1e-7, "LCIA solver residual exceeds tolerance")
    scores, bio_scores = answer["scores"], answer.get("elementary_scores", {})
    require(all(math.isfinite(v) for v in [*scores.values(), *bio_scores.values()]), "Non-finite LCIA factor")
    require(response["summary"]["functional_unit_kg"] == 1, "Per-kg GWP benchmark requires a 1 kg functional unit")
    totals = response["summary"]["allocated_totals"]
    mapping = config["flow_provider_map"]
    excluded = set(config.get("excluded_from_characterization", []))
    direct = config.get("direct_gwp_factors", {})
    classified = set(mapping) | set(direct) | {row["flow"] for row in foreground_bio}
    if supply:
        classified.add(supply["basis_flow"])
    require(not excluded.intersection(classified), "A flow is both characterized and excluded")
    require(len(classified) == len(mapping) + len(direct) + len(foreground_bio) + bool(supply),
            "A foreground flow is characterized more than once")
    for flow, amount in totals.items():
        require(amount == 0 or flow in classified or flow in excluded, f"Unmapped nonzero exchange: {flow}")
    units = {"kWh": "kilowatt hour", "MJ": "megajoule", "kg": "kilogram", "m³": "cubic meter",
             "m3": "cubic meter", "unit": "unit", "cubic meter": "cubic meter"}
    rows = response["records"]["C"]["exchanges"]
    conversions = config.get("flow_unit_conversions", {})
    paper_factors = config.get("paper_factors", {})
    if "local_gwp_contributions" in config:
        require(not paper_factors, "Local GWP contributions require fresh provider factors")
    factors = {key: scores[p["code"]] for key, p in providers.items()}
    adopted = dict(factors)
    factor_checks = []
    for key, record in paper_factors.items():
        tolerance = record["matching_tolerance"]
        difference = abs(factors[key] - record["value"])
        require(tolerance >= 0 and difference <= tolerance, f"Fresh factor differs from recorded {key} factor")
        adopted[key] = record["value"]
        factor_checks.append({"provider": key, "fresh": factors[key], "recorded": record["value"],
                              "absolute_difference": difference, "tolerance": tolerance})
    precision = config.get("precision_rule", {})
    if "electricity_precision" in precision:
        rule = precision["electricity_precision"]
        require(isinstance(rule, dict) and rule.get("method") == "truncate"
                and type(rule.get("decimal_places")) is int and rule["decimal_places"] == 6,
                "The Figure 4 electricity rule requires truncation to six decimal places")
        require(mapping.get("electricity_kwh") == "electricity" and "electricity" in factors
                and "electricity" not in paper_factors,
                "Electricity precision requires a locally calculated electricity factor")
        # Only the paper comparison uses the truncated factor. Keep the native score intact.
        quantum = Decimal(1).scaleb(-rule["decimal_places"])
        adopted["electricity"] = float(Decimal(str(factors["electricity"])).quantize(quantum, rounding=ROUND_DOWN))
    if "heat_multiplier" in precision or case.get("case_id") == "BOFS-AQU":
        require(case.get("case_id") == "BOFS-AQU" and precision.get("heat_multiplier") == {
                    "method": "paper_to_native_electricity_ratio"},
                "Only BOFS-AQU uses the local electricity ratio for heating and drying")
        require("electricity_precision" in precision and factors["electricity"] != 0
                and mapping.get("heat_MJ") == "heat" and "heat" in factors,
                "Heat conversion requires local heat and nonzero electricity factors")
        ratio = adopted["electricity"] / factors["electricity"]
        require(math.isfinite(ratio) and ratio > 0, "Invalid heat-ledger multiplier")
        adopted["heat"] *= ratio
    contributions = {}
    for flow, key in mapping.items():
        amount = totals.get(flow, 0)
        if not amount:
            continue
        flow_rows = [row for row in rows if row["flow_key"] == flow]
        for row in flow_rows:
            quantity = row.get("quantity", row.get("amount"))
            require(quantity is not None and math.isfinite(quantity), f"Invalid exchange quantity: {flow}")
            require(quantity == 0 or row.get("unit") is not None, f"Missing unit on nonzero exchange: {flow}")
        flow_units = {row["unit"] for row in flow_rows if row.get("unit") is not None}
        require(len(flow_units) == 1, f"Ambiguous unit: {flow}")
        unit = next(iter(flow_units))
        conversion = conversions.get(flow, {"multiplier": 1, "from_unit": unit, "to_unit": unit})
        require(conversion["from_unit"] == unit, f"Conversion source unit mismatch: {flow}")
        require(units.get(conversion["to_unit"], conversion["to_unit"]) == providers[key]["unit"],
                f"Provider unit mismatch: {flow}")
        demand = amount * conversion["multiplier"]
        contributions[flow] = {"amount": amount, "signed_provider_demand": demand, "provider": key,
                               "native_factor": factors[key], "paper_factor": adopted[key],
                               "native_gwp": demand * factors[key], "gwp_kg_co2e": demand * adopted[key]}
    for flow, record in direct.items():
        amount, factor = totals.get(flow, 0), record["value"]
        contributions[flow] = {"amount": amount, "factor": factor,
                               "native_gwp": amount * factor, "gwp_kg_co2e": amount * factor}
    for row in foreground_bio:
        flow = row["flow"]
        # A source credit uses the fresh CO2 quantity. It is not a second physical flow.
        amount = totals[row["basis_flow"]] if flow == "co2_source_credit" else totals[flow]
        factor = bio_scores[row["code"]] * row["amount_multiplier"]
        contributions[flow] = {"amount": amount, "factor": factor,
                               "native_gwp": amount * factor, "gwp_kg_co2e": amount * factor}
    supply_result = None
    if supply:
        supply_rows = []
        for group, factor_map in (("technosphere", scores), ("biosphere", bio_scores)):
            for row in supply[group]:
                factor = factor_map[row["code"]]
                supply_rows.append({"code": row["code"], "type": group, "amount": row["amount"],
                                    "factor": factor, "gwp": row["amount"] * factor})
        # Both totals use the same local C0 inventory per kg of fresh CO2.
        supply_factor = math.fsum(row["gwp"] for row in supply_rows)
        quantity = totals[supply["basis_flow"]]
        supply_gwp = quantity * supply_factor
        contributions[supply["basis_flow"]] = {
            "amount": quantity, "native_factor": supply_factor, "paper_factor": supply_factor,
            "native_gwp": supply_gwp, "gwp_kg_co2e": supply_gwp,
        }
        supply_result = {"native_factor": supply_factor, "paper_factor": supply_factor, "components": supply_rows}
    total = math.fsum(row["gwp_kg_co2e"] for row in contributions.values())
    native_total = math.fsum(row["native_gwp"] for row in contributions.values())
    assert_close(checks, "licensed_lcia.gwp_kg_co2e_per_kg", total, case["expected"]["gwp_kg_co2e_per_kg"], gwp=True)
    return {"status": "calculated", "database": bg.DATABASE, "method": bg.METHOD,
            "providers": providers, "flow_contributions": contributions,
            "gwp_kg_co2e_per_kg": total, "native_gwp_kg_co2e_per_kg": native_total,
            "factor_precision_checks": factor_checks, "co2_supply": supply_result,
            "solver_validation": solver,
            "factor_source": "Fresh isolated Brightway calculation, with explicitly recorded paper precision conventions."}

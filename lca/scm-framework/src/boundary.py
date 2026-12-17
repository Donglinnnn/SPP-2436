"""Declared input boundary and executed scope, without generating inventory.

This module stores declarations and describes existing calculations. It never
adds an operation, assigns an upstream burden, or changes a reference flow.
"""
from copy import deepcopy
from math import isfinite


BOUNDARY_VERSION = "input-boundary-v2"
FEEDSTOCK_BURDEN_RULE = "excluded waste burden"
CHARACTERIZATION_FIELDS = {
    "method": {"label": "Method", "kind": "string", "required": True},
    "result": {"label": "Result", "kind": "string", "required": True},
    "reference": {"label": "Reference", "kind": "string", "required": False},
}
BOUNDARY_FIELDS = {
    "material_form": {
        "label": "Material form",
        "kind": "string",
        "required": True,
        "choices": ["powder", "granules", "pieces", "paste", "slurry", "other"],
        "allow_custom": True,
        "description": "The physical form entering the first selected operation. Original source terms may also be retained.",
    },
    "particle_size": {
        "label": "Particle size",
        "kind": "string",
        "required": False,
        "description": "Optional size description with units; it does not set the process particle-size parameters.",
    },
    "moisture_condition": {
        "label": "Moisture condition",
        "kind": "string",
        "required": False,
        "description": "Optional description of the incoming material's moisture condition.",
    },
    "entry_state": {
        "label": "Additional description",
        "kind": "string",
        "required": False,
        "description": "Optional further description of the material entering the route.",
    },
    "characterizations": {
        "label": "Material characterization",
        "kind": "list",
        "required": False,
        "item_fields": CHARACTERIZATION_FIELDS,
        "suggested_methods": ["TGA", "XRD", "XRF"],
        "allow_custom_methods": True,
        "description": "Optional material descriptions. Each row needs a method and result for calculation. References are stored as text; no file is read and no process parameter is inferred.",
    },
    "pre_entry_processing": {
        "label": "Pre-entry processing and exclusions",
        "kind": "string",
        "required": False,
        "legacy": True,
        "description": "Retained earlier declaration; optional and no longer a separate material-card input.",
    },
    "boundary_source": {
        "label": "Source or assumption",
        "kind": "string",
        "required": False,
        "legacy": True,
        "description": "Retained earlier source declaration; optional and no longer a separate material-card input.",
    },
}


def validate_material_boundary(material, *, required=False):
    """Normalize descriptive material data without deriving process inputs.

    A draft retains all characterization rows, including empty or partial rows.
    Formal calculations require a form and a method/result for every such row.
    """
    if material is None:
        material = {}
    if not isinstance(material, dict):
        raise ValueError("material must be an object")
    result = {}
    for code, field in BOUNDARY_FIELDS.items():
        if code == "characterizations":
            continue
        raw = material.get(code)
        if raw is None:
            raw = ""
        if not isinstance(raw, str):
            raise ValueError(f"{field['label']} must be a string")
        result[code] = raw.strip()
    rows = material.get("characterizations", [])
    if not isinstance(rows, list):
        raise ValueError("Material characterization must be a list")
    result["characterizations"] = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"Characterization row {index} must be an object")
        if set(row) - set(CHARACTERIZATION_FIELDS):
            raise ValueError(f"Characterization row {index} may contain only method, result and reference")
        normalized = {}
        for code, field in CHARACTERIZATION_FIELDS.items():
            raw = row.get(code, "")
            if not isinstance(raw, str):
                raise ValueError(f"Characterization row {index}: {field['label']} must be a string")
            normalized[code] = raw.strip()
        result["characterizations"].append(normalized)
    missing = [label for _, label in _missing_material_fields(result)]
    if required and missing:
        raise ValueError("Material description is incomplete: " + "; ".join(missing))
    return result


def _missing_material_fields(declared):
    missing = [(code, field["label"]) for code, field in BOUNDARY_FIELDS.items()
               if field["required"] and not declared[code]]
    for index, row in enumerate(declared["characterizations"]):
        missing.extend((f"characterizations[{index}].{code}",
                        f"Characterization row {index + 1}: {field['label']}")
                       for code, field in CHARACTERIZATION_FIELDS.items()
                       if field["required"] and not row[code])
    return missing


def validate_feedstock_burden_rule(rule):
    """Keep the existing cut-off policy; declarations cannot introduce burdens."""
    if rule is None:
        return FEEDSTOCK_BURDEN_RULE
    if not isinstance(rule, str) or rule.strip() not in ("", FEEDSTOCK_BURDEN_RULE):
        raise ValueError("Only the existing excluded waste burden rule is supported; an entry declaration does not supply an upstream inventory.")
    return FEEDSTOCK_BURDEN_RULE


def _processes(rows):
    if not isinstance(rows, list):
        raise ValueError("processes must be a list")
    result, orders = [], set()
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not isinstance(row.get("process_name"), str) or not row["process_name"].strip():
            raise ValueError("Each process needs a process_name string")
        order = row.get("process_order", index)
        if isinstance(order, bool) or not isinstance(order, (int, str)) or not str(order).isdigit() or int(order) <= 0:
            raise ValueError("process_order must be a positive integer")
        order = int(order)
        if order in orders:
            raise ValueError("process_order values must be unique")
        orders.add(order)
        result.append({"process_name": row["process_name"], "process_order": order})
    return sorted(result, key=lambda row: row["process_order"])


def _finite_number(value, label, *, positive=False):
    if isinstance(value, bool) or value is None or value == "":
        raise ValueError(f"{label} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{label} must be a finite number") from exc
    if not isfinite(number):
        raise ValueError(f"{label} must be a finite number")
    if number < 0 or (positive and number == 0):
        raise ValueError(f"{label} must be {'positive' if positive else 'non-negative'}")
    return number


def _supply_scope(source, inventory=None):
    # These are the existing authored source definitions, not a second model.
    from src.recipes.co2_sources import SOURCES
    if source not in SOURCES:
        raise ValueError("Choose C0, C1 or C2 as the CO2 supply source")
    if inventory is None:
        has_freight = SOURCES[source]["common_freight"]
    else:
        has_freight = any(row.get("unit") == "ton kilometer" for row in inventory)
    return "explicit_common_freight" if has_freight else "provider_inventory_only"


def build_boundary_record(payload, *, stage="configured", summary=None,
                          executed_processes=None, required=False):
    """Build a preview or foreground scope from actual inputs, never flow_chart."""
    if not isinstance(payload, dict):
        raise ValueError("A pathway input object is required")
    if stage not in ("configured", "foreground"):
        raise ValueError("Boundary stage must be configured or foreground")
    material = payload.get("material")
    declared = validate_material_boundary(material, required=required)
    rule = validate_feedstock_burden_rule((material or {}).get("feedstock_burden_rule"))
    selected = _processes(payload.get("processes", []))
    processes = selected if executed_processes is None else _processes(executed_processes)
    fu = _finite_number(payload.get("functional_unit_kg", 1), "functional_unit_kg", positive=True)
    reference = payload.get("reference_product", "SCM product")
    if not isinstance(reference, str):
        raise ValueError("reference_product must be a string")
    settings = payload.get("lca_settings", {})
    if not isinstance(settings, dict):
        raise ValueError("lca_settings must be an object")
    transport = settings.get("transport", {})
    if not isinstance(transport, dict) or set(transport) - {"waste_to_process"}:
        raise ValueError("SCM route transport may contain only waste_to_process; product delivery belongs in the recipe")
    inbound = transport.get("waste_to_process", {})
    if not isinstance(inbound, dict) or not isinstance(inbound.get("enabled", False), bool):
        raise ValueError("Inbound transport must be an object with a boolean enabled selection")
    enabled = inbound.get("enabled", False)
    distance = inbound.get("distance_km") if enabled else None
    if distance not in (None, ""):
        distance = _finite_number(distance, "Inbound transport distance", positive=True)
    else:
        distance = None
    has_carbonation = any(row["process_name"] == "Carbonation" for row in selected)
    source = settings.get("co2_source", "C0") if has_carbonation else None
    supply_status = "configured_if_needed" if has_carbonation else "not_applicable"
    if stage == "foreground":
        makeup = (summary or {}).get("allocated_totals", {}).get("co2_makeup_kg", 0)
        supply_status = "awaiting_lcia" if makeup > 0 else "not_needed"
    missing = [code for code, _ in _missing_material_fields(declared)]
    record = {
        "version": BOUNDARY_VERSION,
        "declared": declared,
        "declaration_complete": not missing,
        "missing_fields": missing,
        "computed": {
            "stage": stage,
            "processes": processes,
            "output": {"reference_product": reference, "functional_unit_kg": fu, "basis": "dry_final_product"},
            "feedstock_burdens": {"rule": rule, "pre_entry_processing": "not_automatically_inventoried"},
            "model_exclusions": ["solid_reject_treatment", "use", "end_of_life"],
            "transport": {
                "feedstock_to_process": {"enabled": enabled, "status": ("configured" if stage == "configured" else "awaiting_lcia") if enabled else "excluded", "distance_km": distance},
                "co2_supply": {"source": source, "status": supply_status, "freight_scope": _supply_scope(source) if source else "not_applicable"},
                "scm_to_recipe": {"status": "outside_scm_stage"},
            },
        },
    }
    record["summary"] = summarize_boundary_record(record)
    return record


def finalize_boundary_record(record, *, transport, co2_source,
                             co2_source_inventory, co2_makeup_kg):
    """Describe successful SCM characterization using the resolved exchanges."""
    if not isinstance(record, dict) or record.get("version") != BOUNDARY_VERSION:
        raise ValueError("A current input-boundary record is required")
    validate_material_boundary(record.get("declared"), required=True)
    if not isinstance(transport, list) or not isinstance(co2_source_inventory, list):
        raise ValueError("Resolved transport and CO2 supply inventories must be lists")
    result = deepcopy(record)
    result["computed"]["stage"] = "scm_lcia"
    legs = [leg for leg in transport if leg.get("key") == "waste_to_process"]
    if len(legs) > 1 or len(legs) != len(transport):
        raise ValueError("SCM boundary requires at most one resolved inbound transport leg")
    result["computed"]["transport"]["feedstock_to_process"] = {
        "enabled": bool(legs), "status": "included" if legs else "excluded",
        "distance_km": _finite_number(legs[0]["distance_km"], "Inbound transport distance", positive=True) if legs else None,
    }
    makeup = _finite_number(co2_makeup_kg, "CO2 make-up")
    source = co2_source if makeup > 0 else None
    if makeup > 0 and not co2_source_inventory:
        raise ValueError("Positive CO2 make-up requires a resolved supply inventory")
    result["computed"]["transport"]["co2_supply"] = {
        "source": source, "status": "included" if makeup > 0 else "not_needed",
        "freight_scope": _supply_scope(source, co2_source_inventory) if source else "not_applicable",
    }
    result["summary"] = summarize_boundary_record(result)
    return result


def summarize_boundary_record(record):
    scope = record["computed"]
    process_names = " → ".join(row["process_name"] for row in scope["processes"]) or "No operations selected"
    prefix = "Selected operations (not yet calculated)" if scope["stage"] == "configured" else "Calculated operations"
    output = scope["output"]
    lines = [f"{prefix}: {process_names}.",
             f"Output basis: {output['functional_unit_kg']:g} kg dry {output['reference_product']}.",
             "Previous-life waste-production burdens are excluded. Material descriptions and characterization records do not add inventory or set process parameters automatically.",
             "Treatment of solid rejects, use phase and end of life are excluded."]
    inbound = scope["transport"]["feedstock_to_process"]
    if inbound["status"] == "included":
        lines.append(f"Feedstock transport to processing is included ({inbound['distance_km']:g} km).")
    elif inbound["enabled"]:
        lines.append("Feedstock transport to processing is selected; its impact awaits background calculation.")
    else:
        lines.append("Feedstock transport to processing is not included.")
    supply = scope["transport"]["co2_supply"]
    if supply["status"] in ("not_applicable", "not_needed"):
        lines.append("No external CO₂-supply burden is added to this calculation.")
    else:
        freight = ("explicit common freight" if supply["freight_scope"] == "explicit_common_freight"
                   else "transport only as represented within the selected provider inventory, without a separate common-freight addition")
        if supply["status"] == "included":
            lines.append(f"External CO₂ supply uses {supply['source']} and includes {freight}.")
        else:
            lines.append(f"External CO₂ supply is set to {supply['source']}, with {freight}; it is applied to external make-up only in background calculation.")
    lines.append("SCM delivery is outside this SCM stage and is selected separately in a recipe.")
    return lines

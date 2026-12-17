"""Reconstruct the paper's mixing operation per m³ from local Brightway data."""
from contextlib import closing
from functools import lru_cache
import hashlib
import json
import math
import pickle
import sqlite3

from . import background as bg
from .electricity_scenarios import MV


SOURCE_CODE = "03a4cf7b18452397bb1d4c7f10ba5c28"
SOURCE_NAME = "concrete production, 50MPa, with cement, Portland"
_POWER = "electricity, medium voltage"
_WASTE = "waste concrete"
_WASTEWATER = "wastewater from concrete production"
_RECIPE = {
    "cement, Portland", "gravel, round", "sand", "acetic acid",
    "alkylbenzene sulfonate, linear, petrochemical",
    "chemical, organic, basic precursors and materials", "ethylene oxide", "fatty alcohol",
}
_PROCESS_UNITS = {
    _POWER: "kilowatt hour", "tap water": "kilogram",
    "concrete mixing factory": "unit", "lubricating oil": "kilogram",
    "steel, low-alloyed, hot rolled": "kilogram", "synthetic rubber": "kilogram",
    "diesel, burned in building machine": "megajoule",
    "heat, district or industrial, natural gas": "megajoule",
    _WASTE: "kilogram", _WASTEWATER: "cubic meter",
}
_EXCHANGES = """
    SELECT a.*, e.type AS exchange_type, e.data AS exchange_data
    FROM exchangedataset e
    LEFT JOIN activitydataset a ON a.database = e.input_database AND a.code = e.input_code
    WHERE e.output_database = ? AND e.output_code = ?
    ORDER BY e.id
"""


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("Invalid mixing exchange quantity or score.")
    return value


def _extract(rows, electricity):
    if (electricity["database"], electricity["code"], electricity["name"], electricity["location"],
            electricity["reference_product"], electricity["unit"]) != (
            bg.DATABASE, MV, "market for electricity, medium voltage", "DE", _POWER, "kilowatt hour"):
        raise ValueError("Expected the German medium-voltage electricity market.")

    source = None
    retained, power, taps, wastewater, evaporation = [], [], [], [], []
    for row in rows:
        if not row["code"]:
            raise ValueError("Unlinked provider in the mixing inventory.")
        # As in background.record, decode only the configured local Brightway project.
        activity = pickle.loads(row["data"])
        exchange = pickle.loads(row["exchange_data"])
        kind, product = row["exchange_type"], row["product"]
        unit = activity["unit"]
        amount = _number(exchange["amount"])
        if exchange["type"] != kind or exchange["unit"] != unit:
            raise ValueError("Inconsistent mixing exchange type or unit.")
        if kind == "production":
            if source or (row["database"], row["code"], row["name"], row["location"], product, unit, amount) != (
                    bg.DATABASE, SOURCE_CODE, SOURCE_NAME, "RoW", "concrete, 50MPa", "cubic meter", 1):
                raise ValueError("Expected one cubic metre of the RoW 50 MPa concrete reference.")
            source = {"database": bg.DATABASE, "code": SOURCE_CODE, "name": SOURCE_NAME,
                      "location": row["location"], "unit": unit, "reference product": product,
                      "activity": activity.get("activity")}
            continue
        if kind == "biosphere":
            if row["type"] != "emission" or row["database"] == bg.DATABASE:
                raise ValueError("Invalid direct emission in the mixing inventory.")
            if row["name"] == "Water" and tuple(activity.get("categories", ())) == ("air",):
                if unit != "cubic meter" or amount < 0:
                    raise ValueError("Invalid water emission to air.")
                evaporation.append(amount)
        elif kind == "technosphere" and row["database"] == bg.DATABASE:
            if product in _RECIPE:
                continue  # The recipe already supplies these constituents.
            if _PROCESS_UNITS.get(product) != unit:
                raise ValueError(f"Unexpected mixing input or unit for {product}.")
            if product in (_WASTE, _WASTEWATER):
                if amount >= 0 or activity.get("production amount") != -1:
                    raise ValueError("Expected signed waste-treatment exchanges.")
                if product == _WASTEWATER:
                    wastewater.append(-amount)
            elif amount <= 0:
                raise ValueError(f"Expected a positive mixing input for {product}.")
            if product == _POWER:
                power.append(amount)
                continue
            if product == "tap water":
                prop = exchange.get("properties", {}).get("non-process water, net", {})
                if prop.get("unit") not in ("kg", "kilogram"):
                    raise ValueError("Missing process-water property in kg.")
                taps.append((len(retained), amount, _number(prop["amount"])))
        else:
            raise ValueError("Unexpected exchange in the concrete mixing activity.")
        retained.append((kind, dict(id=str(row["id"]), code=row["code"], database=row["database"],
                                   name=row["name"], location=row["location"], unit=unit), amount))

    # This property describes the whole operation. Each supplier repeats it.
    if not source or len(power) != 8 or len(taps) != 6 or not wastewater or not evaporation:
        raise ValueError("Incomplete concrete mixing inventory.")
    water = taps[0][2]
    total = math.fsum(q for _, q, _ in taps)
    discharged, evaporated = math.fsum(wastewater), math.fsum(evaporation)
    if not (0 < water < total and all(math.isclose(q, water, rel_tol=0, abs_tol=1e-12)
                                      for _, _, q in taps)
            and math.isclose(water, (discharged + evaporated) * 1000, rel_tol=0, abs_tol=1e-10)):
        raise ValueError("The mixing water balance does not close.")
    for index, quantity, _ in taps:
        kind, provider, _ = retained[index]
        retained[index] = (kind, provider, quantity * water / total)
    split = dict(native_total_kg_per_m3=total, adopted_process_water_kg_per_m3=water,
                 WWater_m3=discharged, source_water_to_air_m3=evaporated,
                 native_exchange_formula_process_residual_kg=discharged * 1000,
                 additional_reconstructed_evaporation_replacement_kg=water - discharged * 1000,
                 allocation="Process water distributed in proportion to each tap-water input.")
    # Remove floating-point noise from the sum of regional shares.
    retained.insert(0, ("technosphere", electricity, round(math.fsum(power), 12)))
    if (len(retained) != 26 or sum(k == "biosphere" for k, _, _ in retained) != 6
            or len({(k, p["code"]) for k, p, _ in retained}) != len(retained)):
        raise ValueError("Expected 20 distinct mixing inputs and 6 direct emissions.")
    return source, retained, split


def read_operation():
    """Validate availability without launching a solver on page load."""
    try:
        with closing(bg.connection()) as conn:
            rows = conn.execute(_EXCHANGES, (bg.DATABASE, SOURCE_CODE)).fetchall()
        return _extract(rows, bg.activity(MV))
    except bg.BackgroundUnavailable:
        raise
    except ValueError as exc:
        raise bg.BackgroundUnavailable(f"Mixing inventory unavailable. {exc}") from exc
    except (sqlite3.Error, pickle.PickleError, EOFError, KeyError, TypeError, AttributeError,
            ImportError, OSError, OverflowError) as exc:
        raise bg.BackgroundUnavailable("Could not read the ecoinvent 3.12 cut-off mixing inventory.") from exc


@lru_cache(maxsize=1)
def characterized(background_fingerprint):
    """Cache one local result in memory, keyed by project, method and matrix files."""
    source, rows, split = read_operation()
    inputs = [p for k, p, _ in rows if k == "technosphere"]
    emissions = [p for k, p, _ in rows if k == "biosphere"]
    result = bg.run_worker(inputs, emissions)
    retained = []
    for kind, provider, amount in rows:
        try:
            scores = result["scores" if kind == "technosphere" else "elementary_scores"]
            factor = _number(scores.get(provider["code"]))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise bg.BackgroundUnavailable("A mixing exchange has no valid local score.") from exc
        retained.append(dict(name=provider["name"], location=provider["location"], type=kind,
                             input_database=provider["database"], input_code=provider["code"],
                             unit=provider["unit"], amount=amount, gwp_per_unit=factor))
    retained[0]["role"] = "electricity"
    inventory = dict(reference_unit="cubic meter", source=source, lcia_method=bg.METHOD,
                     water_split=split, retained_exchanges=retained)
    fingerprint = json.dumps(inventory, sort_keys=True, allow_nan=False).encode()
    inventory["source_sha256"] = hashlib.sha256(fingerprint).hexdigest()
    return inventory

"""Read direct inputs of the sorting activity, separately from LCIA provider selection."""
from contextlib import closing
import math
import pickle


DATABASE = "ecoinvent-3.12-cutoff"
ACTIVITY_CODE = "8d427e73fe795fc56e449519ceca049e"
ACTIVITY_NAME = "treatment of waste concrete gravel, sorting plant"
REFERENCE_PRODUCT = "waste concrete gravel"

# Input product -> foreground flow, provider unit, number of direct exchanges.
_INPUTS = {
    "electricity, low voltage": ("electricity_kwh", "kilowatt hour", 9),
    "diesel, burned in building machine": ("diesel_burned_mj", "megajoule", 1),
    "excavation, hydraulic digger": ("hydraulic_digger_m3", "cubic meter", 1),
    "sorting facility, for construction waste": ("sorting_facility_unit", "unit", 1),
}

_EXCHANGES = """
    SELECT e.type, e.input_database, e.input_code, e.data AS exchange_data,
           a.name, a.location, a.product, a.data AS provider_data
    FROM exchangedataset e
    LEFT JOIN activitydataset a ON a.database = e.input_database AND a.code = e.input_code
    WHERE e.output_database = ? AND e.output_code = ?
      AND e.type IN ('production', 'technosphere')
"""


def _quantity(row, unit):
    # As in background.record, only read the trusted, server-configured Brightway database.
    provider = pickle.loads(row["provider_data"])
    exchange = pickle.loads(row["exchange_data"])
    if provider.get("unit") != unit or exchange.get("unit") != unit:
        raise ValueError(f"Expected {unit} for {row['product']}.")
    if exchange.get("type", row["type"]) != row["type"]:
        raise ValueError("Inconsistent exchange type.")
    amount = exchange.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount):
        raise ValueError(f"Invalid amount for {row['product']}.")
    return amount


def _extract(rows):
    production = [row for row in rows if row["type"] == "production"]
    if len(production) != 1:
        raise ValueError("Expected one waste treatment reference exchange.")
    ref = production[0]
    if (ref["input_database"], ref["input_code"], ref["name"], ref["location"], ref["product"]) != (
            DATABASE, ACTIVITY_CODE, ACTIVITY_NAME, "RoW", REFERENCE_PRODUCT):
        raise ValueError("The reference exchange does not match the RoW sorting activity.")
    reference = _quantity(ref, "kilogram")
    if reference != -1:
        raise ValueError("Expected a reference flow of -1 kg of waste concrete gravel.")

    inputs = {flow: {} for flow, _, _ in _INPUTS.values()}
    for row in rows:
        if row["type"] != "technosphere":
            continue
        product = row["product"]
        if not product:
            raise ValueError("A sorting input has no linked provider.")
        if product not in _INPUTS:
            continue  # Exclude waste treatment and any other non-selected exchanges.
        flow, unit, _ = _INPUTS[product]
        region = row["location"]
        electricity = flow == "electricity_kwh"
        names = {f"market for {product}"}
        if electricity:
            names.add(f"market group for {product}")
        if (row["input_database"] != DATABASE or row["name"] not in names or not region
                or (not electricity and region != "GLO") or region in inputs[flow]):
            raise ValueError(f"Unexpected or duplicate provider for {product}.")
        amount = _quantity(row, unit)
        if amount <= 0:
            raise ValueError(f"Expected a positive input for {product}.")
        inputs[flow][region] = amount

    counts = {flow: len(values) for flow, values in inputs.items()}
    for flow, _, count in _INPUTS.values():
        if counts[flow] != count:
            raise ValueError(f"Expected {count} direct exchanges for {flow}, found {counts[flow]}.")
    # The negative reference marks waste treatment. Recovery is applied later, exactly once.
    amounts = {flow: math.fsum(values.values()) / abs(reference) for flow, values in inputs.items()}
    return amounts, dict(activity_code=ACTIVITY_CODE, database=DATABASE, name=ACTIVITY_NAME,
                         location="RoW", reference_product=REFERENCE_PRODUCT, unit="kilogram",
                         reference_amount=reference, inventory_basis="processed_input", exchange_counts=counts)


def read_sorting_inventory():
    """Return selected quantities per kilogram of waste processed and their provenance."""
    import sqlite3
    from . import background as bg

    if bg.DATABASE != DATABASE:
        raise bg.BackgroundUnavailable(f"Sorting requires the local {DATABASE} database.")
    try:
        with closing(bg.connection()) as conn:
            rows = conn.execute(_EXCHANGES, (DATABASE, ACTIVITY_CODE)).fetchall()
        return _extract(rows)
    except ValueError as exc:
        raise bg.BackgroundUnavailable(f"Sorting inventory unavailable. {exc}") from exc
    except (sqlite3.Error, OSError, pickle.PickleError, EOFError, AttributeError, ImportError,
            IndexError, TypeError, OverflowError) as exc:
        raise bg.BackgroundUnavailable("Could not read the local sorting inventory. Check the Brightway project.") from exc

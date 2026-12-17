from __future__ import annotations

from ..parameters import Parameters
from ..process_settings.separation import SORTING_INVENTORY_ID, SORTING_SPECS
from ..schemas import ProcessInput
from .fixed_inventory import calculate_unit_inventory


_UNITS = {
    "electricity_kwh": "kWh",
    "diesel_burned_mj": "MJ",
    "hydraulic_digger_m3": "m³",
    "sorting_facility_unit": "unit",
}


def calculate_sorting(process_input: ProcessInput):
    """Resolve the four direct Sorting inputs only for routes that use them."""
    for row in process_input.parameters:
        if ((row.parameter_code == "inventory_id" and row.value.strip() == "cycle2-sorting-v1")
                or (row.parameter_code == "inventory_basis" and row.value.strip() == "target_output")):
            raise ValueError("This project uses the previous Sorting inventory. Open Sorting and "
                             "confirm the new inventory per kg of feed before recalculating.")
    params = Parameters(process_input, SORTING_SPECS)
    if params.values["output_mass_kg"] > params.values["input_mass_kg"]:
        raise ValueError("Output mass must not exceed input mass for sorting")

    from src.recipes.sorting_inventory import read_sorting_inventory
    amounts, source = read_sorting_inventory()
    library = {
        "id": SORTING_INVENTORY_ID, "version": SORTING_INVENTORY_ID,
        "basis": "per kg processed input", "generation_layer": "L2",
        "source_file": source["database"],
        "source_function": f"{source['name']} ({source['location']}) [{source['activity_code']}]",
        "source_activity": source,
        "note": "Selected direct inputs per kg of waste processed. The route sets the LCIA providers.",
        "exchanges": [{"code": key, "unit": unit, "value": amounts[key]} for key, unit in _UNITS.items()],
    }
    return calculate_unit_inventory(process_input, params, library, separation=True)

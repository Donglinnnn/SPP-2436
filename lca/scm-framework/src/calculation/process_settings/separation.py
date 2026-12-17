"""Shared input contract for sieving, sorting and retained screening."""

from ..parameters import number, text_spec
from .recovery import recovery_specs

SORTING_INVENTORY_ID = "sorting-ecoinvent-3.12-cutoff-row-v2"


def separation_specs(name):
    recovery = recovery_specs(basis="target_output" if name == "Sieving" else "processed_input")
    inventory_id = f"cycle2-{name.lower()}-v1"
    if name == "Sorting":
        inventory_id = SORTING_INVENTORY_ID
        recovery["inventory_basis"] = text_spec(
            default="processed_input", choices=("processed_input",),
            description="Local ecoinvent 3.12 cut-off exchanges per kg of waste processed.")
    return {
        **recovery,
        "inventory_id": text_spec(default=inventory_id, choices=(inventory_id,)),
        "input_mass_kg": number("kg", required=True, exclusive_minimum=True, conversions={"g": 0.001, "t": 1000.0}),
        "output_mass_kg": number("kg", required=True, exclusive_minimum=True, conversions={"g": 0.001, "t": 1000.0}),
    }


SIEVING_SPECS = separation_specs("Sieving")
SORTING_SPECS = separation_specs("Sorting")
SCREENING_SPECS = separation_specs("Screening")

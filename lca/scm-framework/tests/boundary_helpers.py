"""Explicit synthetic inputs for tests of the current route contract.

These descriptions are test declarations, not experimental data. Background
providers and factors below are synthetic and never access a licensed database.
"""
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src import db
from src.calculation.process_settings.carbonation import INPUT_DEFAULTS_VERSION
from src.recipes import background as bg
from src.recipes.electricity_scenarios import ENERGY_SCENARIO_VERSION


MATERIAL_STRING_FIELDS = (
    "material_form", "particle_size", "moisture_condition", "entry_state",
    "pre_entry_processing", "boundary_source",
)


def characterization_rows():
    """Free-text examples deliberately contain units, Unicode and line breaks."""
    return [dict(method="TGA", result="Synthetic sample, 105–400 °C, Δm = 5.2 wt%\nThis description does not replace numerical model inputs.",
                 reference="Synthetic test table α, row 1"),
            dict(method="XRD", result="Synthetic sample, CaCO₃ + quartz, 2θ = 29.4°", reference="")]


def boundary_material(**overrides):
    values = dict(
        material_name="Synthetic feed",
        material_form="powder",
        particle_size="",
        moisture_condition="",
        entry_state="Synthetic prepared mineral feed at the first operation inlet.",
        pre_entry_processing="Earlier preparation is outside this synthetic route; no upstream inventory is assigned.",
        boundary_source="Explicit synthetic test assumption; not an experimental claim.",
        characterizations=[],
    )
    return dict(values, **overrides)


def current_settings(**overrides):
    values = dict(energy_scenario_version=ENERGY_SCENARIO_VERSION,
                input_defaults_version=INPUT_DEFAULTS_VERSION,
                electricity_scenario="E0", co2_source="C1")
    return dict(values, **overrides)


def grinding_request():
    return dict(product_type="SCM", pathway_name="Synthetic grinding route",
                functional_unit_kg=3, reference_product="Synthetic SCM",
                material=boundary_material(), lca_settings=current_settings(),
                processes=[dict(process_name="Grinding", process_order=1, parameters=[
                    dict(parameter_code=key, value=value) for key, value in
                    (("F80_um", 1000), ("P80_um", 200), ("Wi_value", 10))])])


@contextmanager
def temporary_database(*, initialize=True):
    """Use the real repository code with a new, disposable SQLite database."""
    with TemporaryDirectory(prefix="scm-boundary-tests-") as temporary:
        directory = Path(temporary)
        with patch.object(db, "DATA_DIR", directory), \
                patch.object(db, "DB_PATH", directory / "projects.sqlite3"):
            if initialize:
                db.init_db()
            yield directory


def synthetic_co2_freight():
    """Provide two synthetic market exchanges before the web precision rule."""
    rows = [(amount, dict(database="synthetic-test", code=code, name=f"Synthetic {code}",
                          location="XX", unit="ton kilometer", reference_product=code))
            for code, amount in (("road", .123456), ("rail", .654321))]
    return patch("src.recipes.co2_sources.read_common_freight", return_value=rows)


@contextmanager
def synthetic_background():
    units = dict(electricity="kilowatt hour", heat="megajoule", water="kilogram",
                 wastewater="cubic meter", diesel="megajoule", machine="kilogram",
                 digger="cubic meter", sorting="unit", thermal_factory="unit",
                 carbonation_factory="unit", cement="kilogram", sand="kilogram",
                 aggregate="kilogram", freight="ton kilometer")
    providers = {key: dict(database="synthetic-test", code=key, name=f"Synthetic {key}",
                          location="XX", unit=unit, reference_product=key)
                 for key, unit in units.items()}
    with ExitStack() as stack:
        stack.enter_context(synthetic_co2_freight())
        returns = {
            "catalogue": dict(providers=providers, cements=[providers["cement"]]),
            "sensitivity_energy": (providers["electricity"], None, providers["heat"], None),
            "fingerprint": "synthetic-boundary-test",
            "lca_catalogue": dict(transport=[providers["freight"]],
                                  defaults=dict(transport_code="freight")),
            "selected_provider": providers["freight"],
        }
        for name, result in returns.items():
            stack.enter_context(patch.object(bg, name, return_value=result))
        stack.enter_context(patch.object(bg, "exact_activity", side_effect=lambda name, location, unit:
            dict(database="synthetic-test", code=name, name=name, location=location,
                 unit=unit, reference_product=name)))
        stack.enter_context(patch.object(bg, "exact_elementary", side_effect=lambda name, categories, unit:
            dict(database="synthetic-biosphere", code=name, name=name, categories=categories,
                 unit=unit)))
        score = stack.enter_context(patch.object(bg, "factors", side_effect=lambda rows:
            {row["code"]: .5 for row in rows}))
        stack.enter_context(patch.object(bg, "elementary_factors", side_effect=lambda rows:
            {row["code"]: .5 for row in rows}))
        yield score

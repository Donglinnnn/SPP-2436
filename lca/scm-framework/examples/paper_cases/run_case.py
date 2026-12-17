#!/usr/bin/env python3
"""Reproduce a paper case with the framework included in this download.

Foreground: python -B -S run_case.py CDW-MA.json --output runs/CDW-MA.json
Add --licensed-lcia only with the exact local licensed database configured.
Expected values are assertions, never substitutes for calculated quantities.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys

PACKAGE = Path(__file__).resolve().parent
FRAMEWORK = PACKAGE.parents[1]
MANIFEST = PACKAGE / "framework_source_manifest.json"
FG_REL, FG_ABS = 1e-10, 1e-14
GWP_REL, GWP_ABS = 1e-8, 1e-10
sys.dont_write_bytecode = True


def require(condition, message):
    if not condition:
        raise ValueError(message)


def finite(value, label):
    require(not isinstance(value, bool), f"{label}: boolean is not a number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}: expected a finite number") from exc
    require(math.isfinite(number), f"{label}: non-finite number")
    return number


def load_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, f"{path}: duplicate JSON key {key!r}")
            result[key] = value
        return result
    with path.open(encoding="utf-8") as handle:
        return json.load(handle, object_pairs_hook=unique)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_files(root, files):
    require(isinstance(files, dict) and files, "Empty or invalid source manifest")
    for relative, expected_hash in files.items():
        path = Path(relative)
        require(not path.is_absolute() and ".." not in path.parts,
                f"Invalid manifest path: {relative}")
        source = (root / path).resolve()
        require(source.is_relative_to(root), f"Manifest path escapes framework: {relative}")
        require(source.is_file(), f"Missing framework source: {relative}")
        require(isinstance(expected_hash, str) and re.fullmatch(r"[0-9a-f]{64}", expected_hash),
                f"Invalid SHA-256 for {relative}")
        require(digest(source) == expected_hash, f"Source hash mismatch: {relative}")


def git_head(root):
    """Record checkout context only. A ZIP has no HEAD and a working tree can differ from HEAD."""
    if not shutil.which("git"):
        return None
    result = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "HEAD"],
                            capture_output=True, text=True, timeout=15)
    return result.stdout.strip() if result.returncode == 0 else None


def verify_source(root, manifest, case, case_path):
    require(case["software"]["source_manifest"] == MANIFEST.name, "Unexpected source manifest")
    files = manifest["files"]
    require("src/calculation/__init__.py" in files, "Manifest omits the calculation entrypoint")
    helpers = manifest["package_files"]
    require({"run_case.py", "case_runtime.py", "co2_freight.py", "paper_model_manifest.json",
             "paper_model/Carbonation.py"} <= helpers.keys(), "Incomplete paper package manifest")
    verify_files(root, files)
    verify_files(PACKAGE, helpers)
    case_hash = digest(case_path)
    require(case_hash == manifest["cases"].get(case["case_id"]),
            f"Case hash mismatch: {case_path.name}. Use the matching paper case from this download.")
    return {"verification": "bundled_source_and_case_hashes_verified",
            "manifest_sha256": digest(MANIFEST), "case_sha256": case_hash,
            "git_head": git_head(root), "original_framework": manifest["original_framework"],
            "source_files_verified": len(files), "source_sha256": files, "package_sha256": helpers,
            "runner_sha256": helpers["run_case.py"], "case_runtime_sha256": helpers["case_runtime.py"],
            "framework": str(root), "python": sys.version, "python_executable": sys.executable}


def verified_imports(root, manifest):
    loaded = {}
    for name, module in tuple(sys.modules.items()):
        if name != "src" and not name.startswith("src."):
            continue
        filename = getattr(module, "__file__", None)
        if filename is None:
            continue
        path = Path(filename).resolve()
        require(path.is_relative_to(root), f"Imported module outside selected framework: {name}")
        relative = path.relative_to(root).as_posix()
        require(relative in manifest["files"], f"Imported source missing from manifest: {relative}")
        require(digest(path) == manifest["files"][relative], f"Imported source changed: {relative}")
        loaded[name] = relative
    return loaded


def assert_equal(checks, label, actual, expected):
    passed = actual == expected
    checks.append({"check": label, "actual": actual, "expected": expected, "passed": passed})


def assert_close(checks, label, actual, expected, *, gwp=False):
    actual, expected = finite(actual, label), finite(expected, label)
    rel, absolute = (GWP_REL, GWP_ABS) if gwp else (FG_REL, FG_ABS)
    checks.append({"check": label, "actual": actual, "expected": expected,
                   "absolute_difference": abs(actual - expected),
                   "relative_tolerance": rel, "absolute_tolerance": absolute,
                   "passed": math.isclose(actual, expected, rel_tol=rel, abs_tol=absolute)})


def derive_calibration(case, checks):
    processes = [p for p in case["request"]["processes"] if p["process_name"] == "Grinding"]
    require(len(processes) == 1, "This case runner requires exactly one Grinding process")
    parameters = {}
    for parameter in processes[0]["parameters"]:
        code = parameter["parameter_code"]
        require(code not in parameters, f"Duplicate Grinding parameter: {code}")
        parameters[code] = parameter

    def parameter(code, unit):
        record = parameters[code]
        require(record.get("unit") == unit, f"Grinding {code}: expected unit {unit!r}")
        return finite(record["value"], code)

    def calibration(code, unit):
        record = case["calibration_inputs"][code]
        require(record.get("unit") == unit, f"Calibration {code}: expected unit {unit!r}")
        value = finite(record["value"], code)
        require(value > 0, f"Calibration {code} must be positive")
        return value

    z80, z90 = calibration("z80", "1"), calibration("z90", "1")
    require(z80 < z90, "Calibration z80 must be less than z90")
    sizes = {}
    for prefix, result in (("feed", "F80_um"), ("product", "P80_um")):
        d50 = calibration(prefix + "_d50_um", "um")
        d90 = calibration(prefix + "_d90_um", "um")
        require(d90 > d50, f"{prefix}: d90 must exceed d50")
        sizes[result] = math.exp(math.log(d50) + z80 / z90 * (math.log(d90) - math.log(d50)))
        assert_close(checks, "derived_request." + result, sizes[result], parameter(result, "um"))
    feed, product = sizes["F80_um"], sizes["P80_um"]
    wi = parameter("Wi_value", "kWh/t")
    transition = parameter("transition_um", "um")
    auxiliary = parameter("auxiliaries_factor", "fraction")
    material = parameter("material_factor", "fraction")
    exponent = parameter("fine_n", "")
    require(parameters["grinding_model"]["value"] == "hybrid", "Calibration requires hybrid grinding")
    require(min(wi, transition, auxiliary, material) > 0 and exponent >= 1,
            "Invalid grinding calibration settings")
    require(0 < product < min(feed, transition), "Calibration requires an active fine-grinding branch")
    anchor = calibration("industrial_grinding_kwh_per_t_product", "kWh/t dry product")
    bond = 10 * wi * (1 / math.sqrt(max(product, transition)) - 1 / math.sqrt(feed)) if feed > transition else 0.0
    fine_in = min(feed, transition)
    denominator = (math.log(fine_in / product) if abs(exponent - 1) < 1e-12 else
                   (product ** (1 - exponent) - fine_in ** (1 - exponent)) / (exponent - 1))
    fine = anchor / (auxiliary * material) - bond
    require(fine > 0 and denominator > 0, "Industrial anchor leaves no positive fine-grinding demand")
    coefficient = fine / denominator
    assert_close(checks, "derived_request.fine_K", coefficient, parameter("fine_K", "kWh·µm/t"))
    derived = {**sizes, "fine_K": coefficient, "bond_raw_kwh_per_t": bond,
               "fine_raw_kwh_per_t": fine,
               "bond_with_aux_kwh_per_kg": bond * auxiliary * material / 1000,
               "fine_with_aux_kwh_per_kg": fine * auxiliary * material / 1000}
    for key, expected in case.get("expected", {}).get("derived_intermediates", {}).items():
        require(key in derived, f"Unsupported derived-intermediate assertion: {key}")
        assert_close(checks, "derived_benchmark." + key, derived[key], expected)
    derived["grinding_total_kwh_per_kg_product"] = (bond + coefficient * denominator) * auxiliary * material / 1000
    derived["validation_limit"] = "The industrial energy is a calibration input; matching it is not independent process validation."
    return derived


def verify_exchanges(response, exchanges, checks):
    """Compare the per-operation rows on a 1 kg dry product basis."""
    summary = response["summary"]
    steps = {s["process_name"]: s["allocated_contributions"] for s in summary["steps"]}
    wet = response["records"].get("intermediates_per_kg_dry_feed")
    wet_energy = {"P1 Stirring": "mixing_kwh", "P2 Heating": "heating_kwh",
                  "P3 Pressurization": "pressurization_kwh", "P4 Gas handling": "gas_circulation_kwh",
                  "P5 Filtration": "filtration_kwh", "P6 Drying": "drying_kwh"}
    seen = set()
    for row in exchanges:
        op, key = row["operation"], row["flow_key"]
        require((op, key) not in seen, f"Duplicate exchange: {op}, {key}")
        seen.add((op, key))
        if op == "Route entry":
            amount = summary["initial_feed_required_kg"]
        elif op == "Route exit":
            amount = summary["functional_unit_kg"]
        elif wet and op in wet_energy:
            amount = wet[wet_energy[op]] / wet["product_mass_kg"]
            if key == "heat_MJ":
                amount *= 3.6
        else:
            process = "Carbonation" if op in ("P4 Chamber control", "Water balance") else op
            if process == "Thermal activation" and key == "heat_MJ":
                amount = steps[process]["heat_kwh"] * 3.6
            else:
                amount = steps[process][key]
        unit = {"heat_MJ": "MJ", "diesel_burned_mj": "MJ",
                "electricity_kwh": "kWh", "wastewater_treatment_m3": "m³",
                "carbonation_factory_unit": "unit", "thermal_factory_unit": "unit"}.get(key, "kg")
        require(unit == row["unit"], f"Wrong unit for {op}, {key}")
        assert_close(checks, f"exchange.{op}.{key}", amount, row["amount"])


def verify_foreground(case, response, checks):
    from src.calculation.supporting_data.operation_inventories import fixed_inventory
    for process, coefficients in case.get("fixed_inventory_coefficients", {}).items():
        actual = {row["code"]: row for row in fixed_inventory(process)["exchanges"]}
        require(set(actual) == set(coefficients), f"Fixed inventory flow set differs: {process}")
        for flow, expected in coefficients.items():
            assert_close(checks, f"fixed_inventory.{process}.{flow}", actual[flow]["value"], expected["value"])
            require(expected["unit"].split("/", 1)[0] == actual[flow]["unit"],
                    f"Fixed inventory unit differs: {process}.{flow}")
            assert_equal(checks, f"fixed_inventory_unit.{process}.{flow}",
                         expected["unit"].split("/", 1)[0], actual[flow]["unit"])
    expected, summary = case["expected"]["foreground"], response["summary"]
    if "exchanges" in expected:
        verify_exchanges(response, expected["exchanges"], checks)
    assert_equal(checks, "foreground.basis", summary["basis"], expected["basis"])
    assert_close(checks, "foreground.initial_feed_required_kg", summary["initial_feed_required_kg"], expected["initial_feed_required_kg"])
    for flow, amount in summary["allocated_totals"].items():
        require(amount == 0 or flow in expected["allocated_totals"],
                f"Unexpected nonzero foreground flow outside the benchmark: {flow}")
    for flow, benchmark in expected["allocated_totals"].items():
        require(flow in summary["allocated_totals"], f"Missing expected foreground flow: {flow}")
        assert_close(checks, "foreground." + flow, summary["allocated_totals"][flow], benchmark["value"])
        units = {row["unit"] for row in response["records"]["C"]["exchanges"]
                 if row["flow_key"] == flow and row.get("unit") is not None}
        assert_equal(checks, "foreground_unit." + flow, sorted(units), [benchmark["unit"]])
    for process, benchmark in expected.get("process_electricity_kwh", {}).items():
        steps = [step for step in summary["steps"] if step["process_name"] == process]
        require(len(steps) == 1, f"Expected exactly one {process} step")
        assert_close(checks, f"process_electricity_kwh.{process}", steps[0]["allocated_contributions"]["electricity_kwh"], benchmark)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", type=Path)
    parser.add_argument("--framework", default=FRAMEWORK, type=Path,
                        help="Optional path to an identical copy of the bundled lca/scm-framework")
    parser.add_argument("--output", required=True, type=Path, help="New JSON file; existing files are never overwritten")
    parser.add_argument("--licensed-lcia", action="store_true")
    args = parser.parse_args()
    case_path, root, output = args.case.resolve(), args.framework.resolve(), args.output.resolve()
    case = load_json(case_path)
    manifest = load_json(MANIFEST)
    require(not output.exists(), f"Output already exists; choose a new path: {output}")
    require(not output.is_relative_to(root / "src"), "Output must not be inside framework source")
    version = verify_source(root, manifest, case, case_path)
    sys.path[:0] = [str(PACKAGE), str(root)]
    from src.calculation import run_calculation
    from case_runtime import (calculate_paper_model, model_intermediates, characterize,
                              check_carbon_balance, figure4_contributions)
    checks = []
    if "paper_model" in case:
        response, derived = calculate_paper_model(case, PACKAGE)
        version["paper_model_sha256"] = response["records"]["model_sha256"]
    else:
        response = run_calculation(case["request"]).to_dict()
    require(response["ok"], "Native calculation failed: " + "; ".join(response["errors"]))
    if "calibration_inputs" in case:
        derived = derive_calibration(case, checks)
    else:
        derived = model_intermediates(case, response)
        benchmarks = case["expected"].get("derived_intermediates", case["expected"].get("intermediates_per_kg_dry_feed", {}))
        for key, expected in benchmarks.items():
            require(key in derived, f"Missing generated intermediate: {key}")
            if isinstance(expected, (int, float)) and not isinstance(expected, bool):
                assert_close(checks, "derived_benchmark." + key, derived[key], expected)
            else:
                assert_equal(checks, "derived_benchmark." + key, derived[key], expected)
    check_carbon_balance(case, response)
    verify_foreground(case, response, checks)
    lcia = {"status": "not_calculated", "reason": "Use --licensed-lcia with the specified licensed local database; expected GWP is not a substitute calculation."}
    if args.licensed_lcia:
        require(all(check["passed"] for check in checks), "Foreground checks failed; licensed LCIA was not attempted")
        lcia = characterize(case, response, checks, assert_close)
        if case.get("case_schema_version") == "1.2":
            lcia["gwp_contributions"] = figure4_contributions(case, response, derived, lcia, checks, assert_close)
    else:
        require("sqlite3" not in sys.modules and "flask" not in sys.modules, "Foreground unexpectedly imported app/database modules")
    version["loaded_framework_modules"] = verified_imports(root, manifest)
    failures = [check["check"] for check in checks if not check["passed"]]
    report = {
        "preallocated_inventory_notice": case["scope"]["statement"],
        "allocation_notice": case["scope"].get("allocation_note", "No additional coproduct allocation."),
        "calculation_scope": case["scope"],
        "case_id": case["case_id"], "input_kind": "paper_model" if "paper_model" in case else "framework_request",
        "request": case.get("request", case.get("paper_model")), "response": response,
        "derived_intermediates": derived, "validation": {"status": "failed" if failures else "passed", "checks": checks},
        "code_version": version, "lcia": lcia,
    }
    serialized = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        handle.write(serialized)
    print(f"{case['case_id']}: {len(checks)} checks, {len(failures)} failures; LCIA {lcia['status']}. Output: {output}")
    if failures:
        print("FAILED: " + ", ".join(failures), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, ImportError, ArithmeticError, subprocess.SubprocessError) as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(2)

# Paper cases: inputs, sources and runnable calculations

Each JSON records the inputs used for one of the eight manuscript configurations: values, units, data sources, assumptions, numerical derivations, foreground exchanges, intermediate results and the Figure 4 GWP benchmark. `sources` is a short reference index; the notes beside each parameter explain how it was adopted or calculated.

The production baseline of 13 December 2026 uses **1 kg of final dry product**, energy scenario E0 and no product delivery (F0). Carbonation uses CO2 supply C0. Dry product mass includes retained CO2.

| Case file | Configuration | Figure 4 GWP, kg CO2-eq/kg dry product |
| --- | --- | ---: |
| [CDW-MA.json](CDW-MA.json) | Screening and grinding of mixed construction and demolition waste | 0.008443618793353 |
| [CDWP-T600.json](CDWP-T600.json) | Construction and demolition waste powder, 600 °C | 0.060264937325245 |
| [CDWP-T700.json](CDWP-T700.json) | Construction and demolition waste powder, 700 °C | 0.102987258169233 |
| [CDWP-T800.json](CDWP-T800.json) | Construction and demolition waste powder, 800 °C | 0.150037375356278 |
| [RC-T650.json](RC-T650.json) | Recycled cement, 650 °C | 0.088543489747448 |
| [BOFS-AQU.json](BOFS-AQU.json) | Aqueous carbonation of basic oxygen furnace slag at 0.75 gas mover efficiency | −0.071774476118415 |
| [BOFS-DRY.json](BOFS-DRY.json) | Dry carbonation of BOFS at 300 kg dry feed/m³ of chamber volume | 0.078593652537861 |
| [CSS-PWC.json](CSS-PWC.json) | Pressurized, stirred wet carbonation of steel slag | 0.008014631694903 |

CDW-MA and the three CDWP cases use the SI S1.1 calibration `K_R = 5 W_i sqrt(x_tr)`. With a work index of 13.6 kWh/t and a transition size of 100 µm, the reference coefficient is 680 kWh·µm/t. CDW-MA spans both grinding intervals. The CDWP cases use only the fine interval. Tables S2.1 and S2.2 in SI A list the inputs and GWP contributions.

In each JSON, `expected.foreground.exchanges` lists the physical inventory by operation, including feed and product. Thermal activation reports heat in kWh in `allocated_totals` and in MJ in the exchange list (1 kWh = 3.6 MJ). These are two views of the same inventory. The runner calculates the inventory from the inputs before checking the recorded amounts.

The three carbonation cases use `source_avoided_once`. The reference cement kiln would release the supplied CO2 without capture. C0 includes capture, conditioning and transport. The SCM route receives the avoided source emissions credit once. Fresh supply M equals CO2 retained in the product U plus unrecovered release V. For supply and processing burdens B, production GWP is B + V − M. Retention U enters the mass balance and receives no separate credit.

## Files and calculation versions

- `run_case.py` is the common command for all eight cases. `case_runtime.py` provides paper-model execution and background linking.
- Six cases pass `request` to `src.calculation.run_calculation` in the same download as this runner.
- BOFS-AQU and CSS-PWC use the wet-carbonation equations in `paper_model/Carbonation.py` with the inputs in each case's `paper_model` block.
- `framework_source_manifest.json` records SHA-256 hashes for the bundled framework sources, reproduction scripts, wet-carbonation model and eight case files. Each run checks the sources, scripts, model and selected case before calculation. The report records the manifest hash and the modules actually loaded. Git HEAD, when available, provides checkout context only.
- The case fields `software.existing_tag` and `software.tested_commit` identify the original framework baseline (`v1`, `f3866db`). The original checks, reference totals and archive locations in `verification_summary.json` refer to that earlier validation. For the current calculation, see `code_version` and `validation` in the generated report.

Keep the case directory inside the downloaded framework. The records use case schema 1.2.

## 1. Use the bundled framework

From the repository root, open the case directory:

```sh
cd lca/scm-framework/examples/paper_cases
```

Use the same commands in a checkout or an extracted ZIP. The runner locates the framework from its own path. No second checkout is needed. The optional `--framework` argument accepts another copy only if its source hashes match this package.

## 2. Run a public foreground calculation

Foreground calculations require Python 3.10 or newer and use only the standard library. Run:

```sh
python3 -B -S run_case.py CDW-MA.json --output runs/CDW-MA.foreground.json
```

Replace `CDW-MA.json` and the output filename to run any other case. Choose a new output path for each run. Existing files are preserved.

The output contains the generated exchanges, intermediate calculations, checks and code hashes. The web application is not started and no saved application entry is created. **Foreground mode does not calculate GWP.** The benchmark stored in the JSON is not reported as a calculated LCIA result.

## 3. Recalculate GWP with a licensed background

Use Python 3.11 or newer for the runner in this mode. The local Brightway environment needs ecoinvent 3.12 cut-off, its processed data packages and the exact EF v3.1 no LT GWP100 method specified in the cases. The package does not contain the licensed database or its matrices. If you have configured the framework's `local_config.toml`, you can omit the two environment variables below.

```sh
SCM_BW_PROJECT_DIR='/path/to/your/local/Brightway/project' \
SCM_BW_PYTHON='/path/to/your/brightway/environment/bin/python' \
python3 -B run_case.py CDW-MA.json --licensed-lcia --output runs/CDW-MA.licensed.json
```

The runner verifies each activity identity and recalculates its factor through an isolated Brightway worker. The original background database is read only. Carbonation cases also recalculate the explicit C0 capture/conditioning and freight inventory. Positive wastewater treatment quantities are linked using the negative demand required by the selected provider's negative reference production.

Each licensed report contains two totals:

- `native_gwp_kg_co2e_per_kg`: freshly calculated background factors at full precision.
- `gwp_kg_co2e_per_kg`: the total calculated with the paper's electricity precision and heat conversion rules, checked against Figure 4.

For BOFS-AQU, BOFS-DRY and CSS-PWC, both totals use the same locally calculated C0 supply factor. The runner sums the impacts of capture, conditioning and freight per kg of supplied CO2 and multiplies the sum by the fresh CO2 requirement. The supply factor and its components are available in the local report under `lcia.co2_supply`. The source credit is accounted for separately.

Both totals use the same physical inventory. For the Figure 4 check, BOFS-AQU, BOFS-DRY and the three CDWP cases truncate the locally calculated electricity factor to six decimal places before multiplying by direct electricity demand. Each of these cases specifies `background.precision_rule.electricity_precision`. For BOFS-AQU, the runner also multiplies the heat factor for heating and drying by the ratio of the truncated electricity factor to the full local factor. The native calculation and the C0 supply calculation retain full precision.

Foreground comparisons use relative tolerance 1e-10 and absolute tolerance 1e-14; GWP comparisons use relative tolerance 1e-8 and absolute tolerance 1e-10. These are numerical comparison tolerances, not uncertainty intervals.

### Figure 4 contributions

The eight input files name 41 contributions in `background.local_gwp_contributions`. The runner calculates these locally, including screening, crushing, equipment and CO2 supply where applicable. The 10 benchmarks in `expected.gwp_contributions` cover direct CO2 emissions and source credits. This field is empty for CDW-MA. Each case retains its original Figure 4 total in `expected.gwp_kg_co2e_per_kg`.

Run with `--licensed-lcia` to generate the full breakdown in the output JSON under `lcia.gwp_contributions` (kg CO2-eq/kg dry product). For CDWP-T600, this gives fine grinding, heat-up, holding, process CO2 and equipment. The calculation uses the local flow results and the model's intermediate quantities. The runner checks the retained contributions and compares the sum of all contributions with the calculated total at paper precision.

The output also contains provider-level results under `lcia.flow_contributions`. Keep these run files local, in the ignored `runs/` directory.

## Reading the data

Read the executable `request` or `paper_model` first, then the associated input records and `numerical_derivations`. `source_note` points to the concise `sources` index; `provenance_legend` distinguishes measured, derived, literature and assumed values. Model proxies and calibration inputs retain their stated meaning.

The cases follow the manuscript's physical-preparation, thermal-activation and carbonation methods and SI S1.1–S1.3. Case-specific values are consolidated from those materials, the cited studies and the original calculation records. Source archive locations and hashes are retained in `verification_summary.json`; they are not dependencies for running the supplied inputs.

Each `scope` describes the material at entry, the operations and the exclusions. CDW-MA starts with supplier-processed mixed aggregate (0–10 mm). A 4 mm screen precedes a single grinding calculation for the two mills. The calculation uses a 4000 µm feed-size proxy, a 72 µm product size estimated from the reported curve and full solids recovery.

# Recipe calculation and LCIA

- `calculation.py`: SCM characterization, ingredient totals, mixing, delivery,
  volume conversion and strength comparisons.
- `performance.py`: optional measurements for a recipe. The current editor sends
  `performance_tests` with one record per test, including the unit, age, exposure
  duration where relevant, specimen, curing, test method and conditions,
  and confirmation that the test applies to the mix. Changing the mix clears
  confirmations. Save a new snapshot to keep changes. For each confirmed
  compressive strength with a known age, the server divides GWP per m³ by that
  strength in MPa. Only the 28-day result supplies the paper index and the
  separate ecoinvent reference comparison. Durability does not change GWP.
- `comparison.py`: `/compare` reads two saved snapshots using
  `POST /api/v1/recipes/compare` with `reference_id` and `alternative_id`.
  This read-only operation needs no new LCIA run. The signed difference is
  alternative minus reference. Relative change and the index (reference = 100)
  require a positive reference. Use the same unit, scale, age, specimen, curing,
  exposure duration and method text on both sides. Sources may differ.
  Unmatched tests are listed separately. Missing details and differences in
  coverage need review. The comparison does not certify functional equivalence.
- `durability.py`: earlier optional durability format. Legacy `durability_tests` in
  recipe input is a list of property, value, unit, optional test age, method and
  conditions, and source. Natural/accelerated carbonation and chloride
  migration/diffusion are distinct properties; `other` also requires a name.
  Validated records are returned under `performance.durability_tests` and kept
  with the recipe snapshot and JSON export. Units are retained as reported;
  these records do not change GWP or the strength index. Old snapshots without
  the field remain readable. No service-life input or prediction is included.
- `mixing_inventory.py`: normal mixing per m³ of fresh paste, mortar or concrete.
  The local RoW 50 MPa concrete activity supplies the operating exchanges.
  The model excludes the original ingredients and distributes the plant water
  from the activity's water property among the tap-water suppliers. It checks
  this amount against wastewater and evaporation, pools electricity at German
  medium voltage and preserves signed waste treatment. Brightway characterizes
  20 technosphere exchanges and 6 direct emissions once per local database
  and method fingerprint. Legacy mixing file settings are ignored.
- `supporting_data/mixing.py`: supplied foam-mixing electricity and machine
  inventory quantities.
- `settings.py`: editable density, air, recovery and mixing-conversion defaults.
  The calculation and `/recipe-schema` use this one source; the browser uses the
  schema for initial inputs and missing saved-input values. Explicit saved values
  take precedence. Foam reference-mass and machine-conversion assumptions remain
  provisional, not verified universal values.
  `FORM_DEFAULTS` and `STARTER_AMOUNTS_KG` describe the initial browser form only;
  the 700 kg cement / 350 kg water starter is not a model fallback or reference
  concrete. The 28-day performance criterion remains part of the indicator.
- `exchange_mapping.py`: foreground-flow classification and background-provider
  mapping. These are linking rules, not material properties.
  Thermal-activation and carbonation factory exchanges map to distinct
  unit-based markets with conversion factor 1; process heat alone converts
  kWh to MJ using 3.6.
- `../calculation/units.py`: shared conversion factors, including kWh to MJ.
  Characterization and source recording use the same factor.
- `model_contract.py`: checks energy definitions and supported inputs.
- `background.py`: read-only provider resolution and characterization.
- `recording.py`: records the providers and quantity conversions actually used.

The application runs one current model. There is no numeric `MODEL_VERSION`
requirement; a leftover `model_version` field in saved data is ignored, and new
projects and calculated results do not add it. Energy-scenario and input-default
identifiers still describe the definitions used for stored data. Historical
formula-version labels are no longer emitted or required. Calculation inputs,
quantities, provider identities and source references remain recorded.

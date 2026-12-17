# Web examples

The five studies follow Figure 5 and SI Tables S2.1–S2.3. Each row links a recipe to its own study control.

| Panel | Study | Specimen | Reference mix | SCM mixes | SCM routes |
| --- | --- | --- | --- | --- | --- |
| 5a | Real et al. (2020) | Paste | RC-PC1 | RC-T650 | RC-T650 |
| 5b | Ma et al. (2021) | Paste | BOFS-PC | BOFS-AQU, BOFS-DRY | BOFS-AQU, BOFS-DRY |
| 5c | Baggio et al. (2024) | Mortar | CDWP-PC | CDWP-T600, CDWP-T700, CDWP-T800 | CDWP-T600, CDWP-T700, CDWP-T800 |
| 5d | Meng et al. (2026) | Mortar | CSS-PC | CSS-PWC | CSS-PWC |
| 5e | Cunha et al. (2026) | Concrete | C0CDW | C5CDW | CDW-MA |

## Reading the files

- `index.json` links the study pairs and their snapshot IDs.
- `production/` contains the eight SCM project inputs, sources, assumptions, calculations, foreground exchanges per kilogram of dry product and production GWP. Laboratory observations are kept separate from equipment settings.
- `recipes/` contains the 13 mixture inputs, test records, ingredient masses, total GWP and strength indices. Each SCM mix names its reference and its production case. Each control is stored once.
- `recipe_input` retains the quantity basis entered in the model. The first four studies use batch masses and an absolute-volume conversion. The concrete mixtures use kg/m³ directly. C5CDW replaces 5% of cement by volume.
- Each strength index divides recipe GWP by compressive strength at 28 days. Other test results are compared in their reported units. Capillary absorption for C5CDW was reported only as an approximate change of +28% relative to C0CDW. It is recorded separately.

## Local use

Run `python app.py` from the framework directory. The first start adds the examples to an empty local library. Restarting keeps existing records intact. In a library that already contains personal projects or mixes, the application skips the import. To try the examples separately, start a clean copy of the framework in another directory.

Open an example in **Saved projects** to check inputs, calculate a foreground inventory and export JSON. In **Saved mixes**, the original study snapshots show **Mix composition**, performance tests and stored totals. **Compare mixes** reads these results directly. Select a reference and an SCM mix from the same row above.

Select **Calculate recipe** to generate the **GWP breakdown** locally. For a study SCM, the app first recalculates its production GWP from the saved project inputs. It derives the mixing inventory from the local Brightway project. Personal SCMs retain their saved results. The original study records remain unchanged. Local calculation exports may include provider factors. Keep detailed exports outside the example package.

Without a local ecoinvent installation, saved mixes are read-only and the SCM calculation produces physical quantities only. Recalculating GWP uses a locally configured ecoinvent 3.12 cut-off database and EF v3.1 no LT climate change. All 13 study recipes use **Normal concrete mixing**. The app builds this operation per cubic metre from the local RoW 50 MPa concrete activity and the German medium-voltage electricity market. No separate mixing file is needed. No database or factor cache is installed by the examples.

For the eight production calculations as reported in the paper, follow the [paper reproduction instructions](../paper_cases/README.md). The reproduction script verifies the bundled source files and the selected case before calculation.

The bundled results use `figure_4_gwp_kg_co2e_per_kg` for SCMs and `figure_5` for mixtures. The app derives batch totals, strength indices and comparisons from the paper values without a database. Local calculations can differ slightly because of the precision used for grinding electricity and the carbonation supply inventory.


# Input material and calculated scope

Record format: `input-boundary-v2`. Material properties describe the material
entering the first selected operation. They do not add process burdens, supply
calculation parameters or convert descriptive particle sizes into F80/P80.

## Use in the workspace

1. In **Input material → Material at system entry**, select the **Material form**.
   Optionally record **Particle size**, **Moisture condition** and an
   **Additional description**. Include units and the measurement basis where
   relevant. Unreported properties can remain blank.
2. Use **Add characterization** for available TGA, XRD, XRF or other entry-material
   measurements. Enter the **Method** and **Result** for each measurement,
   including units where applicable. This feature does not upload or interpret
   measurement files.
3. Select operations and set calculation inputs. **Your selected pathway**
   shows the input material, selected operations and final product.
4. **Save project** permits incomplete material descriptions, including partially
   completed characterization rows. Reopening retains the recorded information.
   Formal calculation, new result export and creation of a reusable SCM require
   a material form; each characterization row that was added must have a method
   and result. Remove unused rows.
5. Results display the recorded material properties and scope actually calculated.
   Editing material metadata makes the displayed earlier result stale; calculate
   again to generate a matching record. Metadata edits alone do not change
   inventory quantities or GWP.
6. **Save as SCM material** calculates and stores a new immutable snapshot,
   including its material and scope record. Mixture results retain that SCM
   production record; SCM delivery calculated by the mixture remains separate.

## BOFS-AQU description example

This illustrates entry descriptions, not an executable replacement for the
frozen paper case or its process inputs. Moisture and characterization values
are left unfilled; they are not inferred from the word "powder".

```json
{
  "material_form": "powder",
  "particle_size": "<75 μm",
  "moisture_condition": "",
  "entry_state": "Supplier-provided ground BOFS powder.",
  "characterizations": []
}
```

These fields belong inside the request's `material` object. They do not
create a grinding operation or assign upstream burdens. The API also accepts
nonempty custom material-form terms. The UI offers common forms plus **Other**;
a saved custom term is retained when reopening it.

## API and records

- `GET /api/v1/calculation-schema` includes shared material field definitions.
- `POST /api/v1/boundary-preview` accepts a draft route and returns a
  `boundary_record`; it does not calculate inventory or access ecoinvent.
- Project save/read APIs retain the scalar material fields and the
  `characterizations` array of `{method, result, reference}` objects.
- Formal foreground calculation, foreground export, SCM LCIA, and SCM material
  creation validate the same material fields on the server.
- JSON records include `boundary_record`, with `declared` material properties
  and `computed` scope. CSV trace rows also retain the structured record.
- `computed.stage` distinguishes configured operations, calculated foreground
  and characterized SCM scope. The operation list comes from `processes`, not
  the decorative `flow_chart`.
- Inbound feedstock transport, CO2 supply freight and SCM delivery are recorded
  separately. Selected transport is not labelled included until characterized.

The historical waste-production burden rule remains fixed. No new economic
allocation or upstream burden calculation option is introduced. New projects do
not acquire an unexplained `A1-A3` boundary label.

## Existing data

SQLite migration adds empty scalar columns and an empty characterization list,
and creates a backup before altering an existing materials table. Compatible old
projects can be opened and completed; no material form is inferred from old text.

The former `pre_entry_processing` and `boundary_source` fields are optional
legacy metadata. Their separate input boxes have been removed. Existing values
are retained through opening, saving and exporting and appear in a collapsed
section in result records. They are not replaced with guessed declarations.

Old SCM and recipe snapshots and their hashes are not rewritten. Complete v1
SCM snapshots remain reusable in recipes under their original v1 requirements.
New v2 snapshots use the new material-form and characterization requirements.
An SCM snapshot without a complete supported record remains readable, but a
new snapshot is needed before using it in a new mixture calculation.

Material descriptions and automatic scope records do not establish process
completeness, equivalent product performance or comparability between routes.
Comparisons still require review of scope and product requirements.

## Validation

The test suite checks draft persistence, old-database migration, field types,
required-field validation across APIs, Unicode and multiline characterizations,
JSON/CSV records, unchanged quantities and GWP when only descriptions change,
immutable snapshots, v1 reuse, and separate production/delivery boundaries.
Background factors used in automated tests are synthetic; this validation does
not reproduce the paper's licensed ecoinvent results.

```sh
python -B -m unittest discover -s tests -v
```

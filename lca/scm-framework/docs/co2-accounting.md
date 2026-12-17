# CO₂ accounting

The framework keeps the CO₂ supply inventory, physical carbon quantities and
climate-accounting choice separate. Choosing C0, C1 or C2 selects a supply
inventory. It does not, by itself, establish who owns a climate benefit or what
would have happened to that CO₂ without use in the SCM route.

## Physical quantities and supply burdens

For externally supplied CO₂ in a carbonation operation:

- `M` is fresh external make-up CO₂ supplied to the operation.
- `U` is CO₂ retained at the process outlet.
- `V` is unrecovered CO₂ released by that operation.

The physical balance is `M = U + V`. These quantities are retained in every
accounting mode. Changing the accounting choice does not change energy demand,
water demand, equipment use or the physical carbon inventory. CO₂ released from
feedstock during thermal activation is a separate positive emission; it does not
receive an external-source credit. Consequently, a route that also has thermal
activation can have total CO₂ releases greater than `M - U`.

The supply options retain their existing inventories:

| Source | Supply inventory represented |
| --- | --- |
| C0 | Authored cement-kiln capture and conditioning inventory, including its listed transport |
| C1 | Chemical-industry by-product CO₂ provider and the listed transport |
| C2 | Merchant liquid CO₂ provider |

Provider names, activity identities and supply exchanges describe the selected
model. A cut-off or burden-free input is not proof of atmospheric origin, an
otherwise-vented counterfactual, additional capture, or unique ownership of an
avoided-emission claim. In particular, a merchant CO₂ market name does not identify
every physical source that supplies it.

## Common conditional source scenario

`source_avoided_once` applies the same declared counterfactual to C0, C1 and C2.
For a carbonation-only example, let `P` denote the other processing burdens and
`f_supply` the selected supply burden per kg of make-up CO₂. The scenario is:

```text
G = P + M × f_supply + V - M
  = P + M × f_supply - U
```

The implementation retains the positive release `V` and a separate `-M` accounting
term. It does not additionally subtract `U`. The source term is not a physical
negative CO₂ exchange. The `M` and `V` used for climate contributions follow the
route's burden-allocation basis; the explicitly reported physical quantities
remain before burden allocation.

This mode requires the complete declaration below in `lca_settings`:

```json
{
  "co2_source": "C1",
  "carbon_accounting": {
    "mode": "source_avoided_once",
    "credit_owner": "this_route",
    "counterfactual": "source_release_without_capture",
    "source_product_accounting": "reference_emissions_unchanged",
    "supply_credit": "not_included"
  }
}
```

These are modelling declarations, not facts verified by the software:

1. The supplied CO₂ would be released at its source without capture for this use.
2. The source's main-product account remains at the reference emissions. It does
   not also receive the same capture benefit.
3. This SCM route receives the specified source benefit once.
4. The selected supply inventory does not already contain a credit for that same
   supplied CO₂.

The API rejects unknown sources, missing declarations and
`supply_credit: "already_included"` in this mode. This prevents a contradictory
declared configuration; it is not an automated audit of all upstream ecoinvent
carbon flows. A positive aggregate supply factor also does not prove that no
credit is present within its upstream inventory. Evidence supporting the source,
reference and benefit allocation must be assessed separately for a study.

Holding `M`, `U`, `V`, other inputs and these declarations fixed provides a common
conditional comparison of C0/C1/C2 supply burdens. Under that controlled comparison,
the result difference is `M × (f_supply,A - f_supply,B)`. This is not a claim that
all three actual supply chains have the same carbon origin or satisfy the same
counterfactual in practice.

## Source responsibility and avoiding duplicate entries

Two carbon-transfer ledgers can describe the same physical releases:

- If the source excludes the transferred `M` from its air emissions, the receiving
  operation records its actual release `V`. Together they record `V`.
- If the source retains `M` as an emission, a complete receiving-side ledger with
  `+V` needs a corresponding `-M` transfer adjustment at the agreed location.
  Together the carbon terms are `M - M + V = V`.

A transfer adjustment corrects where an emission is accounted for. It must not be
claimed again as a second independent benefit. If a source has already reduced
its main-product emissions for the captured CO₂, or the supplied CO₂ factor already
contains the assigned credit, another full `-M` at the user would duplicate that
benefit. Conversely, retaining the source's full emission and adding `+V` without
an adjustment can duplicate releases across the combined accounts.

The common conditional mode fixes the responsibility convention through
`source_product_accounting: "reference_emissions_unchanged"`. It does not rewrite
the licensed source database or automatically reconcile arbitrary external
product footprints. Its negative result, when one occurs, is a result under that
declared reference and benefit allocation. It does not establish atmospheric
removal, additionality, permanent storage, or a full-life-cycle carbon-negative
product. Retention at the process outlet is reported separately.

## Other modes and historical records

| Mode | Treatment |
| --- | --- |
| `no_additional_source_credit` | Uses the selected supply and process inventories and direct releases; adds neither a separate source-avoidance term nor a retention credit |
| `source_avoided_once` | Applies the complete common declaration above to any supported C0/C1/C2 source |
| `c0_source_avoided_once` | Historical C0-only contract; accepts its original owner and counterfactual fields and remains restricted to C0 |
| `legacy_release_minus_storage` | Reproduces the earlier `P + M × f_supply + V - U` convention |

The no-additional-credit mode preserves any treatment already present in the
selected supply inventory. It is not a universal proof that source and receiving
accounts are consistent, and should not be interpreted as the only correct
attributional baseline without checking the source's carbon accounting. The
legacy mode is retained for reproduction; it does not establish the ownership or
reference needed for a source-avoidance claim.

New accounting records use `carbon-accounting-v2`. Missing accounting settings in
older inputs continue to resolve to the legacy convention. Reading a saved
project or SCM material does not insert the new common declaration, recompute its
score, alter its version, or replace its snapshot hash. New calculations and new
SCM materials receive their own records; the previous snapshots remain unchanged.

## Saved and exported information

Project settings retain the selected source and complete accounting declaration.
Foreground JSON exports carry the declared policy and version, with status
`declared_not_characterized`; they do not claim a calculated climate credit.
After LCIA, the accounting terms record the source, complete policy and version
alongside the provider resolution. SCM material snapshots and their history
entries retain the same information. A recipe retains the selected SCM snapshot
hash, source, policy, version and boundary with that ingredient's contribution.

SCM material snapshots and their climate contributions use a 1 kg dry-product
basis. The main LCA response's `physical_co2_*_kg` fields use the requested
functional unit and state that basis explicitly. Fields ending in
`_kg_co2e_kg` remain per kg; displaying a result for a larger functional unit must
scale those contributions once and must not rescale the already-normalized
physical fields. Switching source or accounting mode invalidates the displayed
result for export until the current inputs are calculated again.

## Methodological context

The distinction between an assigned counterfactual benefit and physical
atmospheric removal follows the discussion of multifunctionality and negative
results in [Müller et al., *A Guideline for Life Cycle Assessment of Carbon Capture
and Utilization*](https://www.frontiersin.org/journals/energy-research/articles/10.3389/fenrg.2020.00015/full).
The source-specific allocation issue is also discussed in [Müller et al., *The
carbon footprint of the carbon feedstock CO₂*](https://publications.rwth-aachen.de/record/795352/files/795352.pdf).
The [ecoinvent system-model documentation](https://support.ecoinvent.org/system-models)
describes the background cut-off allocation rules; selecting that background model
does not, on its own, establish the foreground counterfactual declared here.

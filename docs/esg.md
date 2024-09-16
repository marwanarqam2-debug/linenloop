# ESG reporting (sustainability II)

The `esg` command group reports on emissions the plant already
records. It does not record utility consumption or emission
factors of its own: batch metering quantities come from telemetry,
emission factors (grams CO2e per unit, with their source) from the
sustainability round, and this round adds the reporting layer --
definitions, scope categorisation, generated reports with
restatements, evidence packs, customer carbon statements,
science-based targets, assurance findings and a disclosure
checklist with sign-off.

All emission figures are integer milli-grams CO2e
(`total_grams_milli` and friends): metering quantities are
milli-units and factors are whole grams per unit, so the product
is exact and nothing is rounded inside an inventory. Kinds with
no factor in force are **unfactored** -- named, with their
quantities, never treated as zero-carbon. Kinds with no scope
mapping in force are **uncategorised** -- reported beside the
total, never defaulted into a scope.

## Definitions and scope categorisation

A report definition states its framework, consolidation boundary,
plant boundary (one plant, or explicitly `ALL`), included scopes
and methodology. There are no defaults for coverage choices.

```bash
linenloop --actor sam esg definition-add --code ESG-2027 \
  --name "Annual ESG report" --framework "GHG Protocol" \
  --boundary operational_control --plant NORTH --scopes 1,2,3 \
  --methodology "Metered batch quantities x operator factors in force on finish date"
```

Scope categorisation maps each recorded utility kind to a scope
and a category inside that scope, effective-dated like emission
factors, with the rationale stated. Recategorising is a new
mapping from a new date; earlier periods keep the categorisation
that was in force when their batches finished.

```bash
linenloop --actor sam esg scope-map-add --kind gas --scope 1 \
  --category stationary_combustion --effective-from 2027-01-01 \
  --rationale "boiler gas burned on site"
linenloop --actor sam esg scope-map-add --kind energy --scope 2 \
  --category purchased_electricity --effective-from 2027-01-01 \
  --rationale "grid electricity"
linenloop esg scope-categorise --period-start 2027-01-01 \
  --period-end 2027-01-31 --plant NORTH
```

`scope-categorise` lists every meter kind with its mapping, the
factors actually used in the period (value, source, effective
date) and its gaps; it exits 1 while any kind in the period is
unfactored or uncategorised. `inventory-preview` shows the period
inventory -- scope totals, excluded and uncategorised grams beside
the total, load, intensity -- without storing a report.

Categories are a closed vocabulary per scope: scope 1
`stationary_combustion`, `mobile_combustion`, `fugitive`,
`process`; scope 2 `purchased_electricity`, `purchased_steam`,
`purchased_heat`, `purchased_cooling`; scope 3
`purchased_goods`, `fuel_energy_related`, `upstream_transport`,
`waste_generated`, `business_travel`, `employee_commuting`,
`downstream_transport`, `end_of_life_treatment`, `other_upstream`,
`other_downstream`.

## Reports and restatements

```bash
linenloop --actor sam esg report-generate --code RPT-2027-01 \
  --definition ESG-2027 --period-start 2027-01-01 --period-end 2027-01-31
linenloop esg report-show RPT-2027-01
linenloop esg report-lines RPT-2027-01
```

Generating snapshots the inventory: scope totals, the included
total, excluded-scope and uncategorised grams, unfactored kinds by
name, load weight, batches, intensity in milli-grams per kg, and
one line per scope/category/kind/factor carrying the factor value,
source and effective date behind the figure. Textile disposal
mass and diversion for the period ride along as a memo (company
wide, from end-of-life records; no disposal emission factor is
invented, so disposals never enter the emissions total).

One version chain exists per definition and period. Correcting a
report is a restatement -- a new version with a stated reason that
supersedes the old one, which stays readable:

```bash
linenloop --actor sam esg report-restate RPT-2027-01 \
  --new-code RPT-2027-01-V2 --reason "water factor supplied late"
linenloop esg report-compare RPT-2027-01 --other RPT-2027-01-V2
```

Finalising a draft is gated: no unfactored or uncategorised
emissions, a sealed evidence pack, every active disclosure item
signed off, and no open major assurance findings. The refusal
names every gap at once.

```bash
linenloop --actor sam esg report-finalise RPT-2027-01 --on 2027-02-15
```

## Evidence packs

A pack pins the records a report rests on -- batch metering in
its boundary, report lines, the emission factors and scope
mappings behind them, generated documents, compliance evidence
metadata and textile disposals dated in the period -- each item
SHA-256 hashed over the record's canonical form, under one
manifest hash.

```bash
linenloop --actor sam esg pack-create --code PACK-1 --report RPT-2027-01
linenloop esg pack-completeness PACK-1
linenloop --actor sam esg pack-seal PACK-1 --on 2027-02-12
linenloop esg pack-verify PACK-1
```

Completeness gaps (unfactored kinds, uncategorised emissions, no
metering in the boundary, a generated document whose content no
longer matches its stored hash) block sealing unless an explicit
`--waiver` reason is recorded on the pack. `pack-verify`
recomputes every hash from the records as they now stand and
names anything changed or missing; it exits 1 on drift.

## Customer carbon statements

Wash batches are not customer-owned, so statements allocate a
report's included-scope total across customers by a stated basis:
actual linen weight delivered to each customer in the period
(`delivered_weight`) or collected from them (`collected_weight`),
from completed deliveries. Allocation is largest-remainder in
milli-grams, so statements sum to the report total exactly and no
gram is counted twice. One run per report enforces that
structurally; a restated report gets its own run. Customers with
no weight on the basis receive no statement and are named as
excluded. Each run stores its methodology note.

```bash
linenloop --actor sam esg statement-run --code STMT-2027-01 \
  --report RPT-2027-01 --basis delivered_weight
linenloop esg statement-list --run STMT-2027-01
linenloop esg statement-reconcile STMT-2027-01
```

## Science-based targets

A target states its scope set, base year, target year, reduction
in basis points against the base, and pathway (`linear` or
`compound`). The base-year figure is computed from the recorded
inventory for that year when `--base-grams-milli` is omitted --
refusing if unfactored or uncategorised emissions would shrink
the base -- or supplied explicitly; either way `--base-source`
names where it came from. `--plant` is a plant code or `ALL` and
is used for computed figures.

```bash
linenloop --actor sam esg target-add --code SBT-2037 \
  --name "Halve scope 1+2 by 2037" --scopes 1,2 --base-year 2027 \
  --base-source "assured 2027 inventory" --target-year 2037 \
  --reduction-bps 5000 --pathway linear --plant ALL
linenloop esg target-path SBT-2037
linenloop esg target-required SBT-2037
linenloop --actor sam esg target-progress-record SBT-2037 \
  --year 2028 --source "metered 2028" --plant ALL
linenloop esg target-progress SBT-2037
```

Path values are exact rational interpolation rounded once.
`target-required` states the linear milli-grams per year as an
exact fraction and the smallest whole-basis-point compound rate
whose path reaches the target. Progress records are computed from
records or explicit (`--actual-grams-milli`), always with a
source, and judged against the path; `target-progress` exits 1
when the latest year is off track, and reports the compound rate
now required from the latest actual.

## Assurance findings

Findings are raised against a report version with severity
(`major`, `minor`, `observation`), category, due date and named
raiser. Management responds with a response and action plan;
closing needs a closure note and at least one response, while
accepting a finding is a separate explicit outcome. Open major
findings block finalisation.

```bash
linenloop --actor assurer esg finding-add --code F-1 \
  --report RPT-2027-01 --severity major --category factor_provenance \
  --title "Gas factor source is operator-entered" \
  --detail "Trace the gas factor to its published source" \
  --raised-on 2027-02-05 --due-on 2027-02-20
linenloop --actor sam esg finding-respond F-1 \
  --response "Factor traced to supplier datasheet" \
  --action-plan "Attach datasheet to evidence pack" --due-on 2027-02-18
linenloop --actor rue esg finding-close F-1 --outcome closed \
  --on 2027-02-19 --note "Evidence accepted"
linenloop esg findings-overdue --as-of 2027-03-01
```

## Disclosure checklist

Checklist items belong to a definition and are written by the
operator against their framework reference; the software invents
no framework requirements. Each report is assessed item by item:
`complete` needs an evidence note, `not_applicable` needs a
rationale, and sign-off must come from someone other than the
assessor. Rejecting returns the item to in-progress with the
reason kept.

```bash
linenloop --actor sam esg disclosure-item-add --code DISC-305-1 \
  --definition ESG-2027 --framework-ref "GRI 305-1" \
  --requirement "Direct (scope 1) GHG emissions"
linenloop --actor sam esg disclosure-assess --report RPT-2027-01 \
  --item DISC-305-1 --status complete \
  --evidence-note "Scope 1 line in report" --on 2027-02-13
linenloop --actor rue esg disclosure-signoff --report RPT-2027-01 \
  --item DISC-305-1 --on 2027-02-14
linenloop esg disclosure-checklist --report RPT-2027-01
```

## Overview and trend

`overview` summarises a period in one place -- inventory by scope
with shares and gaps, reports by status, open findings by
severity, sealed packs, disclosure sign-off progress and active
targets with their latest on-track state. `trend` breaks the same
inventory into calendar months, labelling partial edge months.
Both exit 1 while the period carries unfactored or uncategorised
emissions.

```bash
linenloop esg overview --period-start 2027-01-01 \
  --period-end 2027-01-31 --plant NORTH --scopes 1,2,3
linenloop esg trend --period-start 2027-01-01 \
  --period-end 2027-03-31 --plant NORTH --scopes 1,2,3
```

Exit codes follow the house contract: 0 answered, 1 negative or
partial answer (gaps, drift, off-track, overdue, unsigned), 2
unusable input or state (bad scope set, duplicate code, missing
actor, finalisation gates unmet).

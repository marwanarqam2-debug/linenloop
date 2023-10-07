# Textile science

Until this round an item's fabric was a free-text label and its wash
program a name. The `textile` command group makes the engineering
explicit: what each cloth is, what it tolerates, whether a wash
recipe respects those limits, how the cloth measures in the lab, when
repair stops paying, and whether design changes moved the failure
rate they promised to move.

Quantities follow the house rules: money is integer USD cents, fibre
shares and rates are basis points, pH and colourfastness grades are
tenths (pH 11.0 is `110`, grade 4.5 is `45`).

## Fabric specifications

A spec is a versioned record for one item: fibre blend (must sum to
100%), weave, GSM, thread count, finishes, and the wash limits other
checks measure against — maximum temperature, pH window, chlorine and
peroxide permission, alkali dose cap, duration cap, mechanical-action
limit — plus lab tolerances (shrinkage, colourfastness, tensile
strength) and expected life in washes.

```bash
linenloop textile spec-add --code SPEC-1 --item SHT-Q \
  --blend cotton=60,polyester=40 --weave percale --gsm 140 \
  --effective-from 2027-01-01 --finishes sanforised,softener
linenloop textile spec-approve SPEC-1 --on 2027-01-02
linenloop textile spec-current --item SHT-Q --as-of 2027-03-01
```

Drafts gate nothing. Approving a version supersedes the item's
previously approved spec, closing its window the day before the new
version takes effect, so `spec-current --as-of` answers with the cloth
in service on that date. `spec-clone` drafts the next version from an
existing spec with named changes; `spec-compare` shows the deltas.
`coverage-gaps` (exit 1 when any) lists active items washing
uncharacterised, and `contract-exposure` names the contracts that
promise them.

## Wash programmes and compatibility

A programme is a physical recipe — temperature, pH, duration,
mechanical action, chemical doses in ml per kg — attached to one of
the existing wash program names.

```bash
linenloop textile programme-add --code PROG-STD --name Standard \
  --wash-program standard --temp-c 55 --ph-tenths 100 \
  --chemicals detergent=8,alkali=10,peroxide_bleach=5
linenloop textile check --code CHK-1 --spec SPEC-1 --programme PROG-STD
linenloop textile batch-check --batch B-1 --as-of 2027-02-01
```

`check-preview` evaluates without persisting; `check` records the
verdict and every violation with severity. Severity scales with how
far past a limit the recipe sits: a degree or two hot is a minor
warning (verdict `warn`), chlorine on cloth that forbids it is
critical (verdict `fail`). Exit code is 1 unless the verdict is
`pass`. `matrix`, `programme-rank` and `programme-risks` compare every
approved spec against every active programme; `batch-check` measures
a real batch's items against the programmes described for its wash
program, treating a missing spec as a major violation.

## Laboratory gates

Lab tests measure one property against the spec tolerance and compute
their verdict at recording time, with signed headroom: shrinkage
(warp/weft basis points), colourfastness grade, tensile strength, and
measured GSM within five percent of spec. A test may pin to a wash
batch the item actually rode in; `batch-gate` is the release verdict
for that load (no tests is `warn`, not `pass`). Recording a failing
test exits 1 — the row is evidence, the exit code is the alarm.

`lab-trend` fits a least-squares slope per 30 days per spec and kind,
so drift towards a tolerance shows before it becomes failure;
`lab-alerts` collects failing or worsening trends and `retest-due`
lists approved specs whose lab evidence is stale or missing.

## Repair versus replace

`assess` prices both options over the washes the piece has left:
repair costs its bench bill now; replacement costs the new piece
minus the discounted residual value of the life beyond the horizon.
Within five percent of replacement value the answer is `marginal` and
the bench decides; `replace` exits 1. Inputs derive from records
where possible — a piece tag supplies item and wash age, a repair
order supplies the observed unit repair cost, expected life comes from
the approved spec or the piece life rule. `break-even` and
`sensitivity` show how fragile the answer is; `fleet-economics` and
`replacement-wave` size the liability sitting in tagged pieces.

## Wear, programme economics and care labels

`wear` scores a recipe's aggressiveness (heat, pH distance from
neutral, mechanical action, bleach, alkali, duration) and projects
cloth life under it, capped at twice the rated life; combined with
utility and chemical cost it gives total cost per wash including
replacement amortisation. `compare-programmes` ranks programmes
compatible-first, then cheapest, keeping refused pairings visible with
their verdict. The constants are stated model assumptions in
`textile_wear.py`; the lab trend is where the plant checks them.
`care-label` derives customer guidance from the spec — label
temperature rounds the spec maximum down to a standard care
temperature, bleach and iron guidance follow permissions and the
dominant fibre — so the label never promises more than the record.

## Design feedback

`failures` joins inspection defects into a severity-weighted Pareto
per item; `field-signals` adds repair-bench condemnation and lab
failure rates. A design proposal commits to a baseline failure rate
and a target, moves `proposed → under_review → approved →
implemented → measured`, and attaches real inspections, repair orders
or lab tests as evidence. Measuring derives the rate from inspections
since implementation when the failure mode is a defect category, or
takes a supplied rate; the outcome (`improved`, `no_change`, `worse`),
improvement and target-met flag are computed, not typed.
`proposal-impact` sizes defects avoided per year; `pipeline`,
`top-failures` and `design-outcomes` summarise the loop.

## Digests

`digest`, `item-card`, `review` (one period across every record type)
and `risk-register` (uncovered items, refused pairings, stale specs,
unmeasured proposals, severity first) join the tables above. Counts
are computed from the records, never cached.

Schema v35, export v32. Doctor checks (`textile_*`) verify blends sum
to the whole cloth, one approved spec per item, check verdicts agree
with their violations, lab headroom signs, assessment arithmetic and
proposal measurement coherence.

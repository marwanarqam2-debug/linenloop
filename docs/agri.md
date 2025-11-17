# Agri: farm and food-production laundry

The `agri` command group serves holdings whose laundry follows the
season: harvest crews in overalls, high-care food halls changing
whites twice a day, a fortnight where demand quadruples, garments
coming back heavy with soil, and a hostel full of beds to make.
It records holdings and sites, seasonal cohorts and their garment
issues, hygiene programmes by zone with audit checks, harvest
peak plans, soil grading charges, and accommodation linen.

Money is integer USD cents; every rate and ratio is basis points
(8000 bps is 80% replacement value, a 35000 bps uplift is a peak
3.5x above base). Money flags are named in cents
(`--unit-price-cents`) so every figure is reproducible to the
cent from the command line. Customer references are coded strings
validated in the domain, not foreign keys. Area is centi-hectares
so no float enters. Exit 1 is the negative answer — a programme
not compliant on the day asked, a failed audit, a peak plan
approved with a shortfall, an overview with work outstanding.
Dates decisions depend on are explicit flags; nothing reads the
clock. Mutations need `--actor` (or `LINENLOOP_ACTOR`), and
write-offs, corrective closes, peak approvals and soil decisions
are second-person: the originator never decides their own item.

## Holdings, sites, cohorts

A holding is the contracting farm business; a site is one place
under it, with a worker capacity every later headcount is bounded
by. A cohort is one seasonal crew at one site — one live cohort
per site, season and span, so two crews cannot double-book the
same packhouse — with a sets-per-worker garment allowance.

```bash
linenloop --actor sam agri holding-add --code HLD-1 \
  --name "Fenland Growers" --customer FARM-01 --region Fenland \
  --kind mixed
linenloop --actor sam agri holding-status HLD-1 --status active
linenloop --actor sam agri site-add --code SITE-PACK \
  --holding HLD-1 --name "North packhouse" --kind field_packhouse \
  --worker-capacity 120 --area-centihectares 45000
linenloop --actor sam agri cohort-add --code COH-HARVEST \
  --site SITE-PACK --name "Harvest crew" --season 2027-harvest \
  --starts-on 2027-06-01 --ends-on 2027-09-30 --headcount 60 \
  --sets-per-worker 3
linenloop --actor sam agri cohort-status COH-HARVEST --status active
```

## Garment issues, returns, losses

Garments are issued against an active cohort, never more of one
kind than headcount times allowance. Returns and losses are
cumulative; the lost charge is the replacement share of the
cumulative lost value, recomputed from the total so instalments
cannot drift a cent. Closing with a lost charge is second-person
against whoever issued the garments, and a cohort completes only
when every issue against it is closed.

```bash
linenloop --actor sam agri issue-add --code ISS-1 \
  --cohort COH-HARVEST --garment overalls --quantity 180 \
  --unit-price-cents 2500 --issued-on 2027-06-01 \
  --replacement-bps 8000
linenloop --actor sam agri issue-return ISS-1 \
  --returned-quantity 170 --lost-quantity 10 --on 2027-09-28
linenloop --actor jo agri issue-close ISS-1 --on 2027-09-29
```

## Hygiene programmes and audits

A programme is one zone's promise: wearers, garment, changes per
day, operating days, unit price, audit interval and pass
threshold. Zones carry minimum change frequencies — high-care
and cooked zones at least twice daily, allergen and sterile
three times — and a programme below its zone minimum is refused
at creation. `demand-check` answers pieces, cost and compliance
for a day or span.

```bash
linenloop --actor sam agri programme-add --code PRG-HC \
  --site SITE-FOOD --name "High-care whites" --zone high_care \
  --garment aprons --wearers 40 --changes-per-day 2 \
  --unit-price-cents 350 --starts-on 2027-01-01 \
  --ends-on 2027-12-31 --operating-days-per-week 6 \
  --pass-threshold-bps 9000 --audit-interval-days 30
linenloop --actor sam agri programme-status PRG-HC --status active
linenloop agri demand-check PRG-HC --on 2027-03-01 --days 6
```

An audit records checks passed of checks total and derives the
score in basis points; the threshold is snapshotted so tightening
a programme never rewrites a verdict. A failure lands in
corrective action with a due date and closes only second-person
against the auditor, with a note saying what changed.

```bash
linenloop --actor sam agri audit-record --code AUD-1 \
  --programme PRG-HC --audited-on 2027-03-01 --checks-total 20 \
  --checks-passed 17 --corrective-due-on 2027-03-15  # exit 1
linenloop --actor jo agri audit-close AUD-1 --on 2027-03-10 \
  --note "extra change station fitted"
```

## Harvest peak plans

A plan states base and peak daily pieces (uplift derived, never
typed in) and the total capacity the laundry can give the holding
across the period. Week lines carry the forecast. Approval is
second-person and apportions the lesser of capacity and forecast
across weeks pro-rata with largest remainder, so allocated pieces
sum to capacity exactly and each week's shortfall is stated
before the harvest, not during it.

```bash
linenloop --actor sam agri plan-add --code PEAK-1 \
  --holding HLD-1 --name "Harvest peak 2027" --season 2027-harvest \
  --period-start 2027-07-01 --period-end 2027-08-31 \
  --base-daily-pieces 2000 --peak-daily-pieces 9000 \
  --capacity-pieces 500000
linenloop --actor sam agri plan-line-add --plan PEAK-1 \
  --week-start 2027-07-05 --forecast-pieces 100001
linenloop --actor jo agri plan-approve PEAK-1 --on 2027-06-15
linenloop --json agri plan-show PEAK-1
```

## Soil and contamination grading charges

Garments come back graded — light, moderate, heavy, grease,
chemical, biohazard — each priced per piece, one line per grade.
Assessing fixes base, the basis-point surcharge rounded once,
and splits the surcharge back across grades pro-rata to base
with largest remainder, so line totals sum to the charge total
to the cent. Approval or waiver is second-person against the
assessor; a waived charge keeps its assessed figures.

```bash
linenloop --actor sam agri charge-add --code SOIL-1 \
  --site SITE-PACK --name "Harvest soil" --surcharge-bps 1250
linenloop --actor sam agri charge-line-add --charge SOIL-1 \
  --grade heavy --pieces 57 --rate-cents 333
linenloop --actor sam agri charge-assess SOIL-1 --on 2027-08-01
linenloop --actor jo agri charge-decide SOIL-1 \
  --decision approved --on 2027-08-02
```

## Seasonal accommodation linen

A block is beds, sets per bed, changes per week and a unit price.
Occupancy is recorded week by week — never more occupied beds
than the block has — and each week's pieces and charge are
derived, never typed in. Block totals are the sum of its weeks,
so a season invoice reconciles to the weeks somebody slept there.

```bash
linenloop --actor sam agri block-add --code BLK-1 \
  --site SITE-PACK --name "Harvest hostel" --beds 60 \
  --unit-price-cents 180 --starts-on 2027-06-01 \
  --ends-on 2027-09-30 --sets-per-bed 2 --changes-per-week 2
linenloop --actor sam agri block-status BLK-1 --status active
linenloop --actor sam agri block-week-add --block BLK-1 \
  --week-start 2027-06-07 --occupied-beds 50
linenloop agri overview --as-of 2027-06-20
```

`overview` is the readiness digest: live holdings, cohorts and
headcount, outstanding garments and lost charges, corrective
audits, peak shortfall, soil charges awaiting a decision, and
bed occupancy. The doctor (`health`/`doctor`) checks the round's
invariants: cohort capacity and overlap, issue allowance and
write-off rules, zone minimums, audit arithmetic, peak
apportionment, soil reconciliation and accommodation totals.

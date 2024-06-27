# Catering: restaurant linen, chef wear, hygiene, group billing

The `catering` group covers the food-and-beverage vertical: standing
daily-service linen programmes for restaurant sites, personalised
chef wear, hygiene audits with corrective actions, grease/soil
grading that drives the wash programme, loss and breakage per site,
seasonal menu-change demand, and central billing for multi-site
restaurant groups. It builds on the existing customers, sites,
items, wearers and contracts; banqueting events stay in
`hospitality`, plant quality inspections stay in `quality`, and
invoicing stays in `billing` — a billing run here prepares the
central split, it does not issue an invoice.

Money is USD integer cents (decimal strings at the CLI), shares and
multipliers are basis points, and pieces are integers. Nothing has
a silent default: covers, par days, shares, thresholds, liability
shares and discounts are stated or the command refuses (exit 2).
Exit 1 is a finding: under-issued service, missing pieces, overdue
chef exchanges or corrective actions, a non-pass audit, heavy soil,
disputed losses, an incomplete group split, a scorecard with
attention items.

## Programmes and par

A programme is one site's daily set. Par is derived, never typed:
`ceil(covers x milli-pieces-per-cover / 1000) x par days`, then the
line buffer, ceiling-rounded again.

```sh
linenloop catering programme-add PROG-1 --customer RST-01 --site main \
  --name "Daily service" --style casual --covers 100 --par-days 3 \
  --weekdays mon,tue,wed,thu,fri,sat --starts-on 2027-01-04
linenloop catering programme-line-set PROG-1 --item TBL-1 --role table \
  --milli-per-cover 500 --buffer-bps 1000
linenloop catering programme-line-set PROG-1 --item NAP-1 --role table \
  --milli-per-cover 1500 --buffer-bps 0
linenloop catering programme-status PROG-1 --status active
linenloop catering programme-par PROG-1
```

Activation requires at least one table line. Lines change only
while draft or paused; covers can be restated (with a reason) at
any time and par follows. Roles are `table`, `kitchen`, `bar`,
`service`, each guarded to plausible item categories. An optional
`--contract` must belong to the same customer and site.

## Daily service

```sh
linenloop catering service-day-record SD-1 --programme PROG-1 \
  --on 2027-01-04 --covers 90 --issued 175
linenloop catering service-day-close SD-1 --soiled 168 --clean 4 --missing 3
linenloop catering service-days --programme PROG-1
```

Recording snapshots the expected table pieces at the actual cover
count; closing requires soiled + clean + missing to equal issued.
A day must fall on a service weekday, and a programme has one day
record per date.

## Chef wear

Assignments bind an existing wearer to a uniform item, size, set
count and exchange cycle; personalisation text marks sets that
cannot return to the pool.

```sh
linenloop catering chef-assign CHEF-1 --customer RST-01 --site main \
  --wearer W-ANA --item JKT-1 --role head_chef --size M --sets 5 \
  --cycle-days 7 --starts-on 2027-01-04 \
  --personalisation "Ana - Head Chef" --programme PROG-1
linenloop catering chef-exchange CHEF-1 --on 2027-01-11 --soiled 4 --clean 5
linenloop catering chef-overdue --as-of 2027-01-20
linenloop catering chef-size CHEF-1 --size L --reason refit
```

A short return names the missing sets and prices them at the
item's replacement cost. One live assignment per wearer and item;
size changes go through `chef-size` with a reason.

## Hygiene audits

```sh
linenloop catering hygiene-audit-add HYG-1 --customer RST-01 --site main \
  --auditor Ivy --scheduled-on 2027-02-01 --threshold-bps 8000
linenloop catering hygiene-item-add HYG-1 --category storage \
  --label "Clean linen separated" --max-points 40 --critical
linenloop catering hygiene-start HYG-1 --on 2027-02-01
linenloop catering hygiene-score HYG-1 --item-id 1 --score 40
linenloop catering hygiene-complete HYG-1 --on 2027-02-01
linenloop catering hygiene-action-add HYG-1 \
  --description "Separate clean store" --owner Ana \
  --due-on 2027-02-10 --severity critical
linenloop catering hygiene-action-status HYG-1 --action-id 1 \
  --status done --on 2027-02-09
linenloop catering hygiene-overdue --as-of 2027-02-15
linenloop catering hygiene-reaudit HYG-1 --new-code HYG-2 \
  --within-days 14 --auditor Ivy
```

Every item must be scored before completion, deductions need
evidence, and a zero on a critical item fails the audit outright.
Within 1000 bps below the threshold is `conditional`; below that,
`fail`. Conditional and failed audits schedule a re-audit that
copies the checklist. Corrective actions move
`open -> done -> verified`.

## Soil grading

```sh
linenloop catering soil-assess SOIL-1 --programme PROG-1 --item KIT-1 \
  --on 2027-02-01 --pieces 200 --score 60 --grade heavy
linenloop catering soil-apply SOIL-1
linenloop catering soil-list --programme PROG-1
```

Grades tile the 0-100 soil score (`light`, `medium`, `heavy`,
`grease_caked`) and map to a wash programme, extra chemistry
(ml/piece) and a surcharge in bps of rental. Applying the newest
assessment writes the wash override onto the programme line.

## Loss and breakage

```sh
linenloop catering loss-report LOSS-1 --programme PROG-1 --item NAP-1 \
  --kind lost --quantity 10 --occurred-on 2027-02-01 \
  --discovered-on 2027-02-03 --charge-bps 5000
linenloop catering loss-status LOSS-1 --status confirmed
linenloop catering loss-status LOSS-1 --status charged
linenloop catering loss-summary --customer RST-01 --site main \
  --period-start 2027-02-01 --period-end 2027-02-28
```

The charge is quantity x replacement cost at report time x the
stated liability share, snapshotted. Events move
`reported -> confirmed -> charged`, with `disputed`/`waived`
(reason required) as side exits. The summary rates loss against
pieces actually issued on service days.

## Menu seasons

```sh
linenloop catering season-add SEA-1 --programme PROG-1 --name Terrace \
  --style terrace --starts-on 2027-06-01 --ends-on 2027-06-30 \
  --covers-multiplier-bps 12000
linenloop catering season-line-set SEA-1 --item NAP-1 --multiplier-bps 15000
linenloop catering season-status SEA-1 --status active
linenloop catering season-forecast --programme PROG-1 \
  --period-start 2027-05-31 --period-end 2027-06-02
```

Active seasons for one programme may not overlap. Forecast days
without a season are stated as base covers, not smoothed over.

## Groups and central billing

```sh
linenloop catering group-add GRP-1 --name "Bistro group" \
  --billing-customer RST-01 --fixed-fee 100.00
linenloop catering group-member-add GRP-1 --customer RST-01 --site main \
  --share-bps 6000 --joined-on 2027-01-01
linenloop catering group-member-add GRP-1 --customer RST-02 --site north \
  --share-bps 4000 --joined-on 2027-01-01
linenloop catering group-split-preview GRP-1 --amount 100.01
linenloop catering billing-run-create BILL-1 --group GRP-1 \
  --period-start 2027-01-04 --period-end 2027-01-10 --discount-bps 500
linenloop catering billing-run-show BILL-1
linenloop catering billing-run-finalise BILL-1
linenloop catering site-scorecard --customer RST-01 --site main \
  --period-start 2027-01-01 --period-end 2027-01-31
```

A site belongs to one active group; shares must sum to 10000 bps
before money splits — a 97% split is refused, never normalised. A
billing run prices each member site's active programmes (derived
daily cost x service days in period), applies the stated discount
to usage, splits the fixed fee by shares, and allocates by
cumulative rounding so site lines sum to the central total to the
cent. Finalised runs block overlapping periods for the group. The
scorecard gathers par, missing rate, latest hygiene outcome, open
actions, overdue chef exchanges, heavy-soil share and loss money,
with undefined rates stated as null.

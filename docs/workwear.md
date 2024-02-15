# Industrial workwear

The `workwear` group covers four things that share the wearer
record: PPE compliance, garment personalisation, locker/wardrobe
management, and laundry-at-home versus rental cost models. Wearers,
fitting profiles and size exchanges already exist (see the `wearer`
group); workwear builds on them and never duplicates them. Money is
USD cents internally and decimal amounts on the command line;
fractional cents are refused. Dates are explicit arguments:
compliance is judged at the date you state, never at an assumed
today. Exit codes follow the usual contract: `0` answered, `1`
negative answer (non-compliant, inspections due, escalations open),
`2` unusable input.

## PPE compliance

A category states the protection kind, its inspection interval,
its maximum service life and whether a fit test must be current.
A requirement states which wearers need how many: scoped to a
customer, optionally narrowed to a site, contract and/or
department, over an effective date range. Overlapping active
requirements for the same scope are refused.

```bash
linenloop --db plant.db --actor sam workwear ppe-category-add \
  --code RESP --name Respirator --body-area respiratory \
  --inspection-interval-days 90 --max-service-days 1095 --requires-fit-test
linenloop --db plant.db --actor sam workwear ppe-requirement-add \
  --code REQ-RESP --customer IND-01 --category RESP --min-quantity 1 \
  --effective-from 2027-01-01 --site plant-a
```

Assets are individual units. Expiry is explicit or derived from
the category service life; if neither exists the asset is refused.
An explicit expiry later than the service-life ceiling is refused.
Issuing expired, inspection-overdue or quarantined PPE is refused,
as is issuing to a wearer who has left.

```bash
linenloop --db plant.db --actor sam workwear ppe-asset-add \
  --code RESP-001 --category RESP --manufactured-on 2027-01-01
linenloop --db plant.db --actor sam workwear ppe-issue \
  --code ISS-1 --asset RESP-001 --wearer W-1 --issued-on 2027-01-10
linenloop --db plant.db --actor sam workwear ppe-fit-test \
  --code FIT-1 --wearer W-1 --category RESP --tested-on 2027-01-05 \
  --expires-on 2028-01-05 --result pass --method quantitative
linenloop --db plant.db --actor sam workwear ppe-return ISS-1 \
  --returned-on 2027-04-03 --condition serviceable
```

Return condition drives the asset's next state: serviceable to
stock, damaged/contaminated to quarantine, expired to retired.
Inspections move the next-due date by the category interval from
the inspection date, capped at expiry; a fail quarantines the
asset and must name the defect, and quarantine ends only on a
passing inspection.

Compliance counts an asset only when it is issued to the wearer,
unexpired and not overdue for inspection, plus a current passing
fit test where the category requires one (the latest test
decides). Problems are named: `missing`, `expired`,
`inspection_overdue`, `fit_test`.

```bash
linenloop --db plant.db --actor sam workwear ppe-compliance \
  --wearer W-1 --as-of 2027-02-01
linenloop --db plant.db --actor sam workwear ppe-site-compliance \
  --customer IND-01 --site plant-a --as-of 2027-02-01
linenloop --db plant.db --actor sam workwear ppe-inspection-due \
  --as-of 2027-04-02 --within-days 14
```

The escalation sweep opens one escalation per problem with a
severity (expired is critical, missing high, inspection/fit-test
medium) and a due date from your stated grace period. Re-running
the sweep reports already-open escalations instead of duplicating
them. Escalations are acknowledged, resolved or waived, the last
two only with a stated resolution and date.

```bash
linenloop --db plant.db --actor sam workwear ppe-escalate \
  --customer IND-01 --as-of 2027-02-01 --grace-days 7
linenloop --db plant.db --actor sam workwear ppe-escalations --status open
linenloop --db plant.db --actor sam workwear ppe-escalation-decide ESC-0001 \
  --status resolved --resolution "reissued RESP-009" --resolved-on 2027-02-05
```

## Garment personalisation

A spec is the agreed artwork for one customer: method
(embroidery, print, heat transfer, woven label), placement, size,
colour codes, maximum text length, setup price and unit price. It
starts as a draft and is approved by someone other than its
creator; only active specs take orders, and retiring a spec with
open orders is refused.

```bash
linenloop --db plant.db --actor sam workwear spec-add \
  --code LOGO-1 --customer IND-01 --name "Chest logo" \
  --method embroidery --placement left_chest --width-mm 80 --height-mm 40 \
  --colours NAVY,WHITE --max-chars 20 --setup 25.00 --unit 4.50
linenloop --db plant.db --actor pat workwear spec-approve LOGO-1
```

An order is against one spec and one item; the customer comes from
the spec. Lines name the piece and/or wearer and the exact text.
A named piece is exactly one garment, must be the order's item,
and cannot sit on two open orders. Submission freezes the total
(setup once plus unit price per garment); approval and rejection
are second-person decisions, rejection and cancellation need a
reason, and completion states its date.

```bash
linenloop --db plant.db --actor sam workwear order-create \
  --code ORD-1 --spec LOGO-1 --item JKT-01 --due-on 2027-02-01
linenloop --db plant.db --actor sam workwear order-line ORD-1 \
  --text Ada --wearer W-1
linenloop --db plant.db --actor sam workwear order-submit ORD-1
linenloop --db plant.db --actor pat workwear order-approve ORD-1
linenloop --db plant.db --actor sam workwear order-produce ORD-1
linenloop --db plant.db --actor sam workwear order-complete ORD-1 \
  --completed-on 2027-01-25
```

## Lockers and collection rounds

A bank is a run of lockers at one site. Lockers are generated in a
stated run or added singly; clean and soiled compartments are
distinct kinds. A wearer holds at most one locker of each kind per
site, and must work at the bank's site.

```bash
linenloop --db plant.db --actor sam workwear bank-add \
  --code BANK-C --customer IND-01 --site plant-a --name "Clean bank"
linenloop --db plant.db --actor sam workwear locker-generate \
  --bank BANK-C --prefix CLN --first-number 1 --count 24 \
  --compartment-kind clean --capacity-pieces 10
linenloop --db plant.db --actor sam workwear locker-assign \
  --code ASG-1 --locker CLN-01 --wearer W-1 --assigned-on 2027-01-10
linenloop --db plant.db --actor sam workwear locker-occupancy --bank BANK-C
```

A collection round visits lockers at one site. Each line is one
locker and one kind of work — collect soiled, deliver clean,
inspect — and the kind must match the compartment. Completing a
line states the actual count, so variance is measured; a skipped
line states its reason. A round completes only when every line is
settled. Occupancy is assigned over usable lockers, floored, with
out-of-service lockers excluded from the denominator and reported
beside it.

```bash
linenloop --db plant.db --actor sam workwear round-create \
  --code RND-1 --customer IND-01 --site plant-a --scheduled-on 2027-01-13
linenloop --db plant.db --actor sam workwear round-line RND-1 \
  --locker SOL-01 --kind collect_soiled --planned-pieces 5
linenloop --db plant.db --actor sam workwear round-line-complete RND-1 \
  --locker SOL-01 --kind collect_soiled --actual-pieces 4
linenloop --db plant.db --actor sam workwear round-complete RND-1 \
  --completed-on 2027-01-13
linenloop --db plant.db --actor sam workwear locker-release ASG-1 \
  --released-on 2027-02-01
```

## Laundry-at-home versus rental economics

A cost model is every input the comparison needs, stated by the
operator as JSON integers — cents, counts, milli-washes per set
per week, basis points. Nothing is defaulted and floats are
refused. Arithmetic is exact rational; cents are rounded half-up
once, when a total is presented, and exact fractions are reported
beside the rounded values.

Per wearer per week: home is sets × washes × per-wash cost
(water, energy, detergent, machine, labour, garment amortisation)
plus admin; rental is sets × rental price plus delivery shared
over wearers plus expected loss. Break-even answers both
directions: the washes per week at which home stops being cheaper,
and the workforce size at which rental's fixed delivery cost pays
off — or a stated always/never when the lines do not cross.
Sensitivity varies one input by stated basis-point deltas.
Scenarios persist named integer overrides against an active model
with their totals and winner, so a comparison shown to a customer
can be reproduced.

```bash
linenloop --db plant.db --actor sam workwear model-create \
  --code MODEL-1 --name "Forge comparison" --customer IND-01 \
  --params '{"wearers": 50, "sets_per_wearer": 5,
    "washes_per_week_milli": 2000, "horizon_weeks": 52,
    "garment_purchase_cents": 6000, "garment_life_washes": 100,
    "home_water_cents": 10, "home_energy_cents": 20,
    "home_detergent_cents": 5, "home_machine_cents": 15,
    "home_labour_minutes": 12, "home_labour_rate_cents": 1200,
    "home_admin_cents_per_week": 100,
    "rental_cents_per_set_week": 300, "delivery_cents_per_week": 20000,
    "replacement_cents": 6000, "loss_bps_per_year": 500}'
linenloop --db plant.db --actor sam workwear evaluate MODEL-1
linenloop --db plant.db --actor sam workwear break-even MODEL-1
linenloop --db plant.db --actor sam workwear sensitivity MODEL-1 \
  --field rental_cents_per_set_week --deltas=-1000,0,1000
linenloop --db plant.db --actor sam workwear model-activate MODEL-1
linenloop --db plant.db --actor sam workwear scenario-create \
  --code SCN-1 --model MODEL-1 --label "Double workforce" \
  --overrides '{"wearers": 100}'
```

# Construction and trades laundry

The `construction` command group runs the builder's side of the
counter: site workwear programmes issued to worker codes, tool and
plant hire, subcontracted laundry, welfare-unit servicing and
PPE-for-trades compliance. It builds on the records the plant
already keeps -- customers, plants and catalogue items -- and adds
the shapes none of those have: a crew of a trade on a site, soil
and contamination classes that price the wash, an exchange cadence
that is a site promise, and settlements that split to the cent.

Money is integer USD cents; surcharges, defect rates, retentions
and shares are basis points. Money flags are named in cents
(`--daily-rate-cents`, `--total-cents`) so a charge is reproducible
to the cent from the command line. Nothing here moves money:
settlements record what is owed, for invoicing elsewhere. Where
money settles, segregation of duties applies -- the settler may not
be the creator, inspector or checker of the thing being settled.

## Sites, crews and worker codes

A site belongs to a customer (the builder), is served by a plant,
and states its phase (`groundworks`, `structure`, `fitout`,
`commissioning`, `maintenance`), default soil class and exchange
cadence in days. Crews are the trades on the site with a headcount;
workers are known by worker code, with a garment size and a PPE
profile (`standard`, `hi_vis`, `respirator`, `harness`). A site
cannot complete while garments are still out on it.

```bash
linenloop --actor sam construction site-add --code SITE-1 \
  --customer BLD-01 --name "Tower A" --starts-on 2027-01-01 \
  --plant NORTH --phase structure --soil-class standard \
  --exchange-cadence-days 7
linenloop --actor sam construction site-activate SITE-1
linenloop --actor sam construction crew-add --code CRW-EL \
  --site SITE-1 --trade electrical --name Sparks --headcount 7
linenloop --actor sam construction worker-add --code W-001 \
  --crew CRW-EL --name Wren --garment-size L --ppe-profile respirator
```

## Garment issues and exchange cadence

An issue books whole garments to a worker code at the item's rental
charge, snapshotted with its replacement value. The soil class
prices the wash: `light` adds nothing, `standard` 5%, `heavy` 15%
and `contaminated` 40% of the base charge. Contaminated soil is
refused to a worker whose PPE profile is not `respirator`. The due
date is the site cadence from issue; `exchange-due` lists open
issues past it and exits 1 when any are overdue.

Returns may be partial. Each return prices its own slice exactly:
base for the pieces back, the soil surcharge on that base, a late
charge of a tenth of the unit charge per late piece-day capped at
the base, and replacement value for pieces declared lost. The
issue charge is always the sum of those named components.

```bash
linenloop --actor sam construction garment-issue --code ISS-1 \
  --worker W-001 --item OVR-1 --quantity 5 --issued-on 2027-02-01 \
  --soil-class heavy
linenloop construction exchange-due --as-of 2027-02-10
linenloop --actor sam construction garment-return ISS-1 \
  --returned-on 2027-02-10 --returned-quantity 4 --lost-quantity 1
```

## PPE-for-trades compliance

A PPE check records one kind (`hi_vis`, `helmet`, `gloves`,
`boots`, `respirator`, `harness`) for one worker with an expiry
and a pass/fail result. Compliance is the latest check per active
worker: a later fail overrides an earlier pass, an expired pass is
non-compliant, and a worker never checked is named, not invisible.
`ppe-compliance` exits 1 when any worker is non-compliant.

```bash
linenloop --actor sam construction ppe-check --code PPE-1 \
  --worker W-001 --ppe-kind respirator --checked-on 2027-01-15 \
  --expires-on 2027-07-15
linenloop construction ppe-compliance --as-of 2027-02-01 --site SITE-1
```

## Tool and plant hire

A hire item carries a daily rate, a deposit and a replacement
value, and is in exactly one place: available, reserved, on hire,
in maintenance or retired. A contract reserves one item to one
site and snapshots rate and deposit. Checkout and off-hire are
inspections naming an inspector and a condition (`good`, `worn`,
`damaged`, `lost`); damage and loss charges must agree with the
condition found. The off-hire inspection prices the contract:
chargeable days inclusive of both ends at the daily rate, plus
damage and loss. A damaged item goes to maintenance and a lost one
retires; neither quietly returns to the available pool.

Settlement splits the total against the deposit exactly -- applied,
balance due and refund always reconcile -- and the settler may be
neither the contract's creator nor its off-hire inspector.

```bash
linenloop --actor sam construction hire-item-add --code MIX-1 \
  --name "Cement mixer" --category plant --daily-rate-cents 2500 \
  --deposit-cents 10000 --replacement-cents 90000 --plant NORTH
linenloop --actor sam construction hire-contract-add --code HIRE-1 \
  --site SITE-1 --hire-item MIX-1 --starts-on 2027-02-01 \
  --due-on 2027-02-05
linenloop --actor sam construction hire-inspect --code INS-1 \
  --contract HIRE-1 --kind checkout --condition good \
  --inspected-on 2027-02-01 --inspector ivy
linenloop --actor sam construction hire-inspect --code INS-2 \
  --contract HIRE-1 --kind offhire --condition damaged \
  --inspected-on 2027-02-04 --inspector ivy --damage-cents 3000
linenloop --actor pat construction hire-settle HIRE-1 --on 2027-02-05
linenloop construction hire-report --period-start 2027-02-01 \
  --period-end 2027-02-28
```

## Subcontractor laundry

A subcontractor states a daily piece capacity, a per-piece rate, a
retention held back from settlement and the defect rate tolerated
before quality deductions bite. A batch sends whole pieces of one
soil class from one site, snapshots the rate, and must fit the
subcontractor's capacity over its window. A contaminated batch
needs a contaminated or general speciality.

A returned batch states what came back and what was rejected on
arrival, then is sampled once: defects over sample is the defect
rate, and the verdict is pass at or under the threshold. Settlement
pays accepted pieces at the snapshotted rate, deducts the excess
defect rate over threshold (capped at half the gross), then holds
the retention of what remains. Gross, deduction, retention and net
always reconcile exactly, and the settler may be neither the
batch's creator nor its checker.

```bash
linenloop --actor sam construction sub-add --code SUB-1 \
  --name "Overflow Wash" --capacity-pieces-per-day 1000 \
  --rate-cents-per-piece 120 --retention-bps 500 \
  --quality-threshold-bps 500
linenloop --actor sam construction batch-send --code BAT-1 \
  --subcontractor SUB-1 --site SITE-1 --pieces 1000 \
  --sent-on 2027-02-01 --due-on 2027-02-03 --soil-class heavy
linenloop --actor sam construction batch-return BAT-1 \
  --returned-on 2027-02-03 --returned-pieces 980 --rejected-pieces 30
linenloop --actor sam construction batch-check --code CHK-1 \
  --batch BAT-1 --sample-pieces 200 --defects 16 \
  --checked-on 2027-02-04 --checker kim
linenloop --actor pat construction batch-settle BAT-1 --on 2027-02-05
```

## Welfare units

A welfare unit (`cabin`, `toilet`, `shower`, `canteen`, `drying`)
is serviced on a cadence: towels exchanged, consumables restocked,
a service charge per visit. Recording a service snapshots the
unit's per-service prices, advances the next due date by the
cadence, and `welfare-overdue` exits 1 when any unit is past due.

```bash
linenloop --actor sam construction welfare-unit-add --code WEL-1 \
  --site SITE-1 --kind cabin --name "Mess cabin" \
  --installed-on 2027-01-01 --capacity 20 --service-cadence-days 7 \
  --towel-par 40 --consumable-cents-per-service 800 \
  --service-cents 4000
linenloop --actor sam construction welfare-service --code SVC-1 \
  --unit WEL-1 --serviced-on 2027-01-10 --towels-exchanged 38
linenloop construction welfare-overdue --as-of 2027-01-20
```

## Site charges and overview

A site charge is one period's bill for a site, apportioned across
its active crews by headcount. Apportionment is largest-remainder
exact for both cents and basis-point shares, so crew lines sum to
the charge and shares to 10000. The allocator may not be the
charge's creator.

`overview` counts active sites and workers, open and overdue
exchanges, hire on hire and overdue, batches in flight, welfare
overdue and PPE non-compliant workers, and exits 1 when anything
is overdue or non-compliant.

```bash
linenloop --actor sam construction charge-add --code CHG-1 \
  --site SITE-1 --period-start 2027-02-01 --period-end 2027-02-28 \
  --total-cents 100001
linenloop --actor pat construction charge-allocate CHG-1 --on 2027-03-01
linenloop construction overview --as-of 2027-03-01
```

## Exit codes

`0` answered or completed, `1` the negative answer (overdue
exchanges or welfare services, non-compliant PPE, an overview that
is not ready), `2` unusable input or state (a contaminated issue to
the wrong PPE profile, a settlement attempted by its own creator,
a hire item that is not available).

# Depot: transport and warehousing laundry

The `depot` command group answers the depot operator's questions.
Workwear rounds dressed the laundry's own people and the customer's
floor; this round records the depots themselves and their shift
patterns, driver and warehouse uniform programmes with per-wearer
issues, cold-chain garment programmes rated against the zone they
dress, agency onboarding kits and their charges, locker and shower
towel services, peak agency demand, and the period charge split
across depots.

Money is integer USD cents and every ratio is basis points.
Temperatures are deci-degrees Celsius (`-250` is -25.0 °C) and
thermal insulation is milli-clo (`2500` is 2.5 clo), so ratings
stay integer and reproducible. Money and rating flags are named in
their units (`--deposit-cents`, `--temp-max-deci-c`, `--clo-milli`).
Worker, agency and garment references are coded strings validated
in the domain, not foreign keys: these tables stay self-contained,
the way a depot notice board would. Exit 1 is the negative answer —
a rotation in breach, a failed inspection, a towel shortage, a peak
plan short of kits, an overview not ready. Dates decisions depend
on are explicit flags; nothing reads the clock. Mutations need
`--actor` (or `LINENLOOP_ACTOR`), and inspection sign-off, peak
confirmation, charge finalising, agency closing and loss waivers
are second-person: the originator can never decide their own item.
One `status` leaf moves every programme-shaped record
(`--kind depot|shift|uniform|cold|kit|welfare|peak`) through its
own transition table.

## Depots and shift patterns

A depot states its dock doors, yard bays, lockers and showers. A
shift pattern is one roster shape on it — early, late, nights,
rotating or weekend — with a headcount and the uniform sets each
person needs, which is the demand every programme is sized
against. An end at or before the start crosses midnight; the
stored length is derived once. One live pattern per depot, kind,
start and weekday set may stand, and a depot closes only when
nothing live hangs off it.

```bash
linenloop --actor sam depot depot-add --code DPT-1 \
  --name "Northgate Cold Store" --kind cold_store \
  --dock-doors 18 --yard-bays 40 --locker-count 120 --shower-count 12
linenloop --actor sam depot status DPT-1 --kind depot --status active
linenloop --actor sam depot shift-add --code SH-NIGHT --depot DPT-1 \
  --name "Night shift" --kind nights --starts-at 22:00 --ends-at 06:00 \
  --weekdays mon,tue,wed,thu,fri --headcount 25 --sets-per-person 3
linenloop depot depot-show DPT-1   # shifts, headcount, sets needed
```

## Uniform programmes and issues

A programme is one role's uniform at one depot. Garment lines,
added while it is a draft, derive the set economics — garments per
set, weekly set charge, replacement set price — so no total is
ever typed in. An issue puts sets on one named wearer, capped at
the programme entitlement, one live issue per wearer. Returns and
losses are recorded until every set is accounted for; a lost set
charges the replacement set price, and waiving any of that charge
at close is second-person against whoever issued it.

```bash
linenloop --actor sam depot uniform-add --code UNI-DRV --depot DPT-1 \
  --role driver --name "Driver uniform" \
  --sets-per-person 3 --wash-cycle-days 7
linenloop --actor sam depot uniform-line-add --programme UNI-DRV \
  --garment SHIRT --garment-name "Driver shirt" --qty-per-set 2 \
  --weekly-unit-charge-cents 150 --replacement-unit-cents 3000
linenloop --actor sam depot status UNI-DRV --kind uniform --status active
linenloop --actor sam depot issue-add --code ISS-1 --programme UNI-DRV \
  --worker DRV-01 --worker-name "Dana Driver" --size L \
  --sets-issued 3 --issued-on 2027-01-04 --due-back-on 2027-07-04
linenloop --actor sam depot issue-return ISS-1 \
  --returned-sets 2 --lost-sets 1 --on 2027-06-20
linenloop --actor jo depot issue-close ISS-1 --on 2027-06-21 \
  --waive-cents 5000
```

## Cold-chain programmes, rotations, inspections

A programme dresses one zone — chilled, frozen or deep-frozen —
stated as a temperature band that must be possible for the zone
(a frozen store warmer than -18.0 °C is not frozen) and an
insulation requirement the zone sets a floor under. Each garment
line contributes its clo rating once; a spare pair of gloves is
not double insulation. Activation refuses an ensemble rated below
its requirement.

A rotation records one wearer's shift: cycles, minutes actually
in the cold, minutes rested. The programme derives the allowance
(cycles × rotation minutes) and required rest (one rest fewer
than cycles); excess exposure or rest shortfall is a breach,
recorded as such and answered with exit 1, because the shift
already happened. An inspection samples the ensemble, compares
the failure share in basis points with the programme ceiling, and
states the next due date explicitly. Sign-off is second-person
against whoever created the programme.

```bash
linenloop --actor sam depot cold-add --code COLD-1 --depot DPT-1 \
  --name "Frozen chamber ensemble" --zone frozen \
  --temp-min-deci-c -280 --temp-max-deci-c -200 \
  --required-clo-milli 2200 --rotation-minutes 60 --rest-minutes 20 \
  --inspection-interval-days 90 --max-fail-bps 500 \
  --weekly-charge-cents 900
linenloop --actor sam depot cold-garment-add --programme COLD-1 \
  --garment PARKA --garment-name "Freezer parka" --clo-milli 1400 \
  --replacement-cents 18000
linenloop --actor sam depot status COLD-1 --kind cold --status active
linenloop --actor sam depot rotation-record --code ROT-1 \
  --programme COLD-1 --worker WH-01 --shift-on 2027-01-05 \
  --cycles 4 --exposure-minutes 230 --rest-minutes 65
linenloop --actor jo depot inspection-record --code INSP-1 \
  --programme COLD-1 --inspected-on 2027-01-10 \
  --sample-count 40 --failed-count 1
linenloop depot cold-show COLD-1   # clo headroom, inspection due
```

## Agency kits and charges

Peak labour must be dressed on day one. A kit is the standard
bundle for one agency and role at one depot: lines derive its
charge and replacement total, a deposit is held against it, and a
stock count says how many kits exist — an issue beyond stock is
refused. Return counts garments back; missing garments charge
their pro-rata share of the replacement total, rounded once. The
deposit is applied against charge plus missing charge, and refund
and balance fall out of one identity. Closing is second-person
and refuses a balance still owing unless it is waived in the same
breath, so no debt evaporates by filing.

```bash
linenloop --actor sam depot kit-add --code KIT-1 --depot DPT-1 \
  --agency AGC-01 --role warehouse --name "Agency warehouse kit" \
  --stock-count 30 --deposit-cents 5000
linenloop --actor sam depot kit-line-add --kit KIT-1 \
  --garment POLO --garment-name "Agency polo" --qty 2 \
  --unit-charge-cents 400 --replacement-unit-cents 2000
linenloop --actor sam depot status KIT-1 --kind kit --status active
linenloop --actor sam depot agency-issue --code AGI-1 --kit KIT-1 \
  --worker AGW-01 --worker-name "Alex Agency" \
  --starts-on 2027-11-01 --ends-on 2027-12-24
linenloop --actor sam depot agency-return AGI-1 \
  --returned-garments 3 --on 2027-12-24
linenloop --actor jo depot agency-close AGI-1 --on 2027-12-27 \
  --waive-cents 225
```

## Locker and shower towel services

A welfare service is the towel loop behind the lockers and
showers: stock, a par level of clean towels that must be on the
shelf, a weekly charge and a replacement price. The depot must
have the lockers or showers the service kind names. A count
records clean, soiled and in-use towels; what they do not account
for against stock is missing and charges at replacement (exit 1),
and clean stock below par states the replenishment owed.
Accounting for more towels than exist is refused — that count is
simply wrong.

```bash
linenloop --actor sam depot welfare-add --code WEL-1 --depot DPT-1 \
  --kind locker_shower --name "Locker and shower towels" \
  --towel-stock 300 --towel-par 180 --wash-cycle-days 2 \
  --weekly-charge-cents 250 --replacement-cents 800
linenloop --actor sam depot status WEL-1 --kind welfare --status active
linenloop --actor sam depot towel-count --code CNT-1 --service WEL-1 \
  --counted-on 2027-01-06 --clean-count 200 --soiled-count 60 \
  --in-use-count 40
```

## Peak demand and the period charge run

A peak plan prices the seasonal surge before it arrives: base and
peak headcount state the uplift in basis points, weekly lines
state agency workers per week, and each week derives its uniform
sets and its charge from the agency kit the plan will draw on —
the kit must belong to the same depot. Confirming is
second-person. `peak-check` compares the peak week with physical
kit stock and names any shortfall in kits (exit 1).

The charge run splits one period's shared depot laundry total
across depots by weight (worker-weeks). Finalising apportions
both the cents and the 10000 basis points of share by largest
remainder, so lines sum to the total and to a whole exactly, and
is second-person.

```bash
linenloop --actor sam depot peak-add --code PEAK-1 --depot DPT-1 \
  --kit KIT-1 --name "Christmas peak" \
  --period-start 2027-11-01 --period-end 2027-12-31 \
  --base-headcount 50 --peak-headcount 90 --sets-per-person 3
linenloop --actor sam depot peak-line-add --plan PEAK-1 \
  --week-start 2027-11-08 --agency-workers 35
linenloop --actor jo depot peak-confirm PEAK-1 --on 2027-10-15
linenloop depot peak-check PEAK-1   # exit 1: 35 workers, 30 kits
linenloop --actor sam depot charge-add --code CHG-1 \
  --name "November depot laundry" \
  --period-start 2027-11-01 --period-end 2027-11-30 \
  --total-cents 100001
linenloop --actor sam depot charge-line-add --run CHG-1 \
  --depot DPT-1 --weight 83
linenloop --actor jo depot charge-finalise CHG-1 --on 2027-12-05
linenloop depot overview --as-of 2027-12-28
```

`overview` is the readiness digest: live depots and shift
headcount, open issues and loss outstanding, inspections overdue
at the as-of date, kits out and balances owing, towel services
short at latest count, confirmed peak plans short of kits and
draft charge runs. The doctor (`health`/`doctor`) checks the
round's invariants: programme and kit totals against their lines,
issue bounds and charges, clo ratings, rotation and inspection
arithmetic, kit stock, the deposit identity, towel counts, peak
totals and charge apportionment.

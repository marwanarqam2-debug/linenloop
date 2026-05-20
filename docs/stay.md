# Stay: serviced apartments, holiday parks, student halls

Hospitality I served hotels. This round serves the places
guests and residents sleep when the stay is not a hotel night:
serviced apartment blocks let by the night, holiday parks that
open for a season and fill at peak, and student halls let by
the term. One shape covers all three — a property of units,
linen packs priced per set at an exact par, occupancy as
bookings or term contracts, and changeovers that swap the
linen between occupants. Money is integer USD cents entered as
decimal strings, ratios are basis points, and dates decisions
depend on are explicit flags; nothing reads the clock.

## Properties and units

A property belongs to a customer and is one of
`serviced_apartments`, `holiday_park` or `student_hall`, with a
check-out time before its check-in time so a turnover window
exists. A unit's kind must fit its property — apartments and
studios in a block, lodges, pitches and apartments on a park,
ensuite rooms, shared rooms and studios in a hall — and its
capacity must fit its kind: an ensuite sleeps exactly one, a
shared room at least two, a pitch has no bedrooms. Retiring a
property with live units, or a unit with live bookings, terms
or changeovers, refuses rather than orphaning that work.

```bash
linenloop --actor sam customer add --code STAY-CO \
  --name "Stay Operator" --kind other
linenloop --actor sam item add --code SHT-Q --name "Queen sheet" \
  --category sheet --rental 1.85 --replacement 24.00
linenloop --actor sam item add --code TWL-B --name "Bath towel" \
  --category towel --rental 0.60 --replacement 9.00
linenloop --actor sam stay property-add --code APT-1 \
  --name "Harbour Apartments" --kind serviced_apartments \
  --customer STAY-CO
linenloop --actor sam stay unit-add --code APT-1A \
  --property APT-1 --name "Flat 1A" --unit-kind apartment \
  --sleeps 4 --bedrooms 2
linenloop --actor sam stay unit-add --code APT-1B \
  --property APT-1 --name "Studio 1B" --unit-kind studio --sleeps 2
linenloop stay property-show APT-1
linenloop stay unit-list --property APT-1
```

## Linen packs and exact par

A pack is the linen for one unit kind (or `any`), priced per
set, with the par a changeover must have ready so the unit can
be remade while the soiled set is in the wash. Lines name
catalogue items and snapshot each item's replacement price, so
a later catalogue move never rewrites what an approved pack
was worth. A pack is drafted, filled, then activated by a
second person; only an active pack is scheduled, and its lines
freeze at activation because changeovers already quote it.

```bash
linenloop --actor sam stay pack-add --code PACK-1 \
  --name "Standard stay pack" --price 18.00 --par-sets 2
linenloop --actor sam stay pack-line-add --pack PACK-1 \
  --item SHT-Q --qty 2
linenloop --actor sam stay pack-line-add --pack PACK-1 \
  --item TWL-B --qty 4
linenloop --actor jo stay pack-status PACK-1 \
  --status active --on 2027-01-15
linenloop stay pack-show PACK-1
```

## Seasons, bookings and changeovers

A season bounds a property's opening window and carries the
peak uplift in basis points that changeovers inside it are
quoted at; live seasons of one property never overlap. A
booking holds a unit from arrival up to but not including
departure, so the next guest may arrive the day the previous
one leaves. Overlap with a live booking is refused, the party
must fit the unit's sleeps, a park booking must fall inside an
open season, and a student hall refuses bookings outright —
its rooms are let on term contracts. Check-in and check-out
are dated inside the booked span.

A changeover is one crew, one unit, one window, the pack's
exact par, and a quoted charge already carrying the season's
peak uplift. The unit and the crew are both conflict-checked,
a turnover tied to a booking lands on its departure day, and a
mid-stay swap falls inside its span. Completion records the
sets actually delivered; a shortfall exits 1 and is reported,
never silently absorbed.

```bash
linenloop --actor sam stay property-add --code PARK-1 \
  --name "Dune Holiday Park" --kind holiday_park --customer STAY-CO
linenloop --actor sam stay unit-add --code LDG-1 \
  --property PARK-1 --name "Lodge 1" --unit-kind lodge \
  --sleeps 6 --bedrooms 3
linenloop --actor sam stay season-add --code SUMMER-27 \
  --property PARK-1 --name "Summer 2027" --opens 2027-06-01 \
  --closes 2027-08-31 --peak-bps 2500
linenloop --actor sam stay season-status SUMMER-27 --status open
linenloop --actor sam stay booking-add --code BK-1 \
  --unit APT-1A --guest GUEST-1 --party 3 \
  --arrives 2027-07-01 --departs 2027-07-05
linenloop --actor sam stay booking-add --code BK-2 \
  --unit LDG-1 --guest GUEST-2 --party 5 \
  --arrives 2027-07-03 --departs 2027-07-10
linenloop --actor sam stay changeover-add --code CO-1 \
  --unit APT-1A --pack PACK-1 --on 2027-07-05 \
  --window-start 10:00 --window-end 12:00 --crew CREW-A \
  --booking BK-1
linenloop --actor sam stay changeover-add --code CO-2 \
  --unit LDG-1 --pack PACK-1 --on 2027-07-10 \
  --window-start 10:00 --window-end 13:00 --crew CREW-A \
  --booking BK-2
linenloop --actor sam stay changeover-complete CO-1 \
  --actual-sets 2 --on 2027-07-05
linenloop stay changeover-list --crew CREW-A
```

The lodge turnover quotes 45.00, not 36.00: two sets at 18.00
with the season's 2500 bps peak uplift, rounded once.

## Student term contracts

A term contract lets one student room to one resident for a
whole number of weeks at a weekly charge, with a deposit held
against damage and loss. Whole weeks are enforced, overlap on
a room is refused, move-in and move-out are dated inside the
term, and the total is the weekly charge times the weeks,
computed once at signing.

```bash
linenloop --actor sam stay property-add --code HALL-1 \
  --name "North Student Hall" --kind student_hall \
  --customer STAY-CO
linenloop --actor sam stay unit-add --code ENS-1 \
  --property HALL-1 --name "Ensuite 1" \
  --unit-kind ensuite_room --sleeps 1
linenloop --actor sam stay term-add --code TERM-1 \
  --unit ENS-1 --resident RES-1 --starts 2027-09-06 \
  --ends 2027-12-12 --weekly-charge 12.00 --deposit 24.00 \
  --guarantor GUAR-1
linenloop --actor sam stay term-status TERM-1 \
  --status active --on 2027-09-06
linenloop stay term-show TERM-1
```

## Damage claims and charge runs

A claim names the unit, exactly one occupancy — a booking or a
term contract, never both and never neither — and an exact
quantity times unit charge. Whoever reported a claim never
approves, waives or rejects it, and whoever approved it never
settles it, so no single pair of hands can invent a loss and
collect it.

Building a charge run gathers a property period's money:
completed changeovers at their quoted charge, approved claims
decided in the period, term contracts prorated by overlapping
days over seven, and an optional shared pool split over active
units by sleeps with largest-remainder apportionment, so the
shares sum to the pool to the cent. A second live run
overlapping the period is refused. Posting is a second-person
act dated at or after the period end; voiding a posted run
needs a reason and a different pair of hands again.

```bash
linenloop --actor sam stay claim-add --code CLM-1 \
  --unit APT-1A --description "Two bath towels missing" \
  --unit-charge 9.00 --quantity 2 --booking BK-1 --item TWL-B
linenloop --actor jo stay claim-move CLM-1 \
  --status approved --on 2027-07-06
linenloop --actor sam stay charge-run-build --code RUN-1 \
  --property APT-1 --period-start 2027-07-01 \
  --period-end 2027-07-31 --shared-pool 10.01
linenloop --actor jo stay charge-run-move RUN-1 \
  --status posted --on 2027-08-01
linenloop stay charge-run-show RUN-1
```

The run totals 64.01: the 36.00 turnover, the 18.00 claim,
and the 10.01 pool split 6.67 and 3.34 over units sleeping
four and two.

## Peak plans, occupancy and overview

A peak plan states a property window's expected occupancy in
basis points, the sets each occupied unit needs, and the extra
buffer; required sets are exact ceiling arithmetic over active
units, recomputed on every read. Approval is second-person,
and approved plans of one property never overlap.
`occupancy-report` counts exact booked and resident nights
against available unit-nights for a period, with guest nights
and linen money. `overview --as-of DATE` digests who is in
tonight, arrivals and departures, changeovers due and overdue,
and money waiting on a decision; it exits 1 exactly when a
changeover is overdue or a claim still awaits its first
decision. Doctor checks mirror the write-time invariants:
kind and capacity fit, overlapping bookings, seasons, terms
and charge runs, double-booked units and crews, second-person
decisions, and charge lines summing to their run.

```bash
linenloop --actor sam stay peak-add --code PEAK-1 \
  --property PARK-1 --name "August peak" --starts 2027-08-27 \
  --ends 2027-08-30 --occupancy-bps 10000 --sets-per-unit 2 \
  --extra-bps 2500
linenloop --actor jo stay peak-status PEAK-1 \
  --status approved --on 2027-08-01
linenloop stay peak-show PEAK-1
linenloop stay occupancy-report --property APT-1 \
  --period-start 2027-07-01 --period-end 2027-07-31
linenloop stay overview --as-of 2027-07-05
```

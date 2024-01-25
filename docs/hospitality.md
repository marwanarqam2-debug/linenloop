# Hospitality: occupancy, banqueting, towels, seasons

The hospitality group (`linenloop hospitality ...`) covers the
hotel-facing verticals that sit on top of customers, sites,
plants, items, contracts and the room-type par model: what a
property expects to sell, what a banquet needs, how spa and pool
towels circulate, and how a season's demand becomes crew numbers.
Money is integer USD cents (entered as decimal amounts), rates
are basis points, and per-room/per-guest quantities are
milli-units, so every derivation is exact integer arithmetic.
Nothing is silently clamped or defaulted: an undefined rate is
reported as undefined, a shortfall is named, and invalid input
exits 2 with a typed error.

## Occupancy forecasts and demand

A forecast is a dated claim about occupied rooms per room type at
one site, served by one plant, with a source (`manual`,
`pms_import`, `revenue_system`, `group_block`) and a confidence
rate. Drafts are lined per room-type night; publishing is the
commitment demand and staffing read, so a published forecast is
immutable and two published forecasts may not claim the same
room type on the same night.

```console
linenloop hospitality forecast-create FC-1 --customer HTL-01 \
  --site north --plant NORTH --name "March outlook" \
  --period-start 2027-03-01 --period-end 2027-03-31 \
  --source pms_import --confidence-bps 8000
linenloop hospitality forecast-line FC-1 --room-type RT-STD \
  --stay-date 2027-03-01 --occupied-rooms 80 --arrivals 20 \
  --departures 10 --guests 120 --changeover-bps 5000
linenloop hospitality forecast-publish FC-1
linenloop hospitality demand-derive DEM-1 --forecast FC-1
linenloop hospitality demand-shortages DEM-1
```

Demand derivation freezes occupied rooms × pieces per room ×
changeover share (rounded up per room type and item) with the
weight and rental price of the day. A room type with no item
lines refuses derivation rather than understating the wash.
`demand-shortages` compares the peak night per item against
plant plus customer stock and exits 1 when anything is short.

Correction is a revision: `forecast-revise FC-1 --new-code FC-2`
copies the published forecast into a draft that supersedes it on
publish, keeping the original claim for scoring.

Actuals are recorded per room-type night from the property's own
record and corrected only with a reason and a history row.
`forecast-variance` scores a published forecast night by night
(error rooms, error basis points, demand pieces variance) and
exits 1 while actuals are missing; `forecast-accuracy` aggregates
bias, mean absolute error and MAPE over a site period. A
zero-actual night has no percentage error and is counted as such.

## Banqueting and events

A package is the per-guest recipe: base price per guest, setup
and teardown fees, a per-piece damage fee, guest bounds and
validity, and item lines in milli-quantities per guest with a
spare share. An event order snapshots every price at creation,
so repricing a package never rewrites a confirmed event. Manual
lines can be added in draft; changing the guest count re-derives
package lines.

```console
linenloop hospitality package-create PKG-WED --name "Wedding linen" \
  --kind wedding --base-price 5.00 --min-guests 50 --max-guests 300 \
  --setup-fee 100.00 --teardown-fee 80.00 --damage-fee 2.50
linenloop hospitality package-line PKG-WED --item NAP \
  --qty-per-guest-milli 1000 --unit-price 0.40 --spare-bps 1000
linenloop hospitality event-create EV-1 --customer HTL-01 \
  --site north --plant NORTH --name "Spring wedding" --kind wedding \
  --venue Ballroom --starts-at 2027-04-10T18:00 \
  --ends-at 2027-04-10T23:00 --setup-at 2027-04-10T14:00 \
  --teardown-at 2027-04-11T01:00 --guests 100 --package PKG-WED
linenloop hospitality event-confirm EV-1 --crew-size 3
```

The window must run setup < start < end < teardown. Confirming
holds the venue against every other open event at the site and
creates delivery, setup, teardown and collection tasks
(`event-tasks`, `task-done`, `task-reschedule`). The order then
advances `setup → in_service → teardown → completed` with
`event-advance`; starting requires every line delivered, and
completing requires teardown/collection tasks done and every
delivered piece settled — returned, damaged, lost, or explicitly
declared lost with `--declare-unreturned-lost`. Delivery and
return counts (`event-deliver`, `event-return`) are incremental
and bounded by what was ordered and delivered.
`event-outstanding` lists unsettled pieces and exits 1 while any
exist.

Cancellation from draft is free; from confirmed it prices a fee
on the estimate — 0% at 30+ days out, 25% at 14–29, 50% at 7–13,
100% inside a week — and cancels pending tasks.

Billing a completed event (`event-bill`) issues one bill over
settled counts at snapshot prices: package base, fees, rental on
delivered pieces, replacement on lost, damage fee on damaged,
plus tax at the stated basis-point rate. A bill is paid exactly
(`bill-pay`; partial payment is refused, not recorded) or voided
by a second person (`bill-void`) so it can be reissued.

## Spa and pool towel programmes

A programme is a standing arrangement at one site with a pool of
towels per item and exchange points where guests swap soiled for
clean. The pool is a conservation law: every allocated piece is
clean, in use, soiled awaiting collection, in the laundry, lost,
or damaged, and `towel-balances` reports each bucket, the
conservation gap, and clean cover against expected daily issues
(exit 1 below minimum clean).

```console
linenloop hospitality towel-programme-create SPA-1 \
  --customer HTL-01 --site north --plant NORTH --name "Spa towels" \
  --kind spa --max-loss-bps 300 --expected-daily-issues 40 \
  --exchange-cadence-days 1 --starts-on 2027-03-01
linenloop hospitality towel-pool-item SPA-1 --item TWL-B \
  --allocated-qty 200 --min-clean 50
linenloop hospitality towel-point-create SPA-DESK --programme SPA-1 \
  --name "Spa desk" --location "Level 1" --capacity-pieces 200 \
  --opened-on 2027-03-01
linenloop hospitality towel-programme-status SPA-1 --to active
linenloop hospitality towel-exchange --point SPA-DESK --item TWL-B \
  --on 2027-03-02 --clean-issued 60 --soiled-returned 0 \
  --damaged-returned 0 --lost-reported 0 --guests-served 45
```

Exchanges run only while the programme and point are active, and
are bounded by the clean shelf, the pieces in use, and the
point's handling capacity. `towel-replenish` works the
plant-facing leg: `collect_soiled` into the laundry,
`deliver_washed` back to the shelf, `deliver_new` growing the
allocation on the record. `towel-loss` reports loss and damage
rates against each programme's ceiling with the replacement
charge, exiting 1 on a breach. A physical count
(`towel-count`) freezes book figures beside counted ones; a
second person approves (`towel-count-decide`) — a shortfall
becomes loss, a surplus grows the allocation as found stock —
or rejects with a reason. Ending a programme requires its
pieces home.

## Seasonal staffing

A season profile is a dated regime at one plant carrying a
demand multiplier for the base load and, per role, a labour
standard: pieces per hour, share of the work, crew bounds, shift
length and hourly cost. Shares must total exactly 10000 basis
points before activation, and two active profiles may not claim
the same plant days.

```console
linenloop hospitality season-create PEAK-27 --plant NORTH \
  --name "Spring peak" --kind peak --starts-on 2027-03-01 \
  --ends-on 2027-03-31 --demand-multiplier-bps 12000
linenloop hospitality season-role PEAK-27 --role washer_operator \
  --pieces-per-hour 100 --share-bps 6000 --min-staff 1 \
  --max-staff 10 --shift-minutes 480 --hourly-cost 20.00
linenloop hospitality season-status PEAK-27 --to active
linenloop hospitality staffing-plan-create PLAN-1 \
  --profile PEAK-27 --period-start 2027-03-01 \
  --period-end 2027-03-31 --base-pieces-per-day 1000 \
  --base-grams-per-day 400000
linenloop hospitality staffing-plan-derive PLAN-1
linenloop hospitality staffing-gaps PLAN-1
```

Derivation sums four named streams per day — published occupancy
demand, confirmed event linen, expected towel issues, and the
season-scaled base load — and applies each role's standard.
Required crew above the profile maximum is reported as unmet,
never silently clamped; the roster already booked for that
day and role sits beside the requirement as the gap.
`staffing-gaps` exits 1 on crew gaps, unmet demand, or days
whose wash weight exceeds the plant's declared daily capacity;
an undeclared capacity is reported unknown, not infinite. Plans
are approved by a second person and published with
`staffing-plan-advance`, superseding overlapping published plans.

`digest --as-of DATE --plant NORTH` is the manager's week view:
occupancy demand over the horizon, upcoming events, outstanding
pieces, overdue bills, towel programmes below par or breaching
loss ceilings, and staffing gaps — alerts named, exit 1 while
any stand.

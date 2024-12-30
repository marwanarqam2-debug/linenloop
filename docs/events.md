# Events and leisure

The `events` command group serves public events and leisure
venues: festival sites, stadiums, arenas, racecourses, exhibition
grounds, gyms, spas and leisure centres. It is distinct from
hospitality banqueting (`event_orders` and friends): here a venue
books linen against a public schedule, holds a damage deposit
that is forfeited only against graded harm and released to the
cent, and takes delivery and collection in windows that must not
collide with the event itself. Gyms and spas additionally carry a
standing towel depth driven by membership.

All money is integer USD cents; amounts enter the CLI as decimal
strings and fractional cents are refused. Schedules are local
`YYYY-MM-DDTHH:MM` moments and overlap is half-open, so a delivery
ending the minute an event starts is legal. Exit 1 is the
negative answer: schedule conflicts, a window board with missed
or late windows, count harm, a towel shortfall, an overview with
issues. Exit 2 is unusable input.

## Venues and holds

A venue states its kind, capacity, loading bays and late fee per
started hour. Kind decides what may book it and whether it
carries towel depth; capacity caps expected attendance; loading
bays cap simultaneous windows.

```bash
linenloop --actor sam events venue-add --code FEST \
  --name "Riverside Festival Site" --kind festival_site \
  --capacity 5000 --loading-bays 2 --late-fee 25.00
linenloop --actor sam events venue-add --code GYM1 \
  --name "Northgate Gym" --kind gym --capacity 800
linenloop events venue-list --kind gym
linenloop events venue-show FEST
```

Venue holds (maintenance, exclusive use, site closure) block
confirmation of overlapping bookings, and a hold may not be laid
over a live booking.

```bash
linenloop --actor sam events venue-hold-add --code HOLD-1 \
  --venue FEST --kind maintenance \
  --starts-at 2027-07-12T00:00 --ends-at 2027-07-13T00:00 \
  --reason "turf repair"
linenloop events venue-calendar --venue FEST \
  --period-start 2027-07-01T00:00 --period-end 2027-08-01T00:00
linenloop --actor sam events venue-status GYM1 --status suspended
```

A venue with live bookings cannot close under them; closed is
terminal.

## Packages

A package is a recipe per 100 attendees for named venue kinds,
with a minimum attendance and a deposit buffer in basis points.
Quotes ceil quantities per line and apply the buffer once to the
line-deposit sum, also ceiling, so the required hold never
understates the risk.

```bash
linenloop --actor sam events package-add --code FEST-PACK \
  --name "Festival linen" --venue-kinds festival_site,stadium \
  --min-attendance 100 --deposit-buffer-bps 1000
linenloop --actor sam events package-line-add --package FEST-PACK \
  --item TOWEL-E --qty-per-100 40 --unit-rental 0.60 --unit-deposit 2.00
linenloop events package-show FEST-PACK
linenloop events package-quote FEST-PACK --attendance 250
```

At 250 attendees with towel, sheet and napkin lines the quote is
rental 160.00, line deposits 450.00, and a required hold of
495.00 after the 10% buffer.

## Bookings and deposits

A booking snapshots its package at expected attendance; later
recipe edits never reprice it. Confirmation re-checks the venue
and customer are active, attendance fits capacity, no live
booking or hold overlaps, and the full required deposit is
already held.

```bash
linenloop --actor sam events booking-add --code EV-1 --venue FEST \
  --customer FEST-01 --package FEST-PACK --title "Riverside Live" \
  --starts-at 2027-07-10T12:00 --ends-at 2027-07-10T23:00 \
  --attendance 250
linenloop --actor sam events deposit-hold EV-1 --amount 495.00 \
  --on 2027-07-01 --reference HOLD-1
linenloop --actor sam events booking-status EV-1 --status confirmed
linenloop events booking-show EV-1
linenloop events booking-conflicts EV-1
linenloop events booking-list --venue FEST --status confirmed
```

The deposit ledger is the truth and the booking columns mirror
it: held is holds minus releases minus forfeits, exactly. A hold
may not exceed the requirement. Release before the collection
count is refused (a draft or cancelled booking may withdraw in
full); afterwards only the amount not needed to cover graded
charges may leave. Forfeit is capped at graded damage, loss and
late charges not already forfeited against -- the deposit answers
for harm, never for rent -- and needs a reason.

```bash
linenloop events deposit-statement EV-1
linenloop --actor sam events deposit-forfeit EV-1 --amount 171.50 \
  --on 2027-07-12 --reference F1 --reason "graded harm and late fee"
linenloop --actor sam events deposit-release EV-1 --amount 323.50 \
  --on 2027-07-12 --reference R1
```

Cancelling needs the deposit released first and a reason.

## Windows

Delivery must end by the event start; collection must start at
or after the event end; neither may be planned more than 72 hours
from the event, and a window spans at most 12 hours. Windows at
one venue overlap only up to its loading-bay count and never
inside another live event there. Completing a window stamps the
actual moment; overrunning the window end prices late minutes at
the venue rate per started hour. A delivery completed after the
event started, or a collection completed before it ended, is
refused.

```bash
linenloop --actor sam events window-plan --code WIN-D1 \
  --booking EV-1 --kind delivery \
  --window-start 2027-07-10T08:00 --window-end 2027-07-10T10:00
linenloop --actor sam events window-status WIN-D1 \
  --status completed --actual-at 2027-07-10T09:30
linenloop events window-board --venue FEST --on 2027-07-10
```

## Counts and grading

Delivery, mid-event and collection counts each name every booking
line exactly once, as `ITEM=counted:minor:major`. The delivery
count sets delivered quantities (a short delivery is stated, not
hidden). The collection count grades the return: good, minor
damage at a quarter of replacement value, major at three
quarters, and the shortfall against delivery lost at full
replacement. Grades price in exact cents per line; booking damage
and loss totals are the sum of lines.

```bash
linenloop --actor sam events count-record --code CNT-D1 \
  --booking EV-1 --phase delivery --counted-at 2027-07-10T09:45 \
  --lines "TOWEL-E=100:0:0,SHEET-E=25:0:0,NAPKIN-E=240:0:0"
linenloop --actor sam events booking-status EV-1 --status delivered
linenloop --actor sam events booking-status EV-1 \
  --status in_progress --on 2027-07-10T12:00
linenloop --actor sam events count-record --code CNT-C1 \
  --booking EV-1 --phase collection --counted-at 2027-07-11T09:00 \
  --lines "TOWEL-E=92:4:2,SHEET-E=24:1:0,NAPKIN-E=230:10:0"
linenloop events count-variance EV-1
```

That collection grades damage 32.50 and loss 114.00. The booking
moves to `collected` only with a completed collection window and
the collection count recorded.

## Gym and spa towel depth

A towel profile states members, visits per member per week and
towels per visit (both in milli-units, so 1500 is 1.5), a peak
factor in basis points with its peak days, turnaround days, a
safety margin and par stock. Required depth covers planned daily
demand across the turnaround plus safety, every division ceiling.
Membership snapshots record actual members, visits and towels
used; depth re-bases on the latest snapshot and names its source.

```bash
linenloop --actor sam events towel-profile-add --code GYM-TOWELS \
  --venue GYM1 --item TOWEL-E --members 1000 --visits-milli 2000 \
  --towels-milli 1500 --peak-bps 15000 --peak-days mon,sat \
  --turnaround-days 3 --safety-bps 1000 --par-stock 1000
linenloop --actor sam events towel-snapshot GYM-TOWELS \
  --on 2027-07-11 --members 1200 --visits 400 --towels-used 700
linenloop events towel-depth GYM-TOWELS --on 2027-07-12
```

On a peak Monday that profile requires depth 2,126 at 1,000
members and 2,551 after the 1,200-member snapshot, against par
1,000 -- a shortfall, exit 1, before it becomes complaints.

## Settlement and overview

Settlement is generated from a collected booking's own numbers as
lines summing to total charges exactly. Balance due is charges
minus forfeited deposit, so rent is invoiced, never quietly paid
from the damage deposit. Finalisation is segregated from
generation and requires the deposit fully resolved (held zero);
the booking then settles.

```bash
linenloop --actor sam events settlement-generate --code SET-1 \
  --booking EV-1 --on 2027-07-12
linenloop events settlement-show SET-1
linenloop --actor rue events settlement-finalise SET-1 --on 2027-07-13
linenloop events deposit-exposure --as-of 2027-07-21
linenloop events window-conflicts --venue FEST \
  --period-start 2027-07-10T00:00 --period-end 2027-07-12T00:00
linenloop events towel-forecast GYM-TOWELS --from 2027-07-12 --days 7
linenloop events overview \
  --period-start 2027-07-01T00:00 --period-end 2027-08-01T00:00
linenloop events harm-report \
  --period-start 2027-07-01T00:00 --period-end 2027-08-01T00:00
linenloop events venue-utilisation --venue FEST \
  --period-start 2027-07-10T00:00 --period-end 2027-07-11T00:00
```

The worked example settles at total charges 331.50 (rental
160.00, damage 32.50, loss 114.00, late fee 25.00), forfeits
171.50, releases 323.50, and leaves a balance due of exactly the
160.00 rent. The overview aggregates bookings, money, pieces,
loss and damage rates, deposit exposure, window problems and
towel shortfalls for a period, reconciling with the bookings it
summarises.

Planning leaves look forward: `deposit-exposure` ages every held
cent and names overdue releases on collected, settled or
cancelled bookings; `towel-forecast` walks the peak profile
across a horizon and names shortfall days; `window-conflicts`
re-checks promised bays and windows inside live events across a
period. Planning refuses those collisions, so any row is drift
to clear, reported with exit 1.

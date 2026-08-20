# Campus: universities, halls, sports kits and student credit

Care-education looks after personal garments; the campus group runs
the institution around them — a university, boarding school, day
school or sports academy with halls of residence, term calendars,
bed-linen programmes, changeover waves, sports kits, fitting
sessions, student laundry credit, lost property and charge runs.
Money is entered as decimal amounts and stored as integer USD
cents, ratios are basis points, and every date a decision depends
on is an explicit flag — nothing reads the clock. Exit 1 is the
negative answer: a fixture return that raises a kit charge, a peak
plan that is not ready, an overview that is not ready. Exit 2 is
unusable input.

## Institutions and term calendars

An institution carries one operating number: its changeover crew
capacity in beds per day, shared across every hall. A term calendar
bounds the work — arrival opens no later than the first teaching
day, departure closes no earlier than the last, and terms of one
institution never overlap, because a bed cannot be in two terms at
once.

```bash
linenloop --actor sam campus inst-add --code UNI-1 \
  --name "Northgate University" --kind university \
  --crew-beds-per-day 300 --city Northgate
linenloop --actor sam campus term-add --code TERM-AUT \
  --institution UNI-1 --label "Autumn 2027" \
  --starts-on 2027-09-20 --ends-on 2027-12-10 \
  --arrival-on 2027-09-13 --departure-on 2027-12-17
linenloop campus inst-show UNI-1
```

## Halls and bed-linen programmes

A hall states bed capacity, occupied beds, a spare ratio in basis
points and changes per week. Par level is derived, never typed:
occupied beds scaled by the spare ratio and rounded up, recomputed
whenever occupancy or the programme changes. Occupancy may not
exceed capacity, and a hall cannot close or go into refurbishment
with students still in it. Weekly washes — occupied beds times
changes per week — is the load the laundry feels, reported beside
par so stock and workload are never confused.

```bash
linenloop --actor sam campus hall-add --code HALL-A \
  --institution UNI-1 --name "Ashworth Hall" --bed-capacity 200 \
  --occupied-beds 180 --spare-bps 1000 --changes-per-week 2
linenloop campus hall-show HALL-A
linenloop --actor sam campus hall-occupancy HALL-A --occupied-beds 191
linenloop --actor sam campus hall-programme HALL-A \
  --spare-bps 1500 --changes-per-week 2
linenloop campus report-occupancy --institution UNI-1
```

HALL-A above holds par 198 sets at 180 occupied (180 plus 10%
spare) and generates 360 washes a week.

## Changeover waves

Twice a term every hall turns over at once. A wave is one hall's
share over explicit days; its beds spread into a daily load, and
overlapping planned or confirmed waves across the institution may
not together ask the shared crew for more than it can turn. Kind
binds the wave to its place in the term: `arrival` finishes by the
first teaching day, `departure` starts no earlier than the last,
`midterm` sits inside teaching. Confirmation is a second-person
act dated no later than the wave's first day; completion records
the day the beds were actually turned; cancellation frees the
crew at once.

```bash
linenloop --actor sam campus wave-add --code WAVE-ARR \
  --term TERM-AUT --hall HALL-A --kind arrival \
  --starts-on 2027-09-13 --ends-on 2027-09-16 --beds 180
linenloop --actor jo campus wave-move WAVE-ARR \
  --status confirmed --on 2027-09-10
linenloop --actor sam campus wave-move WAVE-ARR \
  --status completed --on 2027-09-16
linenloop campus wave-list --term TERM-AUT
```

That wave loads the crew with 45 beds a day for four days.

## Teams, fixtures and kit charges

A team states its squad size, kit sets held, replacement unit cost
and the damage ratio charged on damaged sets. A fixture issues kit
on or before match day against stock actually available — sets
already out are not available — and returns with an exact
accounting: returned plus lost plus damaged equals issued, set for
set. Loss costs the full unit cost, damage the damage ratio of it,
rounded once; lost and damaged sets leave stock at return. The
charge sits unpaid until paid or waived, and waiving is a
second-person act against whoever recorded the return.

```bash
linenloop --actor sam campus team-add --code TEAM-RUG \
  --institution UNI-1 --name "Northgate Rugby" --sport rugby \
  --squad-size 22 --kit-sets 30 --unit-cost 45.00 --damage-bps 5000
linenloop --actor sam campus fixture-add --code FIX-1 \
  --team TEAM-RUG --opponent OPP-CITY --fixture-on 2027-10-02 \
  --kits-needed 22
linenloop --actor sam campus fixture-issue FIX-1 --on 2027-10-01
linenloop --actor sam campus fixture-return FIX-1 \
  --returned 20 --lost 1 --damaged 1 --on 2027-10-03
linenloop --actor sam campus fixture-settle FIX-1 \
  --outcome paid --on 2027-10-05
linenloop campus team-show TEAM-RUG
```

That return charges 67.50: one lost set at 45.00 plus one damaged
at half cost, and exits 1 because a charge was raised. Restocking
is reasoned and only ever adds sets; sets leave through priced
fixture loss, never a quiet decrement.

```bash
linenloop --actor sam campus team-restock TEAM-RUG \
  --sets 5 --reason "Season order"
```

## Fitting sessions

An intake cohort is measured before uniform and kit are issued in
sizes. A session is one cohort, one day, one capacity; bookings
are refused beyond capacity whole, never part-booked, and a booking
dated after the session ran is refused. Completion states the
attended count explicitly — attendance may not exceed bookings —
so the no-show rate that sizes next year's sessions stays honest.

```bash
linenloop --actor sam campus fitting-add --code FIT-1 \
  --institution UNI-1 --cohort INTAKE-2027 \
  --session-on 2027-09-14 --capacity 60
linenloop --actor sam campus fitting-book FIT-1 \
  --seats 45 --on 2027-09-01
linenloop --actor sam campus fitting-move FIT-1 \
  --status completed --on 2027-09-14 --attended 40
```

## Student laundry credit

Credit is a prepaid ledger: each top-up, spend, refund and waiver
is a dated entry carrying the balance it left behind, so the
account replays cent by cent. Balances never go negative — a spend
beyond the balance is refused whole. A waiver forgives past
spending up to what was spent and not yet waived, is reasoned, and
needs a second person against whoever opened the account. Freezing
stops movement without destroying the balance; closing demands a
balance of exactly zero, so no student's money evaporates into a
status change. One account per student per institution.

```bash
linenloop --actor sam campus credit-open --code ACC-1 \
  --institution UNI-1 --student STU-1 --opened-on 2027-09-13
linenloop --actor sam campus credit-topup ACC-1 \
  --amount 50.00 --on 2027-09-13 --reference CARD-9
linenloop --actor sam campus credit-spend ACC-1 \
  --amount 12.50 --on 2027-09-20 --reference WASH-1
linenloop campus credit-show ACC-1
```

That account holds 37.50, and the credit report behind the
overview states the liability owed to students separately from
revenue.

## Lost property

Found kit, uniform and bedding is logged where it was found with a
claim window; the deadline is computed and stored. Claiming is
dated and named and refused after the deadline. Disposal or
donation is lawful only the day after the deadline and needs a
second person against whoever logged the item. Held items past
their deadline are the overdue pile the overview counts.

```bash
linenloop --actor sam campus lost-add --code LOST-1 \
  --institution UNI-1 --kind kit \
  --description "Rugby shirt, number 7" --found-on 2027-09-15 \
  --window-days 30 --hall HALL-A
linenloop --actor sam campus lost-claim LOST-1 \
  --claimant STU-7 --on 2027-09-20
linenloop campus lost-list --institution UNI-1 --status held
```

## Charge runs

A term's laundry cost lands as one total and is apportioned across
halls or teams by a stated basis — `hall_capacity`,
`hall_occupied` or `team_squad` — with weights read at creation
and stored on every line. Apportionment is largest remainder over
exact fractions: lines sum to the total to the cent, zero-weight
targets earn exactly zero, ties break by target code. A run is
drafted by one person, approved by a second, and only then posted;
a posted run is final and correction is a new run.

```bash
linenloop --actor sam campus charge-add --code CHG-1 \
  --institution UNI-1 --label "Autumn laundry" \
  --basis hall_occupied --period-start 2027-09-20 \
  --period-end 2027-12-10 --total 230.00 --term TERM-AUT
linenloop --actor jo campus charge-approve CHG-1 --on 2027-12-11
linenloop --actor sam campus charge-post CHG-1 --on 2027-12-12
linenloop campus charge-show CHG-1
```

With HALL-A at 180 occupied and HALL-B at 50, that 230.00 splits
180.00 and 50.00 exactly.

## Peak plans and the overview

Arrival and finals weeks are known a year ahead. A peak plan reads
one institution over a window of at most 92 days and states what
it demands: wave beds, the worst single day's crew load computed
day by day, fitting seats, fixtures and kit needed. It is ready
exactly when the peak day fits the crew and fittings fit their
seats. The overview digests the estate, calendar, money and
neglect pile as of an explicit date; it is ready only when nothing
is overdue, unpaid, unapproved or short of kit.

```bash
linenloop campus peak-plan --institution UNI-1 \
  --starts-on 2027-09-13 --ends-on 2027-09-19
linenloop campus overview --as-of 2027-09-13 --window-days 30
```

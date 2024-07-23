# Care & education: care homes, schools, student laundry

The `care-education` group covers resident personal laundry, school
and university linen, and student subscription laundry. People are
**synthetic codes only** — a resident or student is a code, a house
and room code, and a billing split. No names or other personal data
are stored anywhere in this vertical.

## Safeguarding, honestly

Collector references, witnesses and actors are **attribution, not
authentication**. The system records who the operator said collected
property, who witnessed it, and who accessed a person's records and
why, in an append-only audit trail. It does not prove identity; pair
it with your site's real ID checks at the counter.

## Care home flow

```sh
linenloop care-education institution-add --code CARE-1 --customer CUST-CARE \
  --kind care_home --name "North Care Home" --safeguarding 1 --retention-days 90
linenloop care-education segregation-rule-add --code R-INF --institution CARE-1 \
  --segregation infectious --wash-program thermal_disinfect \
  --max-load-grams 15000 --double-bag 1
linenloop care-education person-add --code RES-1 --institution CARE-1 \
  --kind resident --room R12 --billing-mode split --split-bps 4000 \
  --joined-on 2027-01-01
linenloop care-education bag-add --code BAG-1 --person RES-1 --kind personal \
  --segregation standard --capacity-grams 8000
linenloop care-education garment-add --code GAR-1 --person RES-1 --bag BAG-1 \
  --category daywear --label LBL-1 --replacement 25.00
linenloop care-education collection-add --code COL-1 --institution CARE-1 \
  --person RES-1 --bag BAG-1 --segregation standard --pieces 4 \
  --weight-grams 3000 --double-bagged 0 \
  --collected-on 2027-01-05 --due-on 2027-01-10
linenloop care-education collection-item-add --collection COL-1 --garment GAR-1 \
  --category daywear --quantity 1 --segregation standard
linenloop care-education collection-status COL-1 --status in_process --on 2027-01-06
linenloop care-education collection-status COL-1 --status ready --on 2027-01-08
linenloop care-education collector-add --code COLR-1 --institution CARE-1 \
  --person RES-1 --collector-ref FAM-9 --relationship family \
  --valid-from 2027-01-01 --valid-to 2027-12-31
linenloop care-education handover-add --code HO-1 --collection COL-1 \
  --collector COLR-1 --witness STAFF-2 --pieces 4 --on 2027-01-09
```

Rules that bite, by design:

- Infectious collections must be double-bagged, must fit the
  segregation rule's load ceiling, and an infectious line can never
  travel in a standard collection.
- Resident property returns only through a handover to an authorised
  collector inside their validity window, with a second person
  witnessing where safeguarding is on. Partial handovers count
  pieces; the collection stays `ready` with the balance outstanding.
- A person cannot leave with open collections or open personal
  charges; a house cannot exceed its stated capacity.

## Lost property

```sh
linenloop care-education lost-add --code LOST-1 --institution CARE-1 \
  --person RES-1 --category daywear --description "blue cardigan" \
  --found-on 2027-01-05
linenloop care-education lost-list --retention-due-as-of 2027-04-10   # exit 1 when due
linenloop care-education lost-claim LOST-1 --collector COLR-1 --on 2027-02-01
linenloop care-education lost-dispose LOST-1 --method donated \
  --witness STAFF-2 --on 2027-04-10
```

Retention runs for the institution's stated days from the found
date. Disposal before that date is refused, however full the shelf.

## Schools: calendar, par and demand

```sh
linenloop care-education term-add --code TERM-1 --institution SCH-1 --kind term \
  --name "Spring term" --starts-on 2027-01-01 --ends-on 2027-03-31 \
  --demand-bps 10000 --par-bps 10000
linenloop care-education term-add --code HOL-1 --institution SCH-1 --kind holiday \
  --name "Easter break" --starts-on 2027-04-01 --ends-on 2027-04-14 \
  --demand-bps 2000 --par-bps 3000
linenloop care-education par-set --institution SCH-1 --item SHT-Q \
  --base-par 100 --min-par 20
linenloop care-education par-report --institution SCH-1 --on 2027-04-05 \
  --on-hand SHT-Q=30
linenloop care-education demand-profile-add --code PROF-1 --institution SCH-1 \
  --kind boarding --pieces-per-person-week 14 --sports-kits-per-week 20
linenloop care-education demand-forecast --institution SCH-1 --profile PROF-1 \
  --on 2027-02-01 --days 14
```

Periods may not overlap, and a date outside every period is an
error, not an assumed term. Holiday par scales by `par-bps` (rounded
up) but never below the stated minimum. Every par item must be
counted in `--on-hand`; an uncounted item is refused, not read as
zero. `par-report` exits 1 when any item is short.

## Student subscriptions and lockers

```sh
linenloop care-education plan-add --code PLAN-1 --institution SCH-1 \
  --name "Student weekly" --price 20.00 --credits 10 --period-days 30 \
  --rollover-cap 3 --overage 2.50
linenloop care-education subscription-add --code SUB-1 --person STU-1 \
  --plan PLAN-1 --starts-on 2027-01-01 --ends-on 2027-06-30
linenloop care-education credit-grant SUB-1 --credits 10 --on 2027-01-01
linenloop care-education locker-add --code LOCK-1 --institution SCH-1 --location Lobby
linenloop care-education drop-add --code DROP-1 --person STU-1 --locker LOCK-1 \
  --subscription SUB-1 --credits 2 --pickup-code 4821 --on 2027-01-12
linenloop care-education drop-status DROP-1 --status in_laundry --on 2027-01-13
linenloop care-education drop-status DROP-1 --status ready --on 2027-01-14
linenloop care-education drop-pickup DROP-1 --pickup-code 4821 --on 2027-01-15
linenloop care-education credit-balance SUB-1
```

Credits move only through the ledger and never go negative; a grant
expires balance above the rollover cap as its own ledger line.
Pickup codes are stored only as SHA-256 hashes. One live drop per
locker, one live subscription per student.

## Billing splits

```sh
linenloop care-education charge-add --code CHG-1 --person RES-1 --kind laundry \
  --amount 10.01 --period-start 2027-01-01 --period-end 2027-01-31
linenloop care-education billing-split --institution CARE-1 \
  --period-start 2027-01-01 --period-end 2027-01-31
```

A charge splits by the person's stated billing mode at charge time
(person share rounded half away from zero once, institution takes
the remainder, shares always sum to the amount). Waived charges are
reported separately, never netted silently. These split records feed
the existing invoice surface; they are not a second ledger.

## Exit codes

Exit 1 (negative answer): `collection-list --overdue-as-of` with
overdue collections, `par-report` with shortages, `lost-list
--retention-due-as-of` with property due a decision, `billing-split`
if it ever failed to reconcile. Exit 2: typed validation, not-found,
conflict and state errors as usual.

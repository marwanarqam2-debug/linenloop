# Healthcare: ward protocols, sterile packs, theatre, outbreaks

The healthcare group (`linenloop healthcare ...`) governs hospital
linen rather than merely delivering it. It hangs off the existing
registers — hospital and care-home customers, their sites, items,
contracts, deliveries, wash batches and pooled stock — and adds
four governed workflows. Money is integer USD cents (entered as
decimal amounts, fractional cents refused); sterilisation
temperatures are tenths of a degree Celsius so no float decides
whether a cycle passed. No patient identity is stored: a theatre
case carries the hospital's opaque `case_ref` only.

Exit codes follow the house contract: `0` answered, `1` a negative
answer (protocols due audit, a failed compliance check, open
findings, an expiry sweep that found packs, undecided recall lines,
open outbreaks, pending response actions, stock still quarantined),
`2` unusable input via typed errors.

## Ward protocols

A protocol binds a hospital (optionally one site) and a ward type
to a wash program, change frequency, turnaround ceiling, audit
interval and item requirements with daily quantities and minimum
stock. Intensive care, neonatal, isolation and operating theatre
protocols must require sterile linen. An *enhanced* protocol is the
outbreak variant: thermal disinfection and barrier handling are
mandatory, and a per-kilogram surcharge prices the extra work.

```console
linenloop healthcare protocol-create --code PROTO-ICU --customer HOSP-1 \
  --site main --ward-type intensive_care --name "ICU protocol" \
  --program thermal_disinfect --beds 24 --change-hours 12 \
  --turnaround-hours 24 --effective-from 2027-01-01 --sterile
linenloop healthcare protocol-line PROTO-ICU --item GOWN-1 \
  --quantity-per-day 20 --min-stock 10 --sterile
linenloop healthcare protocol-status PROTO-ICU --status active
linenloop healthcare protocol-due --as-of 2027-03-01
```

Active protocols are immutable and unique per ward scope and
variant; requirements change while draft or suspended, so a
compliance check always judges against the protocol that was live.
`protocol-show` reports the estimated daily cost in exact cents
from requirement quantities and item rental prices.

## Compliance checks

A check names a protocol and evidence — a delivered delivery, a
finished wash batch, or both — and findings derive from records:
wash program against the protocol, delivered quantities against
minimum stock, unapproved items, damaged pieces, a failed batch,
and the enhanced-protocol rule while an outbreak covers the ward.

```console
linenloop healthcare compliance-run --code CHK-1 --protocol PROTO-ICU \
  --checked-at 2027-02-02T09:00 --delivery D-HOSP-1
linenloop healthcare compliance-show CHK-1
linenloop healthcare finding-resolve --finding 3 --decision resolved \
  --resolution "corrected on next run"
```

Scoring is declared basis-point arithmetic: critical findings cost
4000, major 1500, minor 500, floored at zero; any critical or major
finding fails the check (exit 1). Findings are resolved or accepted
one by one, and a critical finding cannot be closed by the checker
who raised it.

## Sterile packs and sterilisation

A pack type declares method, shelf life, storage bounds, unit price
and item contents. Individual packs are assembled, sterilised in a
cycle, issued to a site, opened or returned unopened, then
reprocessed or retired. Every move appends a pack event.

```console
linenloop healthcare pack-type-create --code PACK-GOWN --name "Gown pack" \
  --method steam --shelf-life-days 90 --price 25.00
linenloop healthcare pack-type-line PACK-GOWN --item GOWN-1 --quantity 2
linenloop healthcare pack-type-status PACK-GOWN --status active
linenloop healthcare pack-assemble --code SP-1 --pack-type PACK-GOWN \
  --assembled-on 2027-01-01
linenloop healthcare cycle-create --code CYC-1 --method steam \
  --steriliser STER-1 --started-at 2027-01-02T08:00 --packs SP-1,SP-2 \
  --capacity 50
linenloop healthcare cycle-complete CYC-1 \
  --finished-at 2027-01-02T09:00 --temperature 1340 --pressure 300 \
  --duration 30 --indicator pass --cost 10.00
linenloop healthcare pack-issue SP-1 --customer HOSP-1 --site main \
  --issued-at 2027-01-10T09:00
linenloop healthcare pack-expire --as-of 2027-05-01
```

A cycle pass whose temperature or duration falls outside the
method catalogue window is refused — record a failure instead, and
failed packs are quarantined. Cycle cost splits exactly across
packs. Expiry is the finish date plus shelf life; issuing or
opening after expiry is refused, sealed unexpired returns go back
to sterile, and the expiry sweep reports exactly which packs it
moved (exit 1 when it finds any).

## Recalls

A recall is scoped by cycle, pack type, holder customer and/or a
sterilisation window — at least one scope, and an empty scope is
refused. Initiating snapshots matching packs with their value and
moves them to `recalled`; packs already opened stay opened but
still need a confirmed-used disposition.

```console
linenloop healthcare recall-create --code REC-1 --reason "indicator failure" \
  --severity high --initiated-at 2027-01-12T09:00 --cycle CYC-1
linenloop healthcare recall-show REC-1
linenloop healthcare recall-disposition REC-1 --pack SP-2 \
  --disposition returned --at 2027-01-13T10:00
linenloop healthcare recall-close REC-1 --at 2027-01-14T10:00
```

Dispositions are returned, destroyed, reprocessed, confirmed-used,
not-found and waived (waived needs a note). Pending and not-found
lines block closure; a high or critical recall cannot be closed by
its initiator.

## Theatre procedures and cases

A procedure declares specialty, duration, turnover and a pack list
of mandatory and optional pack types. A case books one theatre for
duration plus turnover; overlapping bookings are refused naming the
conflicting case.

```console
linenloop healthcare procedure-create --code PROC-ORTHO --name Orthopaedic \
  --specialty orthopaedic --duration 90 --turnover 30
linenloop healthcare procedure-line PROC-ORTHO --pack-type PACK-GOWN \
  --quantity 2
linenloop healthcare procedure-status PROC-ORTHO --status active
linenloop healthcare case-schedule --code CASE-1 --customer HOSP-1 \
  --site main --procedure PROC-ORTHO --scheduled-at 2027-02-10T09:00 \
  --theatre T1 --case-ref REF-1
linenloop healthcare case-allocate CASE-1 --at 2027-02-09T09:00
linenloop healthcare case-start CASE-1 --started-at 2027-02-10T09:05
linenloop healthcare case-open-pack CASE-1 --pack SP-1 \
  --opened-at 2027-02-10T09:20
linenloop healthcare case-complete CASE-1 \
  --completed-at 2027-02-10T10:35 --unopened sterile
```

Allocation is first-expiry-first-out over sterile packs in date on
the case day; a mandatory shortfall refuses the whole allocation.
Completing a case settles unopened packs (sealed to sterile,
otherwise soiled or quarantined) and prices opened and wasted
packs (`--wasted SP-2`) in exact cents.

## Outbreaks and stock quarantine

Declaring an outbreak generates the response checklist its severity
demands — ward notification, enhanced laundry, stock quarantine,
extra collection, compliance audit, clearance review, plus theatre
review when critical — each due at a derived time. Naming an
enhanced protocol activates it in the same transaction.

```console
linenloop healthcare outbreak-declare --code OUT-1 --customer HOSP-1 \
  --site main --ward-type intensive_care --pathogen bacterial \
  --severity high --declared-at 2027-02-01T08:00 \
  --enhanced-protocol PROTO-ICU-E --min-clearance-days 7 \
  --required-checks 2
linenloop healthcare quarantine-create --code Q-1 --item SHT-H \
  --customer HOSP-1 --site main --quantity 25 --source customer \
  --reason "ward stock held" --at 2027-02-01T12:00 --outbreak OUT-1
linenloop healthcare outbreak-action OUT-1 --kind quarantine_stock \
  --decision done --at 2027-02-01T13:00 --cost 15.00
linenloop healthcare outbreak-advance OUT-1 --to contained \
  --at 2027-02-01T14:00
linenloop healthcare quarantine-decide Q-1 --disposition destroyed \
  --at 2027-02-03T09:00
linenloop healthcare outbreak-advance OUT-1 --to cleared \
  --at 2027-02-09T09:00 --note "two clear audits"
linenloop healthcare outbreak-advance OUT-1 --to closed \
  --at 2027-02-10T09:00 --note "response complete"
```

While an outbreak is open, standard-protocol compliance fails
critically, packs are not issued into the site until the enhanced
protocol is active, and a critical outbreak blocks elective cases.
Quarantined stock leaves its pooled balance under a named record
valued at replacement cents; disposition releases, destroys or
reprocesses it exactly once, and high/critical outbreak stock
cannot be decided by the person who quarantined it.

Clearance is earned: minimum days elapsed, the required passing
compliance checks against the enhanced protocol after containment,
no open critical findings, every action decided, and quarantine
stock dispositioned. Clearing suspends the enhanced protocol;
closing prices the response — action costs plus destroyed stock.

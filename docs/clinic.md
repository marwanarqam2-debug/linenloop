# Clinic: dental and vet practices, ambulance services, care at home

The hospital round ledgered wards and theatres. This round covers
the smaller, faster linen cycles around it: dental and veterinary
practices (chair and surgery linen, sterile packs for minor
operations, uniform programmes), ambulance services (crew
uniforms, blanket exchange at hospital doors, vehicle stock pars,
decontamination after infectious transports) and care-at-home
agencies (carer uniforms, client home linen packs, visit-linked
exchanges). Money is integer USD cents entered as decimal dollars
and parsed exactly; ratios are basis points. Patient, client,
visit and wearer references are synthetic codes only — an
uppercase prefix and a number, never a name — and the domain
refuses anything else. Dates and moments decisions depend on are
explicit flags; nothing reads the clock.

## Sites, units, programmes and pars

A site is one customer location of a kind the compatibility matrix
understands, carrying the capacity that kind is measured in
(chairs for practices, vehicles for ambulance stations, carers for
agencies), its decontamination turnaround SLA in hours and its
sterile-pack shelf life in days. Units are where stock sits: a
dental chair, a vet surgery, an ambulance, a client home. A
programme is the priced service a site runs, with a per-piece
price, an exchange fee, a decon fee per flagged piece and a period
minimum. Programme kinds must fit the site kind — an ambulance
station has no chair linen to sell. Par lines state what each unit
should hold of each item and the floor below which it is short;
pars across programmes may not promise a unit more pieces than it
can hold, and a programme activates only once it has pars.

```bash
linenloop --actor sam clinic site-add --code DENT-1 \
  --name "North Dental" --kind dental --customer CUST-DENT \
  --chairs 3
linenloop --actor sam clinic unit-add --code CHAIR-1 \
  --site DENT-1 --kind chair --ref SYN-101 --capacity 100
linenloop --actor sam clinic programme-add --code PROG-CHAIR \
  --site DENT-1 --kind chair_linen --name "Chair linen" \
  --starts-on 2027-02-01 --per-piece 0.85 \
  --exchange-fee 5.00 --decon-fee 3.00 --minimum 10.00
linenloop --actor sam clinic par-set --programme PROG-CHAIR \
  --unit CHAIR-1 --item towel --par 30 --min 10
linenloop --actor sam clinic programme-status PROG-CHAIR \
  --status active
linenloop clinic site-list --status active
linenloop clinic programme-show PROG-CHAIR
linenloop clinic par-list --programme PROG-CHAIR
```

## The exchange ledger and quarantine

Every movement is one exchange with item lines in
`item=delivered:collected:flagged` form. Flagged pieces are the
infection-flagged subset of the collection. Header totals are the
line sums and the variance is delivered minus collected, so
outstanding stock per programme, unit and item reconciles exactly;
collecting more than a unit holds refuses. A hospital blanket
exchange and a care visit exchange must carry the synthetic
reference of the transport or visit they serviced. Flagged pieces
open a quarantine case (`EX-2-Q` for exchange `EX-2`) with a
deadline one site SLA after the exchange moment. The case moves
`quarantined` → `decon` → `cleared`, or to `destroyed`; clearing
and destroying are second-person acts, turnaround is whole hours,
and a late release ledgers its SLA breach permanently.
Reconciling an exchange with a non-zero variance or flagged
pieces is likewise second-person, because that is when a shortage
or a decon charge becomes billable fact.

```bash
linenloop --actor sam clinic exchange-record --code EX-1 \
  --programme PROG-CHAIR --unit CHAIR-1 --kind delivery \
  --occurred-at 2027-02-01T08:00 --lines towel=20:0:0
linenloop --actor sam clinic exchange-record --code EX-2 \
  --programme PROG-CHAIR --unit CHAIR-1 --kind exchange \
  --occurred-at 2027-02-08T08:00 --lines towel=20:18:2
linenloop --actor jo clinic exchange-reconcile EX-2 --on 2027-02-09
linenloop clinic exchange-show EX-2
linenloop clinic outstanding --programme PROG-CHAIR
linenloop clinic quarantine-list --status quarantined
linenloop --actor sam clinic quarantine-move EX-2-Q \
  --status decon --on 2027-02-08T12:00
linenloop --actor jo clinic quarantine-move EX-2-Q \
  --status cleared --on 2027-02-09T07:00
```

## Sterile packs, wearers and visits

A sterile pack is sterilised on a date and expires one site shelf
life later; issuing an expired pack refuses, issuing needs the
synthetic reference of the procedure it serves, and a quarantined
pack can only be destroyed — re-sterilisation is a new pack with a
new expiry. `pack-expire-sweep` moves sterile packs past their
date to `expired` in one audited pass. Uniform wearers hold a
personal allocation under a uniforms programme with an exchange
cycle in days; `wearer-move --status exchanged` records a cycle
exchange and moves the due date forward, never backward. A care
visit is a scheduled call on a client home — one live visit per
home per day — and completing it requires the visit-exchange that
swapped the home's linen, checked exactly on programme, home,
kind and day.

```bash
linenloop --actor sam clinic programme-add --code PROG-STER \
  --site DENT-1 --kind sterile_packs --name "Minor ops packs" \
  --starts-on 2027-02-01 --per-piece 4.50
linenloop --actor sam clinic unit-add --code SURG-1 \
  --site DENT-1 --kind surgery --ref SYN-102 --capacity 60
linenloop --actor sam clinic par-set --programme PROG-STER \
  --unit SURG-1 --item sterile_pack --par 10
linenloop --actor sam clinic programme-status PROG-STER \
  --status active
linenloop --actor sam clinic pack-add --code PACK-1 \
  --programme PROG-STER --kind minor_ops \
  --sterilised-on 2027-02-01 --unit SURG-1
linenloop --actor sam clinic pack-move PACK-1 --status issued \
  --on 2027-02-10 --reference SYN-801
linenloop clinic pack-list --programme PROG-STER
linenloop --actor sam clinic pack-expire-sweep --as-of 2027-03-04
```

## Charge runs

A charge run bills one site for one period. It claims every
reconciled, unclaimed exchange of the site's programmes inside the
period — an exchange is billed exactly once, and voiding releases
its claims — and prices each programme exactly: delivered pieces
at the per-piece price, plus the exchange fee per exchange, plus
the decon fee per flagged piece, floored at the period minimum
when the programme traded at all. Surcharge and tax, each in basis
points, are computed once on the run total and apportioned back
to programme lines by largest remainder, so lines sum to the
total to the cent. Approval is second-person and after the period
ends; settlement is a third hand against the approver with a
settlement reference. Overlapping live runs for a site refuse.

```bash
linenloop --actor jo clinic exchange-reconcile EX-1 --on 2027-02-02
linenloop --actor sam clinic charge-run --code CHG-1 \
  --site DENT-1 --period-start 2027-02-01 --period-end 2027-02-28 \
  --surcharge-bps 1000 --tax-bps 2000
linenloop --actor jo clinic charge-approve CHG-1 --on 2027-03-01
linenloop --actor kim clinic charge-settle CHG-1 \
  --on 2027-03-05 --settlement-ref PAY-1
linenloop clinic charge-show CHG-1
linenloop clinic charge-list --site DENT-1
```

## Compliance and overview

A compliance evaluation ledgers one check for one site at one
explicit moment, scoped to all four concerns or one of them
(`sterile`, `decon`, `par`, `uniforms`), with a finding per
breach: packs expired or expiring inside a week, quarantine past
its decon deadline, pars below floor, wearers past their cycle.
The verdict is `pass` exactly when there are no findings;
`compliance-evaluate` exits 1 on `fail`. The overview digests
active sites by kind, programmes, sterile stock, open ledger ends,
quarantine pressure, due wearers, stale visits and unsettled
charge money; it is ready (exit 0) exactly when no decon case is
overdue, no expired pack sits on the shelf, no exchange is
disputed and no scheduled visit was left unworked in the past.
Doctor checks mirror the write-time invariants: compatibility
matrices, exchange headers against lines, flagged returns against
quarantine cases, charge lines against run totals, and
second-person approval, settlement and release.

```bash
linenloop --actor sam clinic compliance-evaluate --code CHK-1 \
  --site DENT-1 --checked-at 2027-02-10T09:00
linenloop clinic compliance-list --site DENT-1
linenloop clinic compliance-show CHK-1
linenloop clinic overview --as-of 2027-02-10
```

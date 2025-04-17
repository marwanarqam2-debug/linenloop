# Defence and emergency services

The `defence` command group serves uniformed customers whose linen
accounting an ordinary par-level contract cannot state: battalions
deploying with kitted linen, fire and police uniform programmes
where contaminated kit must be decontaminated before it returns to
service, and disaster-relief operations drawing on regional
stockpiles that may not cover every demand at once.

**Attribution, not authentication.** Wearer references, unit names
and the `--actor` name who the operator recorded as acting. There
are no credentials in this round, and a deployment row states only
the linen quantities and dates the operator chose to record.

Quantities are whole pieces and money is integer cents. Ratios are
basis points, rounded once, half away from zero; kit quantities
that must cover people round up. Dates are ISO days supplied by the
operator, so overdue and late answers replay exactly.

## Units and contracts

A unit (army, navy, air force, marines, fire, police, ambulance,
civil defence) sits under the customer who pays. A contract prices
pieces for one unit: wash price and replacement value per item, a
turnaround promise, an urgency surcharge in basis points applied
per late day on deployment returns, and a minimum charge. A
contract activates only once it prices at least one item, and a
unit cannot disband under live commitments.

```bash
linenloop --actor sam defence unit-add --code BN-1 \
  --customer MOD-01 --name "1st Battalion" --kind army \
  --personnel 120 --location "North Barracks"
linenloop --actor sam defence contract-add --code LAUN-1 \
  --unit BN-1 --kind laundry --starts-on 2027-01-01 \
  --ends-on 2027-12-31 --turnaround-hours 72 \
  --urgency-bps 500 --min-charge 100.00
linenloop --actor sam defence contract-line-add \
  --contract LAUN-1 --item BLANKET --unit-price 0.80 \
  --replacement 15.00 --par 300
linenloop --actor sam defence contract-status LAUN-1 --status active
linenloop defence contract-statement LAUN-1 \
  --period-start 2027-03-01 --period-end 2027-03-31
```

The statement charges deployment, decon and uniform liabilities in
the period they crystallised (closure, completion, return). The
minimum charge bites only in a period with some activity; a silent
period bills nothing.

## Deployment kits and deployments

A kit states linen per person plus a spare allowance; quoting it
for a headcount rounds each line up, so spares never shrink through
rounding. Kit and programme lines may only carry items the contract
prices. A deployment snapshots the quote — required pieces, wash
price, replacement value — so re-pricing never moves a deployment
already in the field.

```bash
linenloop --actor sam defence kit-add --code FIELD-KIT \
  --contract LAUN-1 --name "Field kit" --spare-bps 1000
linenloop --actor sam defence kit-line-add --kit FIELD-KIT \
  --item BLANKET --qty-per-person 2
linenloop defence kit-quote FIELD-KIT --personnel 100
linenloop --actor sam defence deployment-add --code DEP-1 \
  --kit FIELD-KIT --personnel 100 --starts-on 2027-03-01 \
  --ends-on 2027-03-20 --damage-bps 2500
linenloop --actor sam defence deployment-issue DEP-1 \
  --on 2027-03-01 --lines BLANKET=220,SHEET-D=110
linenloop --actor sam defence deployment-return DEP-1 \
  --on 2027-03-22 --lines BLANKET=200:10:10,SHEET-D=105:5:0
linenloop --actor sam defence deployment-status DEP-1 \
  --status closed --on 2027-03-22
```

Issue may fall short of the requirement — the shortfall stays on
the deployment — but never exceeds it. Returns grade every piece
good, damaged or lost, in tranches if needed; charges recompute
from cumulative counts, so a split return costs exactly what one
return would. Damaged pieces charge the deployment's damage share
of replacement, lost pieces charge it in full, and each late day
adds the contract urgency surcharge on the wash value, capped at
the wash value. A deployment closes only when every issued piece
is graded.

## Uniform programmes, issue and decontamination

Fire, police and ambulance units wear issued sets under a
programme: wearers, sets each wearer may hold at once, turnaround
days, and the decontamination protocol contaminated pieces must
meet. The per-wearer allowance counts sets still out, so one locker
cannot quietly absorb a station's stock.

```bash
linenloop --actor sam defence programme-add --code FIRE-UNI \
  --contract UNI-1 --name "Firefighter uniform" --wearers 40 \
  --sets-per-wearer 2 --turnaround-days 3 \
  --decon-protocol enhanced --damage-bps 2000
linenloop --actor sam defence programme-line-add \
  --programme FIRE-UNI --item TUNIC --qty-per-set 1
linenloop --actor sam defence issue-add --code ISS-1 \
  --programme FIRE-UNI --wearer FF-17 --issued-on 2027-04-01
linenloop --actor sam defence issue-return ISS-1 \
  --on 2027-04-03 --lines TUNIC=0:1:0:0,TROUSER=1:0:0:0
linenloop defence issue-overdue --as-of 2027-04-08
```

Return grading is `good:contaminated:damaged:lost`. Contaminated
pieces are accounted — the wearer brought them back — but not
serviceable; they wait for a decon batch. A batch draws at most
the issue's unbatched contaminated pieces and runs at the
programme's protocol or stricter (`standard` < `enhanced` <
`specialist`). Completion splits the batch into cleared, failed
and disposed pieces summing exactly to the batch; any failed or
disposed piece makes the batch `failed`, cost is charged per piece
processed, and the operator who queued the batch cannot complete
it.

```bash
linenloop --actor sam defence decon-add --code DECON-1 \
  --issue ISS-1 --contaminant smoke --protocol enhanced \
  --pieces 1 --cost-per-piece 9.00
linenloop --actor sam defence decon-status DECON-1 \
  --status in_process
linenloop --actor rue defence decon-complete DECON-1 \
  --on 2027-04-05 --cleared 1
```

## Stockpiles and relief allocation

A stockpile separates target depth, on-hand and reserved pieces;
available stock is on-hand minus reserved. Receipts may not exceed
building capacity, and issues or write-offs draw only on available
stock, so pieces reserved for a relief operation cannot be issued
out from under it. Every movement lands in the ledger.

```bash
linenloop --actor sam defence stockpile-add --code REG-1 \
  --name "Regional relief store" --kind regional \
  --location "Depot 4" --capacity 1000
linenloop --actor sam defence stockpile-line-set \
  --stockpile REG-1 --item BLANKET --target 200 --unit-cost 14.00
linenloop --actor sam defence stockpile-movement \
  --stockpile REG-1 --item BLANKET --kind receipt \
  --quantity 100 --on 2027-05-01 --reference GRN-1
linenloop defence stockpile-show REG-1
```

A relief operation is declared, mobilises, runs, demobilises and
closes; demands track allocated (promised) separately from
delivered (dispatched). Priority 1–5 weights the allocation split
under shortage: each operation's claim is outstanding pieces times
priority, shares are proportional to claims, whole pieces are dealt
by largest remainder with ties by operation code, and no operation
receives more than it still needs — pieces freed by a capped claim
redistribute by the same rule. The allocated total always equals
the smaller of available stock and total outstanding, to the
piece. A run that leaves demands short exits 1.

```bash
linenloop --actor sam defence relief-add --code FLOOD-1 \
  --name "River flood" --kind flood --location Lowtown \
  --starts-on 2027-05-02 --beneficiaries 2000 --priority 5
linenloop --actor sam defence relief-demand-add --op FLOOD-1 \
  --item BLANKET --needed 100
linenloop --actor sam defence relief-status FLOOD-1 \
  --status mobilising
linenloop --actor sam defence allocation-run --code ALLOC-1 \
  --stockpile REG-1 --item BLANKET --on 2027-05-03
linenloop --actor rue defence allocation-dispatch ALLOC-1 \
  --on 2027-05-04
```

A run reserves stock and marks demands allocated immediately, so a
second run sees the reduced position. Dispatch is segregated from
the run's creator and converts the reservation into a stockpile
movement and delivered pieces; cancellation releases both sides
exactly. An operation cannot close with allocated pieces never
dispatched.

## Readiness and overview

A readiness snapshot scores five dimensions in basis points, each
with its numerator and denominator stated on the line: contract
coverage, kit fill, uniform currency, decon clearance and
stockpile fill (capped per line, so overstocking one item cannot
mask another's gap). A dimension with nothing to measure scores
full. The overall score is the weighted mean; below 8,000 bps the
generate leaf exits 1. Publishing is segregated from generation.

```bash
linenloop --actor sam defence readiness-generate \
  --code READY-1 --as-of 2027-05-03
linenloop --actor rue defence readiness-publish READY-1 \
  --on 2027-05-04
linenloop defence overview --as-of 2027-05-03
```

The overview is the morning board: live deployments, overdue
issues, open decon batches, stockpile and relief shortfalls, and
reserved allocations, exiting 1 while anything needs attention.

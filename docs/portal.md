# Customer portal

The `portal` command group is the customer-facing layer over
records the plant already keeps. Customers, sites, contracts with
par levels, deliveries and service credits are read, never
re-recorded. What the portal adds is who may act for a customer,
the self-service ordering rules they order under, the orders
themselves, approval chains, usage figures that reconcile to
deliveries, SLA reporting packs, and notification preferences.

**Attribution, not authentication.** Portal account codes,
approvers, delegates and the `--actor` name who the operator
recorded as acting. There are no passwords, sessions or tokens in
this round, and nothing here proves who clicked. The value is the
trail: every order, decision and preference is named, dated and
audited. A deployment that exposes this to customers must put real
authentication in front of it and feed the authenticated identity
in as the actor.

Quantities are whole pieces and money is integer cents. Order
lines are valued at the contract rental price snapshot (contract
override first), so an order total never moves when prices change
later. Ratios are basis points, rounded once, half away from zero.

## Accounts and site grants

An account belongs to one customer, optionally homed at one site,
with a role that caps what it may do anywhere: `viewer`,
`orderer`, `approver`, `admin`. Accounts move
`invited -> active -> suspended -> active`; `closed` is terminal,
and closing is refused while orders await approval or delegations
are live. One live account per email per customer.

```bash
linenloop --actor sam portal account-add --code ORD-1 \
  --customer-code HTL-01 --name "Olga Orderer" \
  --email olga@harbour.example --role orderer --site north \
  --on 2027-01-04
linenloop --actor sam portal account-status ORD-1 --status active
linenloop portal account-list --customer-code HTL-01 --status active
linenloop portal account-show ORD-1
```

Site grants narrow an account per site (`view`, `order`,
`approve`). When any grant is active, the grants are the whole
scope: an account granted two sites reaches exactly those two,
whatever its home site says. Without grants the home site is the
scope; with neither, the account reaches every site of its
customer. The role caps the level from one side and the grant
from the other: a viewer with an `order` grant still only views,
and an approver granted `view` at a site cannot approve there.

```bash
linenloop --actor sam portal grant-add --account ORD-1 \
  --site south --access view
linenloop --actor sam portal grant-revoke --account ORD-1 \
  --site south --on 2027-02-01
```

## Ordering rules

A rule scopes to a customer, optionally narrowed to one site or
one contract, and states when orders may be placed (weekdays and
a daily window), the cut-off after which placement counts from
the next day for lead-time purposes, the lead days to delivery,
and min/max quantities per line and per order with a pack
multiple. Rules are effective-dated; two active rules for one
scope may not overlap, and resolution prefers contract over site
over customer. There is no default rule: with none in force,
self-service ordering refuses rather than guessing a window.

```bash
linenloop --actor sam portal rule-add --code RULE-1 \
  --customer-code HTL-01 --weekdays mon,tue,wed,thu,fri \
  --window-start 06:00 --window-end 18:00 --cutoff 14:00 \
  --lead-days 2 --min-total 10 --max-total 500 \
  --min-line 5 --max-line 300 --pack 5 \
  --effective-from 2027-01-01
linenloop --actor sam portal rule-line-set --rule RULE-1 \
  --item SHT-Q --min-qty 10 --max-qty 120 --pack 10 --par 80
linenloop portal rule-show RULE-1
linenloop --actor sam portal rule-retire RULE-1
```

A rule line overrides the bounds for one item and may override
the contract par used by suggestions.

## Suggested and placed orders

Suggestions top the site up to par: par (or the rule-line
override) minus the latest stock count on or before the placement
date, rounded up to the pack multiple, capped at the line maximum
and lifted to the line minimum, with every adjustment named. An
item with no count is suggested at full par and flagged
`counted=False`, never silently assumed stocked.

```bash
linenloop --actor sam portal stock-count --code CNT-1 \
  --account ORD-1 --contract C-1 --item SHT-Q --on-hand 63 \
  --counted-on 2027-01-30
linenloop portal suggest --account ORD-1 --contract C-1 \
  --placed-at 2027-02-01T10:00
```

Placement moments are explicit (`--placed-at`), never read from
the clock, so window and cut-off decisions replay exactly. The
delivery date must clear the lead days and fall on a contract
delivery weekday. Lines name contracted items only.

```bash
linenloop --actor sam portal order-create --code PO-1 \
  --account ORD-1 --contract C-1 --placed-at 2027-02-01T10:00 \
  --delivery-on 2027-02-03 --lines SHT-Q=50,TWL-B=100
linenloop portal order-show PO-1
linenloop portal order-list --customer-code HTL-01 --status draft
linenloop --actor sam portal order-cancel PO-1 --account ORD-1 \
  --reason "changed mind" --on 2027-02-01
```

`suggest` exits 1 when the suggested total falls outside the
rule's total bounds. Orders are drafts until submitted; cancelling
is the requester's or an admin's, from draft or pending approval.

## Approval chains

A policy states the thresholds above which an order needs
approval -- value in cents or pieces, either tripping the chain
-- the role required at the first level, how many levels deep the
chain runs (each next level one role higher, capped at admin),
and the hours before a pending step is overdue. Policies are
effective-dated and may not overlap for one scope. Submitting at
or below both thresholds, or with no policy in force, approves
immediately and records `auto_approved=1`.

```bash
linenloop --actor sam portal policy-add --code POL-1 \
  --customer-code HTL-01 --threshold-cents 10000 \
  --threshold-pieces 100 --role approver --levels 2 \
  --escalation-hours 48 --effective-from 2027-01-01
linenloop --actor sam portal order-submit PO-1 --on 2027-02-01
linenloop portal approval-pending --customer-code HTL-01 \
  --as-of 2027-02-02
linenloop --actor sam portal approval-decide PO-1 \
  --account APP-1 --decision approved --on 2027-02-01
```

Segregation is absolute: the requester never decides their own
order, at any level, even as admin. Steps are decided strictly in
level order; rejection skips the remaining steps. Escalation
raises an overdue step's required role one rank and stamps it; it
decides nothing by itself. `approval-pending` exits 1 while any
step is overdue, and `approval-escalate` exits 1 when it raised
any step.

Delegation lets a named account decide with the delegator's role,
inside its validity window and value cap, for the same customer
only; the step records both names. Overlapping delegations for
the same pair are refused, so authority at a date is unambiguous.

```bash
linenloop --actor sam portal delegation-add --code DEL-1 \
  --from-account APP-1 --to-account ORD-3 \
  --valid-from 2027-02-01 --valid-to 2027-02-28 \
  --max-cents 20000 --reason "approver on leave"
linenloop --actor sam portal delegation-revoke DEL-1 \
  --on 2027-02-15
linenloop --actor sam portal approval-escalate --as-of 2027-02-04
```

## Usage dashboard and snapshots

Usage reads completed deliveries only, inside an inclusive
period, aggregated by site, by item and by month from the same
delivery lines, with `reconciled` stating whether the three views
agree. Values price delivered pieces at contract rental. A
snapshot stores the aggregates immutably under a code; one per
customer, site scope and period, because a customer may already
have been shown the first figures.

```bash
linenloop portal usage-dashboard --customer-code HTL-01 \
  --period-start 2027-02-01 --period-end 2027-02-28
linenloop --actor sam portal usage-snapshot --code USE-2027-02 \
  --customer-code HTL-01 --period-start 2027-02-01 \
  --period-end 2027-02-28
```

`usage-dashboard` exits 1 if the views do not reconcile.

## SLA reporting packs

A pack snapshots one period's service on the service-level basis:
on time when the audit-stamped completion date is the scheduled
date or earlier, in full when every deliver line met its plan,
OTIF when both hold. Shortages and service credits inside the
period are summarised -- credits are read from the credit round,
never recomputed here. The OTIF target is snapshotted from the
customer's active service level. `otif_bps` is empty when nothing
completed: no data is not perfect service, and an empty pack
cannot be published.

```bash
linenloop --actor sam portal sla-generate --code SLA-2027-02 \
  --customer-code HTL-01 --period-start 2027-02-01 \
  --period-end 2027-02-28
linenloop portal sla-show SLA-2027-02
linenloop --actor sam portal sla-publish SLA-2027-02 \
  --on 2027-03-05
```

`sla-show` exits 1 when the pack missed its target.

## Notification preferences

Preferences are per account, event kind and channel: enabled or
not, a digest cadence (`immediate`, `daily`, `weekly`, `off`),
and optional quiet hours (which may wrap midnight). Event kinds:
`order_submitted`, `order_approved`, `order_rejected`,
`approval_requested`, `delivery_short`, `sla_pack_published`,
`credit_issued`. Channels: `email`, `sms`, `in_app`. With no
preference row, email and in-app default on at immediate cadence
and SMS defaults off.

Queueing an event records one row per active account -- queued,
or suppressed with the reason named (preference off, digest held,
quiet hours) -- so "why was I not told" always has an answer.
Nothing is sent: this round records what would be sent, and a
deployment wires its own mailer to the queue. There is
deliberately no `sent` status to fake.

```bash
linenloop --actor sam portal pref-set --account ORD-1 \
  --event order_approved --channel email --state off
linenloop portal pref-list --account ORD-1
linenloop --actor sam portal notify-queue --prefix NTF-1 \
  --customer-code HTL-01 --event order_approved --channel email \
  --subject "Order PO-1 approved" --queued-at 2027-02-02T10:00 \
  --reference PO-1
linenloop portal notify-list --status queued
```

## Overview

`overview` joins the round together for one customer -- accounts,
rule and policy in force, orders, overdue approvals, latest
published SLA pack, queued notifications -- and names the gaps
that would stop self-service working. It exits 1 while any gap
stands.

```bash
linenloop portal overview --customer-code HTL-01 \
  --as-of 2027-03-01
```

## Health checks

`doctor` carries portal invariants: order totals against lines,
grant and delegation customer scope, approval segregation, usage
and SLA reconciliation. Warnings name invited accounts, overdue
approvals, draft packs and queued notifications.

# Operations runbook

## Daily

1. `linenloop --db plant.db report par-shortages` — sites below par need a
   delivery planned. Exit code 1 means shortages exist (script-friendly).
2. Plan, pick, dispatch and complete deliveries with actual quantities:
   `delivery complete D-1 --delivered SHT-Q=118 --collected SHT-Q=110
   --damaged SHT-Q=2`. Variances are recorded, not smoothed over. Group
   the day's deliveries onto a route (`route create`, `route add-stop`,
   `route optimise`, `route load`) and dispatch the route once every
   delivery is picked; an overloaded van refuses to dispatch.
3. Wash collected stock: `wash create`, `wash line`, then `wash advance`
   through washing, drying, finishing. A failed batch goes to repair with
   `wash fail`, never back to the shelf.
4. `linenloop --db plant.db doctor` — deep checks (foreign keys, negative
   stock, invoice arithmetic) and record counts. Exit `1` means a check
   failed or warned; the output names which one. `linenloop health` is the
   cheap probe for schedulers and container healthchecks.
5. For unattended runs, add `--log-level INFO --log-format json` so each
   command leaves one structured line on stderr with its exit status and
   duration, while stdout stays clean for scripts.

## People, quality and safety

- `training compliance --as-of YYYY-MM-DD` and `staff expiring --as-of
  YYYY-MM-DD` exit `1` when anyone required is missing, expired or about
  to expire; roster assignment enforces the same rules at save time.
- Inspect finished lots before dispatch: `inspection open`, record
  defects, `inspection close` (exit `1` on rejection). Review
  `inspection pareto` monthly; the top defect codes are the process fix.
- Report near misses the day they happen. `action overdue --as-of
  YYYY-MM-DD` exits `1` while any corrective action is past due, and an
  incident cannot close until its actions are verified by a second
  person.

## Purchasing and stores

- `consumable reorder --plant NORTH` exits `1` at or below reorder
  level, with days of cover from recent issues. `dosing forecast`
  exits `1` when queued batches need more chemical than the store holds.
- Approve purchase orders and supplier invoices as a second person;
  `supplier-invoice match` exits `1` on dispute and names each variance.
  `purchase-order overdue --as-of YYYY-MM-DD` chases late deliveries.
- Count A items monthly, B quarterly, C half-yearly (`count abc` shows
  the classes); variances apply only on a second person's approval.

## Commercial

- `escalation expiring --within-days 90` exits `1` while a contract
  nears its end without a proposed renewal. Apply index escalation
  once per period; the cap and floor in the clause bind automatically.
- Deposits are a liability: `deposit position` is the held total for
  the balance sheet. Forfeiture needs a second person.
- Generate statements monthly (`statement generate`, review, then
  `statement send`); sent runs are immutable. `credit watchlist`
  exits `1` for watch/restricted or over-limit customers; assess
  before raising any limit, and let a second person apply it.

## Telemetry and optimisation

- Read meters at the same time daily; `meter consumption` needs
  bracketing readings. Allocate the day's plant meter across finished
  batches (`meter allocate`) and review `meter intensity` weekly --
  energy or water per kilogram drifting up is a machine or dosing
  problem before it is a bill.
- Plan wash loads from the queue (`load-plan create`) and check
  unplaced lots: they name the reason (no capable machine, too heavy).
- Optimise routes with windows (`route optimise-windows --preview`
  first); violations name overloads and driver-limit breaches.
- Snapshot KPIs monthly (`kpi snapshot`) so comparisons stay frozen.

## Approvals

Seed the standard workflows once (`workflow seed`), then work the
`approval inbox` daily: ageing shows what is stuck, `sla breaches`
what is late, and `sla escalate` records the escalation ladder.
Delegations are bounded and expiring by design — review
`delegation expiring` weekly, and `sod violations` monthly.

## Weekly / monthly

- Generate loss/damage charges from delivery variance
  (`charge generate --delivery D-1 --tolerance 2 --damage-unit 6.00`),
  review `report open-charges`, waive or dispute as needed.
- `invoice generate` per customer for the period — it prices deliveries
  through contract overrides and rate-card tiers and picks up pending
  charges — review `invoice lines`, then `invoice issue`. Issuing refuses
  to breach a credit limit.
- `invoice mark-overdue --as-of YYYY-MM-DD`, then
  `report customer-balances` for collections calls.
- `report delivery-variance` and `report stock-value` for loss review.

## Piece traceability routines

- Work the anomaly list after every scanner import
  (`scan lines SC-1 --outcome unknown_tag`): unknown tags are usually
  unregistered stock or a neighbouring plant's pieces, wrong-site
  scans are mis-deliveries until proved otherwise.
- Weekly: `piece loss-candidates --as-of DATE` and chase before
  declaring; `piece due --as-of DATE` then `piece sweep` retires what
  is at the plant and flags what must be collected first.
- For an infection-control enquiry, start from the batch
  (`trace forward WB-1`) or the site and date (`trace site`), and
  export the database before anyone tidies the register.

## Customer service routines

- Daily: `notify outbox --status queued` is the transport's work
  list; record outcomes with `notify sent` / `notify failed` so the
  delivery log stays truthful. Suppressed messages name the missing
  contact -- fix the contact, then requeue is not needed; the next
  event queues afresh.
- Weekly: `notify overdue --as-of DATE` (safe to rerun same-day),
  `case breaches --as-of MOMENT` for the service review.
- Monthly: assess service credits per service level, approve as a
  second person, apply against the period invoice. Generate customer
  documents from the stored records, never by editing a copy.

## Backup and restore

```bash
linenloop --db plant.db data backup backups/plant-2027-01-31.db
linenloop --db plant.db data export exports/plant-2027-01-31.json
linenloop --db restored.db data restore backups/plant-2027-01-31.db
```

Backups and exports are created `0600` and refuse to overwrite existing
files. Restore verifies integrity before copying anything. Keep backups
off the plant machine; the database file is the business.

## Month-end close

Create the period (`period add --code YYYY-MM`), journal the month
(`gl generate`, then `gl post-drafts`), run depreciation
(`asset depreciate --period YYYY-MM`), and sign off the checklist
(`period checklist` exits 1 while required items are outstanding).
A second person closes (`period close`); lock once the external
ledger agrees (`period lock`). Closed and locked periods refuse
back-dated journals, payments and deposits. A closed period can be
reopened with a reason; a locked one cannot.

## When something looks wrong

- `audit list --entity invoice` shows who did what, in order.
- `stock movements --item SHT-Q` explains any balance from the ledger.
- Errors carry stable codes (`error[conflict]: ...`); nothing is silently
  corrected, clamped, or skipped. Fix the input or the state, then retry.

## Container operation

The image keeps the database on the `/data` volume and runs as a non-root
user. `docker compose run --rm linenloop <command>` is the normal way in;
the healthcheck runs `linenloop health`, which also proves the volume is
writable. Upgrade by rebuilding the image — the volume is untouched.
Back up with `data backup`/`data export` from inside a run, not by copying
volume files while a command may be writing.

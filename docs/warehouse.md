# Warehouse: exports, BI semantic layer, data contracts

Data I saved report definitions, ran data-quality rules and kept
slowly-changing-dimension history. This round ships data out,
governs the metrics BI tools read, and writes down what a
producer promises a consumer. Source datasets, columns, measures
and dimensions come only from the report catalogue allowlist, so
an export mapping or metric formula can name nothing reporting
has not already curated. Money crosses as integer USD cents (a
`cents` target column is cents, never a float of dollars),
ratios are basis points, averages milli-units, and rendering is
deterministic: the same source rows always produce the same
payload bytes and the same SHA-256 checksum. Dates decisions
depend on are explicit; nothing reads the clock.

## Export targets, jobs and column mappings

A target is a named destination — warehouse, lake, BI extract or
file drop — with the format every job writing to it renders
(`csv` or `jsonl`) and a retention window. Pausing a target
stops every job that feeds it; retiring refuses while live jobs
point at it. A job binds one catalogue dataset to one target,
full or incremental behind a watermark column (number or date).
Its column mappings are the downstream schema: source column,
target column, target type (`integer`, `cents`, `milli`, `text`,
`date`) and the one coercion bridging them from a closed matrix
— identity, `scale1000`, `to_text`, `upper`/`lower`/`trim`,
`parse_int`, `parse_date`, `date_to_days`. A `cents` target only
accepts a `*_cents` source, so a plain count can never be
relabelled as money. Mappings are editable only in draft; an
active job's shape is what consumers read.

```bash
linenloop --actor sam warehouse target-add --code WH-1 \
  --name "Analytics warehouse" --kind warehouse \
  --destination wh.linenloop --owner DATA-TEAM
linenloop --actor sam warehouse job-add --code EXP-CUST \
  --name "Customers to warehouse" --target WH-1 \
  --dataset customers --owner DATA-TEAM \
  --load-mode incremental --watermark-column id
linenloop --actor sam warehouse job-column-add --job EXP-CUST \
  --source code --target customer_code --target-type text --not-null
linenloop --actor sam warehouse job-column-add --job EXP-CUST \
  --source kind --target kind --target-type text --coercion upper
linenloop --actor sam warehouse job-column-add --job EXP-CUST \
  --source credit_limit_cents --target credit_limit_cents \
  --target-type cents
linenloop --actor sam warehouse job-status EXP-CUST --status active
linenloop --actor sam warehouse run-execute --code RUN-1 \
  --job EXP-CUST --on 2027-02-02
linenloop warehouse run-render RUN-1
linenloop warehouse job-show EXP-CUST
```

## Runs: ledger, watermarks, retries

Executing a job ledgers the run with its exact row count,
payload byte count, checksum, the watermark span it covered and
the payload itself, so what was shipped can be re-read byte for
byte (`run-render`). An incremental run exports rows past the
watermark and advances it to the greatest value shipped — only
on success. A coercion or nullability failure is not an
exception that erases history: it ledgers a failed run naming
the row, column and value, leaves the watermark where it was,
and exits 1. Retrying is a new attempt chained to the failed
run, bounded by the job's `--max-retries`; a succeeded run is
never retried. Rewinding a watermark for a backfill
(`job-watermark-reset`) is an audited act allowed only while the
job is paused, and an export past `--max-rows` fails loudly
instead of truncating silently. Empty source values land as
null (empty in CSV, `null` in JSON lines), as the mapping's
default, or fail the run when the target is not nullable.

## Semantic layer: dimensions, metrics, usage

A dimension governs one catalogue dimension column of one
dataset — customer kind, item category — with a hierarchy level;
one dimension per dataset column, because two names for one
slice is how governed layers rot. A metric is a named formula
(`sum`, `count`, `average`, `min`, `max`, or `ratio_bps` over
two measures) ranging only over the dataset's allowlisted
measures. Drafts are editable and each edit bumps the version;
certification is a second-person act that freezes the definition
consumers trust, and deprecation refuses new usage and
evaluation while history stays readable. Evaluation aggregates
exactly, in total or grouped by a linked dimension, carrying the
numerator and denominator beside the rounded value.

```bash
linenloop --actor sam warehouse dimension-add --code DIM-KIND \
  --name "Customer kind" --dataset customers --column kind \
  --owner DATA-TEAM
linenloop --actor sam warehouse metric-add --code MET-CREDIT \
  --name "Total credit limit" --dataset customers --formula sum \
  --owner DATA-TEAM \
  --description "Sum of customer credit limits in cents" \
  --measure credit_limit_cents --unit cents
linenloop --actor sam warehouse metric-link-dimension \
  --metric MET-CREDIT --dimension DIM-KIND
linenloop --actor jo warehouse metric-status MET-CREDIT \
  --status certified --on 2027-02-01
linenloop warehouse metric-evaluate MET-CREDIT --dimension DIM-KIND
linenloop --actor sam warehouse usage-record --metric MET-CREDIT \
  --consumer BI-TEAM --used-on 2027-02-10 --queries 40 \
  --rows-returned 800
linenloop warehouse usage-top --period-start 2027-02-01 \
  --period-end 2027-02-28
```

Usage is recorded per metric, consumer and day and accumulates,
so a BI tool reporting twice never double-counts a day; only a
certified metric accepts usage. `usage-top` shows what the
business relies on, and the overview counts certified metrics
gone stale inside its window.

## Data contracts and compatibility

A contract binds a producer to a distinct consumer over one
dataset with two SLA terms: freshness in hours and completeness
in basis points. Its schema lives in versions of typed columns
(`integer`, `cents`, `bps`, `text`, `date`, `boolean`), at
least one of them a non-null key. Publishing is a second-person
act that diffs the draft against the published version and
classifies every change. Non-breaking: adding a nullable
column, relaxing nullability, widening a type along the closed
lattice (boolean to integer, cents or bps to integer, integer
or date to text). Breaking: removing a column, adding a
non-nullable column, tightening nullability, any other type
change, changing the key set. The classification dictates the
version bump — breaking demands a new major with minor zero,
compatible the same major with a greater minor — and publishing
enforces it, storing the classified changes and a SHA-256
schema fingerprint. `version-compatibility` is the dry run,
exiting 1 when breaking. A breaking publish against an active
contract opens a compatibility breach for the consumer.

```bash
linenloop --actor sam warehouse contract-add --code CON-1 \
  --name "Customers feed" --producer OPS --consumer BI-TEAM \
  --dataset customers --freshness-hours 24 \
  --completeness-bps 9900 --owner DATA-TEAM
linenloop --actor sam warehouse version-add --code VER-1 \
  --contract CON-1 --major 1
linenloop --actor sam warehouse version-column-add --version VER-1 \
  --column customer_code --column-type text --not-null --key
linenloop --actor sam warehouse version-column-add --version VER-1 \
  --column kind --column-type text
linenloop --actor sam warehouse version-column-add --version VER-1 \
  --column credit_limit_cents --column-type cents
linenloop warehouse version-compatibility VER-1
linenloop --actor jo warehouse version-publish VER-1 --on 2027-02-01
linenloop --actor sam warehouse contract-status CON-1 --status active
```

## SLA evaluation, breaches, overview

Evaluating an active contract compares the producer's latest
delivery moment and row counts against the promised terms.
Freshness is whole hours between the two explicit moments;
completeness is exact basis points, capped at 10000 so
over-delivery reads as whole. The evaluation is ledgered as a
check row, pass or breach, and each failed term opens a breach
the consumer acknowledges and a second person resolves;
`contract-evaluate` exits 1 on breach.

```bash
linenloop --actor sam warehouse contract-evaluate CON-1 \
  --checked-at 2027-02-10T08:00 --last-delivery-at 2027-02-10T06:00 \
  --rows-expected 1000 --rows-received 1000
linenloop warehouse breach-list --status open
linenloop warehouse contract-show CON-1
linenloop warehouse overview --as-of 2027-02-10
```

`warehouse overview --as-of DATE` digests active targets and
jobs, run outcomes and rows shipped in the window, active jobs
that have never succeeded, certified and stale metrics, and open
breaches. It is ready (exit 0) exactly when no breach is open,
no run failed inside the window and every active job has
shipped at least once. Doctor checks mirror the write-time
invariants: run ledgers reconciling payload, bytes and checksum,
retry chains, second-person certification and publication,
change counts against classified changes, and breach lifecycles.

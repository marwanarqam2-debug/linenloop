# Performance

Linenloop is a single-file SQLite application; its performance work is
about not doing work the operator did not ask for, and about keeping
the queries that remain index-backed. This guide records the current
design so regressions are recognisable.

## Startup

The CLI registers 159 command groups and roughly 800 leaves.
Importing every group module and registering every leaf on each
invocation cost most of a second before any command ran, so startup
is lazy in two places:

- `linenloop.cli.registry` maps each group to the module that
  registers it. `main` peeks at the requested group and imports and
  registers only that module; the other groups appear as stubs so
  help and error messages still list every group. `--help`,
  `--version`, unknown groups and unknown options build the full
  parser, so their output is exactly the documented one. A guard test
  keeps the registry identical to the full parser.
- Parsers are cached per environment-derived defaults and group.
  Argparse parsing does not mutate the parser, so reuse in-process
  (tests, embedding) is safe; callers must not mutate the result.

## Database open

Every command opens the database and calls `migrate()`. When the
stored schema version already equals the build's `SCHEMA_VERSION`,
`migrate()` returns immediately without importing the migration
scripts. A database newer than the build is refused loudly rather
than run against. Pending migrations still apply atomically, one
transaction each, with contiguity checked.

## Query plans

Child tables carry indexes on the foreign-key columns the domain
filters by. Schema v51 added the eleven tables a query-plan review
found scanning: invoice lines and payments by invoice, deposit
applications, event bill lines, and similar. The doctor's per-table
record counts run as chunked `UNION ALL` queries (SQLite caps
compound SELECT terms) instead of one query per table.

To check a query yourself:

```sql
EXPLAIN QUERY PLAN SELECT * FROM invoice_lines WHERE invoice_id = 1;
-- SEARCH invoice_lines USING INDEX idx_invoice_lines_invoice
```

## Benchmarks

The `bench` group times named queries against budgets in
milli-milliseconds, judged on the median, with a regression flag when
a median runs more than 20% slower than the previous run. Budgets are
deliberately tight for indexed point lookups (`customer_lookup`,
`invoice_lines`: 5 ms) and for the no-op schema check
(`schema_current`: 2 ms); scan-shaped reports get 20-50 ms. Operator
overrides live in `benchmark_budgets` and win over the defaults.

Seed deterministic data before benchmarking an empty database:

```bash
linenloop --actor sam loadfix generate --code LF-1 --scale small
linenloop --actor sam bench run-all --code-prefix WEEKLY
linenloop bench list
```

## What is not optimised, on purpose

- Full-parser builds for `--help` and the command reference: correct
  and complete beats fast there.
- Doctor (`health_report`) runs every invariant check; `health` is
  the cheap liveness probe for healthchecks.
- No connection pooling or caching layer: one process, one command,
  one transaction boundary per mutation.

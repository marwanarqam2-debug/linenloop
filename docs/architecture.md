# Architecture

Linenloop is layered so rules are testable without a terminal:

1. **Declarations** — `errors`, `money`, `validation`: typed errors with
   stable codes, exact USD-cent arithmetic, and input validators that fail
   loudly instead of clamping or defaulting.
2. **Store** — `db`: SQLite connection, append-only contiguity-checked
   migrations, one transaction boundary per multi-row write
   (`BEGIN IMMEDIATE`, nested calls join the outer transaction), and the
   audit trail every mutation writes to.
3. **Domain** — `customers`, `sites`, `contacts`, `items`, `contracts`,
   `inventory`, `deliveries`, `laundry`, `rate_cards`, `pricing`,
   `charges`, `billing`, `billing_runs`, `receivables`, `csv_interchange`,
   `edi`/`edi_export`, `vehicles`, `routes`, `route_planning`,
   `route_execution`, `plants`, `transfers`, `repairs`, `machines`,
   `reports`, `plant_reports`, `portability`, the people modules `staff`,
   `leave`, `training`, `roster`, `inspections`, `incidents` and
   `actions`, the purchasing modules `suppliers`, `purchase_orders`,
   `receipts`, `supplier_invoices`, `consumables`, `dosing`,
   `cycle_counting` and `valuation`, the commercial modules `tax`,
   `escalation`, `renewals`, `deposits`, `statements`, `claims`,
   `credit`, `telemetry`, `load_optimisation`, `route_optimisation`
   and `kpi`,
   plus the pure derivation
   modules `scheduling`, `forecasting`, `recurring`, `rostering` and
   `sampling` (no persistence;
   services `wash_planning` and `demand` gather inputs and persist
   results): state machines,
   cross-entity rules (a delivery needs an active contract on a contract
   delivery day; a wash line's program must match the batch; issuing an
   invoice checks the credit limit; route dispatch checks simulated load
   against vehicle capacity), and set-based SQL reporting. No queries in
   loops for aggregation SQL can do; the pricing resolver preloads its
   tables in four queries. Schema migrations live in `migrations` and are
   append-only.
4. **CLI** — the `cli` package: parse, call, format. `cli.common` owns
   rendering and parser registration; one module per command group
   (`catalogue`, `facilities`, `workshop`, `operations`, `accounts`,
   `planning`, `interchange`, `people`, `compliance`, `purchasing`,
   `stores`, `commercial`, `telemetry`, `pieces`, `system`) registers its leaves.
   Text or JSON, one exit-code contract (0 answered, 1 negative/partial,
   2 unusable input).
5. **Observability** — `observability` (structured logging, text or
   one-JSON-object-per-line, on stderr only), `health` (the liveness
   probe and the deeper doctor checks), `metrics` (Prometheus text
   exposition read from the database at scrape time) and
   `error_tracking` (unexpected exceptions fingerprinted, grouped and
   resolvable, with an optional operator webhook). The domain never
   prints; diagnostics go through the `linenloop` logger tree with a
   closed set of structured fields.

Stock lives in pools (`plant`, `customer`, `transit`, `wash`, `repair`,
`retired`) with materialised balances plus an append-only movement ledger,
so any balance can be explained. Balances never go negative; an overdrawing
movement is refused inside its transaction and rolls back whole. Plant-side
pools carry a plant dimension (`plant_id`, with `0` the unassigned legacy
pool), so multi-plant operators see each building's shelf, wash and repair
stock separately while single-plant databases keep working untouched.

Money is integer USD cents everywhere. Prices enter as decimal strings and
fractional cents are refused. Tax is computed once on an invoice subtotal,
rounded half-up, so lines always sum to the invoice total.

The runtime has no third-party dependencies: Python 3.10+ standard library
and one SQLite file. Development tools (pytest, ruff, mypy, pip-audit) are
pinned in `uv.lock` and installed in CI with `pip install -e ".[dev]"`. The
container image installs from the same lockfile, runs as a non-root user,
and healthchecks with `linenloop health` against the data volume. Releases
are built and smoke-tested by the release workflow and published to PyPI
through OIDC trusted publishing — there is no API token to leak.

Piece traceability is a second ledger under the pools: `pieces` holds
current state, `piece_events` is append-only, and every scan -- single
or bulk -- is judged by one classifier in `piece_lifecycle` before it
may move a piece. Anomalous scans are stored in `scan_lines` with
their outcome and move nothing. Doctor checks for subsystems live in
sibling `health_*` modules so `health` itself stays a thin composer.

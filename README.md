# Linenloop

Linenloop is an operations CLI for industrial linen rental and commercial
laundry businesses: the companies that rent sheets, towels, table linen and
uniforms to hotels, hospitals and restaurants, collect the soiled stock,
wash it, and deliver clean stock back on a route.

It tracks customers and contracts with par levels, the item catalogue and
stock pools (plant, customer site, in transit, in wash, repair, retired),
planned deliveries and collections with planned-versus-actual quantities,
wash batches, invoicing and payments in USD cents, and a full audit trail
of every mutation. Data lives in a single SQLite database file you own —
no server, no account, no third-party runtime dependencies.

## Quick start

```bash
pip install .
linenloop --db plant.db init
linenloop --db plant.db --actor sam customer add --code HTL-01 --name "Harbour Hotel" --kind hotel --credit-limit 5000.00
linenloop --db plant.db --actor sam item add --code SHT-Q --name "Queen sheet" --category sheet --rental 1.85 --replacement 24.00 --weight-grams 650
linenloop --db plant.db customer list
linenloop --db plant.db --json report stock-value
linenloop --db plant.db health
```

Every command accepts `--json` for machine-readable output. Exit codes are
consistent: `0` answered, `1` negative or partial answer (for example a
par-shortage report that found shortages), `2` unusable input or
environment. Mutations require an actor (`--actor` or `LINENLOOP_ACTOR`)
and are written to the audit trail. Money is entered as decimal amounts
(`1.85`) and stored as integer USD cents; fractional cents are refused
rather than rounded.

## Concepts

- **Par levels.** A contract line states how many pieces of an item must be
  on site at the customer at all times. `report par-shortages` lists every
  active contract line below par and exits `1` when any exist, so a
  scheduler can alert on it.
- **Stock pools.** Every piece sits in exactly one pool: `plant`,
  `customer`, `transit`, `wash`, `repair` or `retired`. Balances are
  materialised for reporting, but every change also writes a movement
  ledger row, so any balance can be explained. Balances never go negative.
- **Variance is data.** Deliveries record planned and actual quantities for
  both clean deliveries and soiled collections. Undelivered stock returns
  to the plant; short collections stay visible in
  `report delivery-variance` instead of being smoothed over.
- **Wash programs.** A batch runs one program (standard, whites hot,
  colours, delicate, thermal disinfect) and refuses items from another
  program or loads over its machine capacity. A failed batch goes to
  repair, never silently back to the shelf.
- **Billing from actuals.** Invoices are generated from what was actually
  delivered in the period, topped up to contract minimums, with tax
  computed once on the subtotal. Issuing checks the customer's credit
  limit against everything outstanding.
- **Sites and contacts.** A customer has sites (address, access notes,
  delivery window, coordinates) that contracts serve, and contacts by role
  — operations, billing, housekeeping — with one primary per role.
- **Rate cards.** Negotiated pricing lives on rate cards with volume
  tiers, assigned to contracts from an effective date. Price precedence is
  contract-line override, then the assigned card's tier for the delivered
  quantity, then the catalogue. Active cards are immutable; a price change
  is a new card.
- **Plants and transfers.** Stock pools are per plant once plants are
  named; contracts and deliveries are served by a plant (the default
  plant unless named). Inter-plant transfers dispatch into a transit
  pool held against the destination, receive partially, split damaged
  pieces into repair, and write losses off explicitly.
- **Repair bench.** Repair orders reserve pieces from a plant's repair
  pool, inspection sorts repairable / condemned / return-as-is, and
  labour-plus-parts costing flags repairs that approach replacement
  value before the money is spent.
- **Machines and upkeep.** Washers and dryers are registered per plant
  with programs and capacity that wash batches must respect; maintenance
  schedules fall due by days or wash cycles, and downtime events feed
  availability reporting.
- **Wash scheduling.** Queued batches are sequenced onto registered
  machines inside their shifts and blackouts, with program changeover
  time and due times from delivery commitments. Schedules are drafted,
  inspected for lateness, then applied to pin batches to machines.
- **Forecasting and par advice.** Delivered history per contract and
  item, zero-filled by calendar day, feeds a weekday-seasonal forecast
  with intervals; par recommendations cover lead-time demand plus
  safety stock at a chosen service level, and backtests score the
  model on held-out history.
- **Recurring deliveries.** Contract weekdays generate planned
  deliveries for a window, topping sites up to par, with existing
  deliveries and out-of-contract dates reported as named conflicts.
- **Interchange.** One CSV file per entity imports and exports through
  the same domain rules as the CLI, with bad rows reported by number;
  LLX1 fixed-format files (see `docs/edi.md`) carry deliveries and
  invoices to partners who still batch by file, with control totals and
  checksums verified on parse.
- **Receivables.** Month-end invoicing runs draft one invoice per
  customer, need a second person's approval, then issue as a batch.
  Credit notes correct issued invoices without rewriting them, dunning
  escalates overdue balances through named levels, and customer payments
  allocate across open invoices with any remainder held as visible
  customer credit.
- **Loss and damage charges.** Collection shortfalls beyond a tolerance
  and pieces recorded damaged generate pending charges, which the next
  invoice picks up. Charges can be waived with a reason or disputed while
  the customer queries them; voiding an invoice releases its charges back
  to pending.
- **Routes.** Deliveries for a day group onto a vehicle in visit order.
  The load is simulated stop by stop — clean out, soiled in — against
  both gram and piece capacity, and dispatch refuses an overloaded van.
  Stops can be ordered by nearest neighbour from the depot using site
  coordinates.

- **People and rosters.** Staff carry a role, home plant, contracted
  minutes and -- for drivers -- licence and medical expiry. Leave is
  requested, decided against the annual allowance, and blocks rostering.
  Training courses declare which roles must hold them and how long a pass
  lasts; the compliance matrix names who is current, expired or missing.
  Assigning a roster shift enforces all of it plus working-time rules:
  overlap, eleven hours' rest, daily and rolling-weekly caps, breaks and
  consecutive days. Hours reporting prices overtime at time-and-a-half.
- **Quality inspection.** A lot gets an AQL sampling plan when the
  inspection opens -- sample size from the lot band, accept number set so
  a lot at the AQL passes nineteen times in twenty. Inspectors record
  defects against a coded vocabulary; any critical defect rejects the lot
  outright. Rejected lots are rewashed, repaired, quarantined or scrapped,
  moving the stock in the same transaction as the decision. Pareto and
  first-pass-yield reports show where rejections come from.
- **Safety.** Incidents and near misses are reported, investigated with a
  root cause, and closed only when their corrective actions are verified
  by a second person. Overdue actions escalate by age; the days-since
  board is computed from records, not a whiteboard.

- **Purchasing.** Suppliers carry payment terms, lead times and a
  catalogue mapping their SKUs (drums, bales) onto consumables and linen
  items with pack quantities. Purchase orders snapshot catalogue prices,
  need a second person's approval, and receive goods partially with
  rejections reasoned. Supplier invoices pass a three-way match -- order,
  receipt, invoice -- before approval and payment; variances dispute the
  invoice with every difference named.
- **Chemicals and dosing.** Consumable stock is integer base units by
  plant with a movement ledger and FIFO cost layers. Dosing rules state
  quantity per kilogram per wash program with a floor; dosing a batch
  issues its chemicals all-or-nothing at FIFO cost, so chemical cost per
  kilogram washed is measured. Reorder reporting shows days of cover.
- **Counting and valuation.** Items class ABC by annual movement value;
  cycle counts snapshot system quantities, record physical counts, and
  apply variances only on a second person's approval. Consumable stock
  values under FIFO and weighted average side by side, difference named.

- **Commercial depth.** Tax jurisdictions carry effective-dated rates
  assigned per site, so a reissued invoice uses its own period's rate.
  Contracts escalate against published price indices with cap and floor,
  and renewals are proposed, priced and approved into successor
  contracts. Deposits and bonds are held as a liability and applied,
  refunded or forfeited (second person) against obligations. Statement
  runs freeze opening, movements and closing per customer; insurance
  and loss claims track excess and recovery; credit scores derive from
  observed payment behaviour with every component named.

- **Telemetry and optimisation.** Utility meters record cumulative
  readings that must not go backwards; batch consumption is measured
  where sub-metered and otherwise allocated from the plant meter by
  load weight, reconciling exactly and labelled as allocated. Wash
  loads pack queued lots by programme, weight and due time without
  mixing programmes or exceeding machine capacity. Routes optimise
  with site time windows, vehicle load tracking through the round and
  2-opt improvement, never returning a worse order than given. A KPI
  dashboard reports operational, financial, quality, people and
  utility-intensity measures per period, with frozen snapshots.

- **Piece traceability.** Individually tagged pieces (barcode with check
  digit, or RFID) sit under the pooled balances: each piece has a
  lifecycle state, wash count, age and last scan. Bulk scanner imports
  judge every line -- unknown, duplicate, wrong site or plant, illegal
  transition -- and store the anomaly list instead of silently
  overwriting the register. Trace reports answer the infection-control
  questions in both directions: where a batch's pieces were delivered
  next, what shared a wash with a piece, and which pieces were at a
  site on a date, reconstructed from the immutable event ledger. Life
  rules retire pieces by wash count or age (flagging, not retiring,
  pieces still at customers), and loss attribution names whose pieces
  go missing, what they cost, and whether they came back.

- **Customer-facing service.** Notification rules bind events
  (delivery, shortage, invoice, overdue) to contact roles through
  templates whose placeholders are validated against what each event
  can supply; messages queue in an outbox with a delivery log,
  bounded retries and suppression records instead of silent drops --
  transport stays the operator's choice. Invoices, statements and
  delivery notes generate as structured documents rendered to text,
  HTML (every value escaped) or JSON and stored with a content hash.
  OTIF service levels measure on-time-in-full per delivery and price
  shortfalls as service credits a second person approves into credit
  notes. Complaint cases carry severity-based SLA timers for first
  response and resolution, root-cause requirements for serious cases,
  and breach reporting that keeps late responses on the record.

- **Finance depth.** A chart of accounts with role mappings turns
  operational events -- invoices, payments, credit notes, supplier
  bills, deposits, depreciation -- into balanced journal entries that
  export as CSV for the external ledger; regeneration is refused, not
  duplicated, and corrections are reversals. Budgets compare against
  posted actuals by cost centre and plant, including unbudgeted
  spend. Machines and vehicles sit on a fixed-asset register with
  straight-line or declining-balance depreciation that never writes
  below residual value. Cash-flow forecasts bucket open receivables
  and payables by due week and are stored for forecast-versus-actual
  review. Month-end close runs a signed checklist, needs a second
  person to close, and locks back-dated posting and cash recording.

- **Sustainability and lifecycle.** Water, energy and carbon per
  kilogram washed by plant and programme, from metered batch
  consumption divided by load weight; carbon uses operator-entered
  emission factors with their source recorded, and unfactored kinds
  are named rather than treated as zero. Intensity targets judge the
  same arithmetic. Textiles leave by named end-of-life routes --
  reuse, recycle, rag, donation, landfill -- with mass recorded, and
  the mass balance reconciles stock received and pieces commissioned
  against disposals, losses and what remains, reporting variance
  instead of hiding it. Uniform wearers carry fitting profiles with
  size-exchange history; hotel room types model par from rooms,
  occupancy, pieces per room and par sets against contract par.

- **Access and API.** Application users with PBKDF2-hashed passwords,
  lockout and a named password policy; roles over a fixed permission
  catalogue with last-admin guards; scoped API keys stored hashed,
  shown once, with expiry and rotation. A stdlib HTTP JSON API serves
  the domain behind those keys — routing, scope checks, pagination, a
  single error envelope and persisted per-key rate limiting — with an
  OpenAPI document generated from the route table and drift-tested.
  Webhook subscriptions sign every payload (HMAC-SHA256) and retry
  with recorded backoff until they succeed or go dead.

- **Workflow and approvals.** Versioned workflow definitions with
  guarded transitions (amount, role, not-the-starter, field guards),
  quorum approval requests that apply purchase-order and credit
  outcomes when they pass, amount-band policies, bounded expiring
  delegation, segregation-of-duties rules with a strict-actor mode,
  SLA clocks with an escalation ladder, and an approval inbox with
  ageing and decision-latency reporting.

- **Simulation and planning.** A discrete-event plant simulation
  (machines, shift windows, seeded arrivals) with queue waits,
  utilisation and lateness; capacity what-if variants ranked by cost
  under a service constraint; contract profitability with NPV and
  payback; Monte Carlo loss and demand distributions with
  value-at-risk; demand scenarios fitted from delivery history with
  holdout backtesting. Scenarios and runs persist with their seeds,
  so every number replays exactly.


- **Data platform.** A report builder over a curated dataset
  catalogue: definitions are user data, so table and column names
  resolve only through a closed-world allowlist and every value is a
  bound parameter -- nothing in a definition becomes SQL text.
  Saved definitions version, run to CSV/JSON/HTML/Markdown, and
  schedule with partial-failure recording. Data-quality rules
  (not-null, unique, range, orphan, stale, duplicate code) run over
  the same allowlist, quarantine violating rows for a human decision,
  and score each table from its rules' latest runs.
  Slowly-changing-dimension capture gives as-of reads and field-level
  history for key entities, and audit analytics report activity
  volume, actor dormancy and unusual bursts.


- **Logistics depth.** Territories with exclusive site assignment,
  coverage and workload balance; distance zones per plant with
  half-open bands, classification and fee quotes; vehicle service
  schedules due by date or odometer with downtime and cost per km;
  fuel purchases measured full-tank to full-tank with anomaly
  detection; driver-hours compliance (daily/weekly limits, breaks,
  rest) from recorded shifts and route execution; proof of delivery
  storing only the SHA-256 of the signature, with photo metadata and
  exception re-attempts; dynamic re-routing that replans pending
  stops around exceptions with ETAs and window misses; and
  subcontractor carriers with scoped rate tables, quoting and
  settlement variance.


- **Resilience and scale.** A backup registry that pins hash, size,
  schema version and per-table counts, verification that re-opens
  the file read-only, restore drills into throwaway targets, and
  retention that keeps daily plus weekly copies; point-in-time
  restore from a snapshot manifest plus audit replay plan (the audit
  detail is not a row image, and the plan says so); database
  maintenance (analyse, vacuum, integrity, index inventory) recorded
  as runs; benchmarks with milli-millisecond budgets and regression
  comparison; deterministic seeded load fixtures; concurrency retry
  with optimistic locking; and scale snapshots with growth reporting
  and a guarded explain. Doctor now fails until a backup is
  registered and a drill has passed -- a database with no tested
  restore is not healthy.

## Logging and health

Diagnostics go to stderr, separate from command output, so JSON on stdout
stays parseable in scripts:

```bash
linenloop --db plant.db --log-level INFO --log-format json customer list
```

`LINENLOOP_LOG_LEVEL` and `LINENLOOP_LOG_FORMAT` set the defaults.
`linenloop health` is a cheap liveness probe (integrity and schema
version) suitable for container healthchecks; `linenloop doctor` runs the
deeper checks — foreign keys, negative stock, invoice arithmetic,
overpayments, allocation and credit reconciliation — and prints record
counts for every table. `linenloop metrics` prints operational gauges
(stock by pool, open balances, backlogs) in Prometheus text format for
a scraper. Unexpected internal errors are recorded and grouped under
`linenloop errors list` until resolved, and can be POSTed to an
operator-configured webhook (`LINENLOOP_ERROR_WEBHOOK_URL`).

## Docker

```bash
docker build -t linenloop:local .
docker run --rm -v linenloop-data:/data linenloop:local init
docker compose run --rm linenloop --actor sam customer list
```

The image installs from the committed lockfile, runs as a non-root user,
and keeps the database on the `/data` volume. See `docker-compose.yaml`.

## Documentation

- [Command reference](docs/commands.md) — every group, command and flag,
  with a worked example day.
- [LLX1 interchange format](docs/edi.md) — fixed-format delivery and
  invoice files, control totals and checksums.
- [Performance](docs/performance.md) — lazy startup, schema checks,
  query plans, benchmark budgets.
- [Platform](docs/platform.md) — plugins, connectors, scheduled
  jobs, configuration as code, diagnostics.
- [Commercial depth](docs/commercial-depth.md) — tenders, margin
  guardrails, price experiments, variations, ABC costing.
- [Workforce](docs/workforce.md) — skills matrix, shift bidding,
  overtime optimisation, payroll preparation, absence analytics.
- [Energy optimisation](docs/energy-optimisation.md) — tariffs,
  load shifting, heat recovery, water reuse, abatement curves.
- [Textile science](docs/textile-science.md) — fabric specs, wash
  chemistry validation, lab gates, repair economics, design loops.
- [Analytics and ML-lite](docs/analytics.md) — cohorts, anomaly detection,
  elasticity, churn prediction and experiments, from scratch.
- [Risk and insurance](docs/risk-and-insurance.md) — risk register, continuity,
  corporate insurance, audit management and compliance calendar.
- [Customer success](docs/customer-success.md) — onboarding, health
  scores, churn risk, whitespace, QBR packs and references.
- [Production engineering](docs/production.md) — tunnel washers, batch
  sequencing, labour standards, line balancing and OEE.
- [Procurement and inventory optimisation](docs/sourcing.md) — purchasing
  plans, supplier rebates, consignment, VMI and spare-parts bands.
- [Tenancy and configuration](docs/tenancy.md) — tenants, isolation,
  per-tenant configuration, feature flags, themes and locales.
- [Architecture](docs/architecture.md) — layering, transaction boundaries,
  and the rules each module owns.
- [Operations runbook](docs/runbook.md) — daily and monthly routines,
  backup and restore, and what to check when something looks wrong.
- [Security](docs/security.md) — file permissions, the actor model, and
  what the audit trail does and does not prove.
- [Contributing](CONTRIBUTING.md)
- [Changelog](CHANGELOG.md)

## Development

```bash
pip install -e ".[dev]"
pytest
ruff check . && ruff format --check .
mypy
python3 scripts/check_duplication.py src tests
```

Python 3.10 or newer. The runtime is standard-library only; development
tools are pinned in `uv.lock` and audited in CI with pip-audit.

## Licence

MIT. See [LICENSE](LICENSE).

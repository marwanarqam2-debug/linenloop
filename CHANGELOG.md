# Changelog

All notable changes to Linenloop are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.88.0]

### Added

- Plugin marketplace definitions, extension sandboxing rules and API versioning depth: listings with semver versions and compatibility ranges, second-person review pipeline, sandbox permission manifests with risk scoring against tier ceilings, pinned installations with breaking-upgrade guards, API lifecycle with deprecation notice enforcement, compatibility matrix, usage metering and exact revenue-share splits; 39 CLI leaves under `addons`, schema v78, export v73.

## [0.87.0]

### Added

- Textile recycling partners, fibre-to-fibre tracking and EPR depth: end-of-life lots with composition summing to exactly 10000 bps, sorting mass balance to the gram, partner capacity and accepted-fibre caps, chain-of-custody shipments, recycled output batches with yield and contamination, verified recycled-content claims, EPR obligations with exact fee accrual and settlement; 40 CLI leaves under `circular`, schema v77, export v72.

## [0.86.0]

### Changed

- Consolidation XVI: plugin manifest validation split from the registry, approval decisions split from requests, ledger reporting split into `gl_reports`, workforce ops leaves converted to the call-handler table (leaf set unchanged), and numeric validators split into `validation_numbers` re-exported from `validation`; campus and attire were born on the shared records shapes, so no retrofit was needed. No behaviour change, schema v76, export v71.

## [0.85.0]

### Added

- Fashion rental, costume hire and workwear retail fitting: garment catalogue and ensembles with completeness checks, bookings with cleaning-buffer conflict detection and exact price snapshots, deposit ledger, late fees capped at replacement, graded damage with second-person approval, member tiers and credits, fitting appointments and alterations, cleaning turnaround queue; 40 CLI leaves under `attire`, schema v76, export v71.

## [0.84.0]

### Added

- Universities, boarding schools and sports academies: institutions with term calendars and shared crew capacity, halls with occupancy-derived par, changeover waves with crew-conflict checks, teams and fixtures with exact kit accounting, fitting sessions, student credit ledger, lost property, charge runs apportioned exactly and peak plans; 40 CLI leaves under `campus`, schema v75, export v70.

## [0.83.0]

### Changed

- Consolidation XV: founding migrations move to `migrations_early` (registry content identical), CLI handler adapters split into `cli.handlers`, energy ops leaves converted to the compact spec table (leaf set and help unchanged), contract variation application split from drafting, and flow/biddesk common wrapper aliases retired in favour of the shared records shapes; no behaviour change, schema v74, export v69.

## [0.82.0]

### Added

- Tender library with versioned, second-person-approved answer blocks and expiry guards, opportunity pipeline, bid/no-bid scorecards with weights summing to exactly 10000 bps, competitor intelligence, submission checklists, win/loss reviews with price-gap analysis and lessons feeding the library; 39 CLI leaves under `bid-desk`, schema v74, export v69.

## [0.81.0]

### Added

- Multi-site load balancing with exact integer allocation across capacity and link ceilings, bottleneck analysis with exact-rational queue waits, theory-of-constraints cycles and constraint history, drum-buffer-rope policies, throughput accounting and capacity/outage/surge scenarios; 38 CLI leaves under `flow`, schema v73, export v68.

## [0.80.0]

### Changed

- Consolidation XIV: split eight of the largest modules into cohesive submodules (permission catalogue, ABC cost pools, health score configs, tender competitors, telemetry meters, and the logistics fleet, piece scan and tender margin CLI leaves), public APIs preserved via re-exports, no behaviour change.

## [0.79.0]

### Added

- Dental and vet practices, ambulance services and care-at-home: sites/units/programmes with closed kind-compatibility, sterile packs with shelf-life expiry, exchange ledger with exact outstanding reconciliation, infection-flagged quarantine and decon, wearer uniforms and home visits, charge runs apportioned to the cent and compliance evaluation; 40 CLI leaves under `clinic`, schema v72, export v67.

## [0.78.0]

### Added

- Serviced apartments, holiday parks and student halls: properties and units with kind-fit rules, linen packs at exact par with second-person activation, seasons with peak uplift, bookings and changeovers with unit/crew conflict checks, student term contracts, damage claims, charge runs with exact apportionment and peak plans; 39 CLI leaves under `stay`, schema v71, export v66.

## [0.77.0]

### Changed

- Consolidation XIII: people2 and warehouse commons call the shared
  records shapes directly (wrapper aliases and local second-person
  copies deleted); the coded-table allowlist splits into core and
  vertical halves (no file over 500 lines); survey responses, the
  pure offset search, textile vocabulary/trends and the people2 and
  textile CLI leaf tables split at real seams. No schema or export
  change.

## [0.76.0]

### Added

- Warehouse export targets, jobs and run ledger with watermarks, row counts and checksums; BI semantic layer dimensions and metrics with certification and usage tracking; data contracts with schema versions, breaking-change compatibility checks, freshness/completeness SLAs and breach records; CLI leaves under `warehouse`, schema v70, export v65.

## [0.75.0]

### Added

- Apprenticeship programmes with cohorts, mentors, milestones and assessments; wellbeing programmes, initiatives and surveys with exact scoring and absence linkage; shift-pattern templates with fatigue and rotation rules, pattern optimisation under coverage/rest/fairness constraints, and overtime allocation fairness; CLI leaves under `people2`, schema v69, export v64.

## [0.74.0]

### Changed

- Consolidation XII: leisure and factory commons call the shared
  records shapes directly (wrapper aliases and local second-person
  copies deleted); one grade-band helper in `arithmetic` replaces
  the SPC/factory copies; report-schedule execution and spare
  optimisation split at real seams. No schema or export change.

## [0.73.0]

### Added

- Factory plants, lines and shifts; per-role workwear programmes with paint-shop lint-free and ESD regimes, coded workers with lockers and changeover, garment issues with repair/loss rules, paint contamination batches with second-person validation, ESD resistance testing in exact ohms, repair-or-replace thresholds, exact charge runs apportioned by line and shift, and compliance audits; CLI leaves under `factory`, schema v68, export v63.

## [0.72.0]

### Added

- Stadiums and venues with fixture calendars, gym chains and sites with membership tiers, towel programmes with exchange counts and loss, spa treatment linen and sessions, matchday turnaround jobs, exact charge runs, season passes and peak demand plans; CLI leaves under `leisure`, schema v67, export v62.

## [0.71.0]

### Changed

- Consolidation XI: civic and SPC commons call the shared records
  shapes directly (wrapper aliases deleted); one second-person rule
  in `records` replaces six per-vertical copies; shared
  `add_months`/`effective_range`/`ranges_overlap` in `validation`
  replace seven copies; abatement curve arithmetic, zone
  classification, OEE period aggregation and onboarding lifecycle
  split at real seams for file-size health. No schema or export
  change.

## [0.70.0]

### Added

- Statistical process control charts with run rules and signals, process capability studies, gauge repeatability and reproducibility, bias and linearity studies, supplier quality audits and scorecards, calibration linkage and nonconformance trending, all in exact integer arithmetic; CLI leaves under `spc`, schema v66, export v61.

## [0.69.0]

### Added

- Council frameworks and call-offs, social housing linen programmes with voids and tenancy packs, procurement lots, bids and scored awards, public KPI periods with service credits, disclosure packs and budget-year spend tracking; CLI leaves under `civic`, schema v65, export v60.

## [0.68.0]

### Changed

- Consolidation X: agri and depot commons drop their wrapper aliases
  for the shared records shapes; simulation summary statistics,
  database inventory, webhook deliveries, data-quality runs and
  purchase plan line edits split into their own modules. Behaviour
  is preserved; no schema or export change.

## [0.67.0]

### Added

- Depots and shift patterns, driver and warehouse uniform programmes and issues, cold-chain garment programmes with clo-rated ensembles, rotation allowances and inspections, agency kits with deposit and loss-charge identity, locker and shower towel welfare counts, peak agency demand plans and exact charge runs; 36 CLI leaves under `depot`, schema v64, export v59.

## [0.66.0]

### Added

- Farm holdings and sites, seasonal worker cohorts with garment issues, food-factory hygiene programmes and audits, harvest peak plans, soil and contamination charges apportioned exactly, and accommodation linen blocks and weeks; CLI leaves under `agri`, schema v63, export v58.

## [0.65.0]

### Changed

- Consolidation IX: efleet/capital common wrapper aliases retired in favour of the shared records shapes; scan classification split from piece lifecycle writes; drill runs split from the backup registry; quote approvals split from margin guardrails; heat arithmetic split from exchanger records; asset disposal split from the register. Behaviour preserved.

## [0.64.0]

### Added

- Credit insurance policies with per-customer insured limits and claims, factoring batch preparation, facilities with covenant tracking and second-person waivers, investor reporting packs; CLI leaves under `capital`, schema v62, export v57.

## [0.63.0]

### Added

- Electric vehicle and depot charger registry in exact watt-hours, time-of-use tariffs, metered charging sessions, charge planning against departure and peak caps, battery state-of-health, route carbon optimisation in exact grams and driver wellbeing checks; 39 CLI leaves under `efleet`, schema v61, export v56.

## [0.62.0]

### Changed

- Consolidation VIII: construction and pharma commons reduced to
  aliases onto the shared record shapes, PPE checks split from
  garment issues, out-of-spec investigations split from test
  results, and dosimeter dose evidence split from sterilisation
  batches. Behaviour preserved; no schema or export change.

## [0.61.0]

### Added

- Cleanroom grades and GMP garment programmes, gowning qualification, sterilisation batches with second-person release, bioburden/endotoxin results with OOS investigation and CAPA, IQ/OQ/PQ validation protocols and deviations; CLI leaves under `pharma`, schema v60, export v55.

## [0.60.0]

### Added

- Construction sites, crews and worker-coded garment issues with soil/contamination pricing, PPE-for-trades checks, tool and plant hire with off-hire inspections and damage/loss charges, subcontracted laundry batches with quality-checked settlement, welfare-unit servicing and site charges apportioned across trades; CLI leaves under `construction`, schema v59, export v54.

## [0.59.0]

### Changed

- Consolidation VII: smart-plant and market commons retrofitted onto
  the AZ shared shapes (cents/count/bps checkers, record aliases,
  child inserter, audit/stamp), status moves via `move_status`,
  calibrations split from sensors, portfolio analysis split from
  portfolio snapshots, and the condition-monitoring overview split
  from model prediction. Behaviour preserved; no schema or export
  change.

## [0.58.0]

### Added

- Dynamic pricing rules with basis-point multipliers, guardrails, effective dating and simulation over existing rate resolution; capacity auctions with lots, bids, uniform-price clearing and exact settlement; contract portfolio snapshots, optimisation analysis, renewal candidates and scenarios; 36 CLI leaves under `market`, schema v58, export v53.

## [0.57.0]

### Added

- Sensor registry and calibration, file-based telemetry ingestion with per-row typed failures, dedupe and out-of-order handling, rollups and alert rules, predictive maintenance with remaining-life assessments and work orders, digital twin flow with bottleneck and what-if analysis; 36 CLI leaves under `smart-plant`, schema v57, export v52.

## [0.56.0]

### Changed

- Consolidation VI: defence/retail commons retrofitted onto the AZ
  shared shapes (record aliases, child inserter, cents/count/bps
  checkers), shared day helpers in `validation`, `arithmetic.bps_share`,
  CLI leaf-spec DSL split into `cli.spec`, and fleet textile
  economics reporting split from per-repair assessment. Behaviour
  preserved; no schema or export change.

## [0.55.0]

### Added

- Laundrette stores and machines with cycles, till sessions and cash reconciliation, wash-and-fold subscription plans with credits/rollover/expiry, loyalty points ledger and tiers, consumer orders, refunds and chargebacks; 36 CLI leaves under `retail`, schema v56, export v51.

## [0.54.0]

### Added

- Military units and laundry contracts, deployment kits and deployments, fire/police uniform programmes with issue/return and contamination/decontamination batches, disaster-relief stockpiles, relief operations and shortage allocation with exact splits, readiness reporting; 36 CLI leaves under `defence`, schema v55, export v50.

## [0.53.0]

### Changed

- Consolidation V: shared domain shapes extracted from the vertical
  commons -- `records.audit_row`/`stamp`/`fetch_coded_row`/
  `child_inserter`/`move_status`, `validation.cents_checker`/
  `count_checker`/`moment_text`, `arithmetic.round_fraction` -- and
  the esg/events/intl/maritime/portal/energy/healthcare/hospitality/
  finance2/workwear/foodbev commons retrofitted onto them; write
  shapes split into `records_write` (re-exported from `records`).
  Behaviour preserved; no schema or export change.

## [0.52.0]

### Added

- Portal accounts and site grants, self-service ordering rules with par suggestions, approval chains with delegation and escalation, usage dashboard snapshots, SLA reporting packs and notification preferences; 36 CLI leaves under `portal`, schema v54, export v49.

## [0.51.0]

### Added

- Countries/regions and plant assignments, effective-dated tariff lanes with exact duty, cross-border transfers and customs declarations, document language packs with completeness, timezone/DST-aware delivery windows and compliance reports; 36 CLI leaves under `intl`, schema v53, export v48.

## [0.50.0]

### Changed

- Consolidation IV and performance: lazy command-group loading via a guarded registry, migrate() no-op on current schema (newer schemas refused), foreign-key and report-shaped indexes (schema v51-v52), doctor counts in chunked UNION ALL, tighter benchmark budgets, maritime/events leaves on the shared compact spec, and reporting splits for overtime, absence, water reuse, load shifting and textile design. See `docs/performance.md`.

## [0.49.0]

### Added

- Venues and holds, per-attendee linen packages, event bookings with damage-deposit ledger, delivery/collection windows, graded counts, gym/spa towel depth profiles and post-event settlements reconciling exactly; 36 CLI leaves under `events`, schema v50, export v47.

## [0.48.0]

### Added

- Ports, vessels, routes, voyages and port calls; ship linen programmes and cruise turnarounds with capacity feasibility; airline blanket programmes and flight services; rail sleeper services, carriages and depot cycles; period billing with exact largest-remainder splits; 36 CLI leaves under `maritime`, schema v49, export v46.

## [0.47.0]

### Changed

- Consolidation III: shared compact CLI argument spec (`cli.common.spec`) adopted across leaf tables, franchise local `_args` retired, dead aliases removed, tender document checklist and price experiment results split at real seams.

## [0.46.0]

### Added

- ESG report definitions and reports over scope 1/2/3 inventories in exact milli-grams, audit-ready evidence packs with hashes, customer carbon statements reconciling to the milli-gram, science-based targets tracking, assurance findings and disclosure items; 50 CLI leaves under `esg`, schema v48, export v45.

## [0.45.0]

### Added

- Franchisees and agreements with territory grants and plant assignments, royalty statements and marketing fund, shared-service cost pools and allocations, network benchmarking, compliance audits and findings, transfers and opening projects; 53 CLI leaves under `franchise`, schema v47, export v44.

## [0.44.0]

### Changed

- Consolidation II: catering leaves via the `call_handler` factory (with nested negative-answer paths), shared strict-integer/cents boundary checks in `validation` adopted by the vertical commons, a shared audited-insert shape in `records` adopted by care-education and the older creator modules, the coded-table allowlist split into `records_tables`, and foodbev/careedu test seeds via the shared factories. No schema or export change; behaviour, audit actions and exit codes preserved.

## [0.43.0]

### Added

- Care homes and schools/universities: institutions and houses, synthetic resident/pupil codes, personal garment bags and label-coded garments, segregation rules, safeguarding-aware collections and handovers, term calendars and demand profiles, subscription plans and student laundry credits, locker drops, lost property and billing splits; 53 CLI leaves under `care-education`, schema v46, export v43.

## [0.42.0]

### Added

- Restaurant groups and central billing splits, per-site table-linen programmes with derived par, daily service days, chef-wear assignments and soil exchanges, hygiene checklist audits with corrective actions, soil grading, loss/breakage liability and menu seasons; 50 CLI leaves under `catering`, schema v45, export v42.

## [0.41.0]

### Changed

- Consolidation: shared coded-entity create/insert and child-row scaffolding in `records`, a `call_handler` CLI leaf factory applied across treasury, healthcare, hospitality, workwear, supply-chain and the older CLI groups, and a shared customer-site seed factory for vertical tests. No schema or export change; behaviour, audit actions and exit codes preserved.

## [0.40.0]

### Added

- Bank accounts, movements, transfers and liquidity; currencies, FX rates and invoice FX preparation on the USD ledger; payment gateways and settlement reconciliation; dunning policies, runs and payment promises; revenue recognition schedules; 50 CLI leaves under `treasury`, schema v44, export v41.

## [0.39.0]

### Added

- Dock doors, supplier delivery windows and appointments; cross-dock lanes, shipments, sortation and flow; returns centres with intakes, grading and dispositions; trolley fleet and maintenance; 50 CLI leaves under `supply-chain`, schema v43, export v40.

## [0.38.0]

### Added

- PPE categories, requirements, assets, issues, inspections, fit tests and escalations; garment personalisation specs and orders; locker banks, assignments and collection rounds; home-laundry versus rental cost models and scenarios; 48 CLI leaves under `workwear`, schema v42, export v39.

## [0.37.0]

### Added

- Occupancy forecasts and demand runs from room types, banqueting event packages/orders/bills/tasks, spa and pool towel programmes with exchange points and counts, seasonal staffing profiles and derived plans; 50 CLI leaves under `hospitality`, schema v41, export v38.

## [0.36.0]

### Added

- Hospital ward linen protocols and compliance checks, sterile pack types/packs/cycles/recalls, theatre procedures and cases with pack allocation, infection outbreaks with stock quarantine and clearance; 50 CLI leaves under `healthcare`, schema v40, export v37.

## [Unreleased]

## [0.35.0] - 2023-12-25

### Changed

- Duplication recovery: commons arithmetic merged into
  `linenloop.arithmetic` (one rounding rule); CLI status-handler
  factories in `cli.common`; `records.list_by_status`,
  `list_coded_by_status`, `list_child_rows` and
  `fetch_customer_assessment` replace repeated list/fetch shapes;
  shared meter seeding in tests; tender intel/pricing CLI, textile
  spec reports and payroll export split into their own modules.
  Behaviour preserved; no schema or export-format change.

## [0.34.0] - 2023-12-25

### Changed

- Consolidation: doctor checks for textile, energy, workforce,
  tenders and platform declared as data tables run by the shared
  loop; variation/ABC command groups, textile compatibility and
  skill gap analysis split into their own modules. Behaviour
  preserved; no schema or export-format change.

## [0.33.0] - 2023-12-25

### Added

- Platform: plugin/extension API with closed-catalogue sandboxing
  (no eval/exec); file-based import connectors framework with
  path confinement; scheduled jobs engine with retries and
  dead-letter handling; configuration as code export/import with
  diff and drift detection; admin diagnostics bundle with
  redaction. Schema v39, export format v36, doctor checks.

## [0.32.0] - 2023-12-25

### Added

- Commercial depth: tender/bid management with competitor intel
  and price buildups; margin guardrails and quote approvals;
  pricing experiments; contract variation orders; customer
  profitability with activity-based costing reconciling exactly
  to the cent. Schema v38, export format v35, doctor checks.

## [0.31.0] - 2023-12-25

### Added

- Workforce depth: skills matrix with assessments, requirements
  and gap reports; open-shift posting, bidding and award policies
  reusing roster gates; overtime optimisation; payroll preparation
  export (hours and allowances, gross only, no tax); absence
  analytics. Schema v37, export format v34, doctor checks.

## [0.30.0] - 2023-12-24

### Added

- Energy and utilities optimisation: time-of-use tariffs with
  band coverage, interval billing, comparison, ratchets and
  escalation; load shifting; heat-recovery modelling; water-reuse
  loops; demand-response events; carbon abatement cost curves;
  load profiles, energy audit and scenarios. Integer arithmetic
  throughout. Schema v36, export format v33, doctor checks.

## [0.29.0] - 2023-12-24

### Added

- Textile science: versioned fabric/item engineering specs with
  approval and supersession; wash-programme chemistry validation
  against spec limits (temperature, pH, chlorine, peroxide, alkali,
  mechanical action); compatibility checks and lab gates for
  shrinkage, colourfastness and tensile strength; repair-vs-replace
  economics; wear-life modelling; item design proposals with
  feedback from lab and repair evidence. Schema v35, export format
  v32, matching doctor checks.

## [0.28.0] - 2023-12-24

### Changed

- Consolidation round, behaviour preserved: a shared
  `records.list_select` joined-list helper replaces the repeated
  optional-filter/order/limit shape across entity list functions;
  doctor checks are declared as data and run by one shared
  `run_count_checks` loop; oversized modules split at real seams
  (rebate claims, carrier assignments, consignment payables,
  capacity variants, reroute planning, fixture rows, churn and
  OEE-loss reports, changeover rules, driver-hours reports,
  repair execution, workflow spec parsing, VMI proposals,
  time-study analysis, and five CLI sections). No schema or
  export-format change.

## [0.27.0] - 2023-12-24

### Added

- Analytics and ML-lite, all statistics from scratch on the
  standard library: cohort retention/revenue analysis; anomaly
  detection with robust statistics (MAD, IQR, EWMA); price
  elasticity by log-log OLS with inference; churn/loss prediction
  by logistic regression with seeded splits, AUC and explanations;
  experiment framework with deterministic assignment, power and
  decision reports. Schema v34, export format v31, matching doctor
  checks.

## [0.26.0] - 2023-12-24

### Added

- Risk and insurance: risk register with inherent/residual scoring,
  appetite, controls, reviews and heat map; business continuity
  plans with dependencies, exercises and findings; corporate
  insurance policies, renewal pipeline, claims and loss-ratio
  analytics; audit management with findings and second-person
  verification; regulatory compliance calendar with deterministic
  occurrences and evidence-metadata completion. Schema v33, export
  format v30, matching doctor checks.

## [0.25.0] - 2023-12-24

### Added

- Customer success: onboarding checklist templates and plans with
  a go-live readiness gate and overdue escalation; contract health
  scores with named weighted components, frozen snapshots and
  trend; churn-risk rules with evidence, watchlist and movement;
  whitespace upsell/cross-sell analysis against peer segments; QBR
  pack generation with stored hashed packs and prior-quarter
  comparison; reference customers with consent lifecycle, fatigue
  guard and site-visit tracking. Schema v32, export format v29,
  matching doctor checks.

## [0.24.0] - 2023-12-24

### Added

- Production engineering: tunnel washer modelling with compartments,
  transfer intervals, capacity/bottleneck and what-if analysis plus
  tracked runs; batch sequencing optimisation against a changeover
  matrix (exact for small plans, local search above, never worse
  than FIFO); labour standards and time studies with outlier
  screening and published standards; line balancing with takt,
  precedence and efficiency reporting; OEE tracking with a seeded
  loss tree, stop events, Pareto and period reports. Schema v31,
  export format v28, matching doctor checks.

## [0.23.0] - 2023-12-24

### Added

- Procurement and inventory optimisation: demand-driven purchasing
  plans with safety stock, need-by dates, second-person approval
  and conversion to draft purchase orders; supplier contracts with
  retroactive rebate tiers, accrual from documents and capped
  claims; consignment stock held-not-owned with consumption
  payables and reconciliation; vendor-managed inventory min/max
  agreements, proposals and compliance scoring; spare-parts VED
  criticality with service-level min/max optimisation; sourcing
  digest reports. Schema v30, export format v27, matching doctor
  checks.

## [0.22.0] - 2023-12-24

### Added

- Tenancy and configuration: tenant registry with membership of
  customers, sites, plants, users, staff and contracts; isolation
  reporting and guards over the reference graph; declared typed
  per-tenant configuration with tenant/global/default resolution,
  history and audit; feature flags with deterministic rollout and
  per-tenant overrides; document themes with contrast validation and
  text/HTML preview; locale profiles with date, number, money and
  percent formatting (English UI text). Schema v29, export format
  v26, matching doctor checks.

## [0.21.0] - 2023-12-24

### Added

- Backup registry, verification, restore drills, retention and
  freshness; point-in-time restore manifest and audit replay plan;
  database maintenance runs and index inventory; benchmark budgets
  with regression comparison; seeded load fixtures; concurrency
  retry and optimistic locking; scale snapshots, growth reports and
  guarded explain; export-spec drift doctor check. Doctor fails
  until a backup is registered and a drill has passed. Schema v28,
  export format v25, matching doctor checks.

## [0.20.0] - 2023-12-24

### Added

- Territories and distance zones with coverage, balance,
  classification and quotes; vehicle maintenance schedules and
  events; fuel consumption segments and anomalies; driver-hours
  compliance; proof of delivery with hashed signatures; dynamic
  re-routing on exceptions; subcontractor carriers with rate tables
  and settlement. Schema v27, export format v24, matching doctor
  checks.

## [0.19.0] - 2023-12-24

### Added

- Report builder: curated dataset catalogue as the identifier
  allowlist, definition validation, saved versioned definitions,
  runner with bound values only, CSV/JSON/HTML/Markdown outputs,
  scheduled runs with partial-failure recording.
- Data-quality rules and runs over the same allowlist, quarantine
  queue with accept/fix decisions, per-table quality scores and
  seeded built-in rules; slowly-changing-dimension history with
  as-of reads; audit analytics with unusual-activity findings.
  Schema v26, export format v23, matching doctor checks.

## [0.18.0] - 2023-12-24

### Added

- Discrete-event simulation core and plant simulation with
  shift-aware dispatch, seeded even/Poisson arrivals and a database
  fleet loader; persisted scenarios and runs with per-kind parameter
  allowlists, failure recording and run comparison.
- Capacity what-if analysis with break-even and sensitivity, contract
  profitability simulation with NPV/payback, Monte Carlo loss and
  demand simulation with VaR, demand scenarios with backtesting and
  seasonality, capacity headroom reporting. Schema v25, export
  format v22, matching doctor checks.
- CLI splits at real seams: approval/SoD/SLA groups out of the
  workflow CLI module, webhook/API groups out of access.

## [0.17.0] - 2023-12-24

### Added

- Generic workflow engine: versioned definitions validated for
  reachability and dead ends, instances with guarded transitions and
  a full event history, seeded purchase/credit/contract approvals.
- Quorum approval requests with veto rejection, policy bands by kind
  and amount, apply hooks into purchase orders and credit limits,
  bounded delegation with cycle checks, segregation-of-duties rules
  enforced in strict-actor mode, SLA escalation ladder, approval
  inbox with ageing, workload and latency reports. Schema v24,
  export format v21, matching doctor checks.

## [0.16.0] - 2023-12-24

### Added

- Application users with PBKDF2-hashed passwords, password policy,
  failed-login lockout; roles over a fixed permission catalogue with
  last-admin guards and seeded defaults; scoped API keys hashed at
  rest, shown once, with expiry, rotation and usage accounting.
- Stdlib HTTP JSON API over the domain: route table as data, key
  authentication and scope checks, pagination, one error envelope,
  unknown-field refusal, persisted per-key rate limiting, and an
  OpenAPI 3.1 document generated from the routes with a drift test.
- Webhook subscriptions with HMAC-signed payloads, fan-out enqueue,
  injected transport, exponential-backoff retry log and dead-letter
  state; access-review, dormancy and failed-login reports. Schema
  v23, export format v20, matching doctor checks.

## [0.15.0] - 2023-12-24

### Added

- Utility intensity per kilogram by plant and programme from metered
  batch consumption; carbon from operator-entered emission factors
  with sources recorded and unfactored kinds named; per-plant
  intensity targets with progress judgement.
- Textile end-of-life disposals by route (reuse, recycle, rag,
  donation, landfill) with mass, tagged-piece retirement in the same
  transaction, diversion rate, and a mass balance reconciling stock
  received and pieces commissioned against disposals, losses and
  remaining stock with variance reported.
- Uniform wearers with fitting profiles, size exchanges with history,
  and size-demand rollups for purchasing.
- Hotel room-type par modelling from rooms, occupancy, pieces per
  room and par sets, compared with contract par and held stock, with
  occupancy scenarios; export format v19 and matching doctor checks.
- Module splits at real seams: GL chart from journal entries,
  commercial money groups from tax/escalation, and purchasing CLI
  converted to handler tables.

## [0.14.0] - 2023-12-24

### Added

- General ledger: chart of accounts, role mappings, cost centres,
  balanced journal entries with posting, reversal and CSV export.
  Journal generation from invoices, credit notes, customer and
  supplier payments, supplier invoices and deposits, refusing
  regeneration instead of duplicating.
- Budgets versus posted actuals by cost centre and plant, including
  unbudgeted spend, with approval freezing and period copying.
- Fixed-asset register for machines and vehicles with straight-line
  and declining-balance depreciation, monthly runs that journal
  themselves, and disposal accounting.
- Cash-flow forecasting from open receivables and payables bucketed
  by due week, stored runs, negative-week warnings and
  forecast-versus-actual comparison.
- Accounting periods with a seeded month-end checklist, second-person
  close, locking, and enforcement against back-dated journals,
  depreciation, payments and deposits; export format v18 and
  matching doctor checks.

## [0.13.0] - 2023-12-24

### Added

- Notification templates with per-event placeholder validation,
  rules binding events to contact roles (customer rules beat global),
  and an outbox with dedupe keys, suppression records, delivery log
  and bounded retries. Generators for delivery scheduled/completed/
  shortage, invoice issued and overdue sweeps; no real sending.
- Document generation for invoices, statements and delivery notes as
  structured data rendered to text, escaped HTML or JSON, stored
  with a SHA-256 content hash and verified on read.
- OTIF service levels measured per delivery with counts and fill
  rate; service credits priced from the shortfall against invoiced
  base, capped, second-person approved and applied as credit notes.
- Complaint case management with severity SLA timers, assignment,
  first-response clock, root-cause requirement for major/critical,
  reopening, breach and ageing reports; export format v17 and
  matching doctor checks.

## [0.12.0] - 2023-12-24

### Added

- Piece-level traceability: individually tagged pieces (barcode with
  Luhn check digit for numeric tags, RFID EPCs normalised) with
  lifecycle states, wash counting, commissioning ranges that refuse
  partial overlap, and tagged-coverage reporting against pooled stock.
- Scan events with one shared classifier for single moves and bulk
  scanner imports; unknown, duplicate, wrong-site, wrong-plant,
  wrong-programme, illegal-transition and stale-clock lines are stored
  as anomalies and move nothing. Manifest reconciliation names
  missing, extra, unknown and duplicated tags.
- Infection-control traceability: batch pieces and forward trace to
  next delivery, co-washed pieces, site presence reconstructed for a
  date, customer exposure with last wash batch, dwell and turnaround.
- Piece loss attribution: stale at-customer candidates, declaration,
  write-off, recovery rate and value at risk by customer/site/item.
- Life rules per item (wash and age limits with warnings), retirement
  sweep that flags pieces still at customers, age profile, wash
  distribution and replacement forecast; export format v16 and
  matching doctor checks.

## [0.11.0] - 2023-12-24

### Added

- Utility meters per plant/machine with cumulative readings that must
  not go backwards, effective-dated utility rates, measured batch
  consumption, and allocation of a plant meter's window delta across
  finished batches by load weight reconciling exactly to the meter.
  Batch utility cost and cost per kilogram; intensity by plant/kind.
- Wash-load optimisation: bin packing queued lots by programme, weight
  and due time into machine loads, never mixing programmes or
  exceeding capacity, with unplaced lots named and plans persisted.
- Route optimisation with site time windows, waiting and lateness,
  vehicle load tracking through the round, driver-duration limits,
  window-aware nearest neighbour and 2-opt improvement; never worse
  than the order given.
- Plant load balancing across sites by capability, capacity,
  utilisation and distance; roster assignment optimisation filling
  scarcest shifts first and buying overtime last.
- KPI dashboard suite (operational, financial, quality, people,
  utility intensity) with period comparison and frozen snapshots;
  export format v15 and matching doctor checks.

### Changed

- Largest modules split at real seams: export spec by domain,
  contract renewals from escalation, invoice lifecycle from billing,
  machine calendar from wash planning, repair reports from repairs.

## [0.10.0] - 2023-12-24

### Added

- Tax jurisdictions with effective-dated rates assigned per site;
  invoices resolve their rate from the site jurisdiction in force at
  period end unless an explicit rate is given. Tax liability reporting
  attributes invoiced tax per jurisdiction, with an unassigned bucket.
- Price indices and contract escalation clauses with cap and floor,
  applied once per period with an audited event; contract renewals
  proposed, priced and approved into successor contracts.
- Deposits and bonds held as a liability, applied to invoices as a
  payment method, refunded, or forfeited with second-person approval;
  held position and ageing reports.
- Customer statement runs freezing opening, invoiced, paid, credited
  and closing per customer, with deposit applications shown separately.
- Insurance and loss claims linked to incidents and deliveries, with
  excess, insurer submission, settlement guard, ageing and recovery.
- Customer credit scoring from payment behaviour (punctuality,
  reliability, headroom, history) with named components, a recommended
  limit applied by a second person, a watchlist, net exposure after
  deposits, and customer profitability contribution; export format v14
  and matching doctor checks.

### Changed

- Commercial CLI registrations are tables; shared aggregate-query and
  leaf-table helpers replace repeated shapes.

## [0.9.0] - 2023-12-24

### Added

- Suppliers with catalogue products mapped to consumables or linen
  items, pack pricing and cheapest-source comparison.
- Consumables inventory in integer base units with per-plant balances,
  a movement ledger and FIFO stock layers; dosing rules per wash
  programme with all-or-nothing batch dosing at FIFO cost and a
  shortfall forecast from queued batches.
- Purchase orders with catalogue price snapshots and second-person
  approval, goods receipts with rejected quantities, and supplier
  invoices with three-way match (price tolerance, received quantity),
  dispute, approval, payment and payables ageing.
- Cycle counting by ABC class with count tasks, second-person variance
  approval applying stock adjustments, and an accuracy report; stock
  valuation by FIFO and weighted average with the difference named.
- Purchasing reports (spend, price drift, lead-time performance, open
  commitments, receipt accuracy), supplier scorecards, inventory
  planning (reorder points, EOQ, purchase suggestions, drafted orders)
  and chemical storage safety (segregation matrix, storage audit,
  bund sizing); export format v13 and matching doctor checks.

### Changed

- Shared listing validation, optional-filter query builder and CLI
  show/list/code leaf helpers replace repeated shapes across modules.

## [0.8.0] - 2023-12-24

### Added

- Staff registry with roles, home plant, contracted minutes, hourly
  rates and driver licence/medical expiry; leave requests decided
  against the annual allowance with an absence calendar.
- Training courses with required roles and validity periods, completion
  records that compute their own expiry, and a compliance matrix naming
  who is current, expired or missing per plant.
- Roster shifts gated by training, licence, approved leave and pure
  working-time rules (overlap, rest, daily and rolling-weekly caps,
  breaks, consecutive days), with hours/overtime costing and coverage.
- Quality inspections: AQL sampling plans derived from lot size,
  defect-code vocabulary with severities, critical-defect rejection,
  lot disposition moving stock, and Pareto / first-pass-yield reports.
- Incident and near-miss log with investigation and root-cause gates,
  corrective actions verified by a second person, overdue escalation
  and a days-since board; export format v12 and matching doctor checks.

### Changed

- Shared period/expiry validation helpers and CLI test factories cut
  measured duplication to 32.06% filtered / 23 repeated blocks;
  CI ceilings ratcheted to 32.25% / 24.

## [0.7.0] - 2023-12-24

### Added

- CSV interchange per entity (customers, items, plants, machines,
  contracts and lines, sites, contacts, vehicles; stock, deliveries
  and invoices export-only) with declared columns, dry-run validation
  and row-numbered error reporting.
- LLX1 fixed-format EDI files for deliveries and invoices, documented
  in docs/edi.md, with control totals and CRC-32 checksums verified on
  parse; field overflow is refused, never truncated.
- Invoicing runs: batch generation per period, approval by a second
  person, batch issue with per-invoice failures named.
- Credit notes against issued invoices, dunning escalation levels with
  recorded history and aged receivables, and customer payment
  allocation across open invoices with unallocated credit held visibly.
- Prometheus-format operational metrics and internal error tracking
  (grouped, resolvable, optional webhook); export format v11.

### Changed

- Invoice balance now nets payments and issued credit notes everywhere
  it is reported, including outstanding and doctor reconciliation.

## [0.6.0] - 2023-12-24

### Added

- Wash scheduling: queued batches sequenced onto registered machines
  inside shifts and blackouts, with program changeover rules and due
  times from delivery commitments; schedules preview, persist as
  drafts with lateness named, and apply to pin batches to machines.
- Demand forecasting from delivered history: weekday seasonality over
  an exponentially-weighted level with trend, forecast intervals,
  persisted forecast runs, par recommendations at a service level,
  and backtesting on held-out history.
- Recurring delivery generation from contract weekdays with top-up to
  par quantities and named conflicts for existing deliveries.
- Machine calendars (shifts and blackouts); export format v10.

### Changed

- Oversized modules split at real seams (maintenance from machines,
  later migrations, export table specifications); duplication ceilings
  ratcheted to 33% / 42 blocks after measured reductions.

## [0.5.0] - 2023-12-24

### Added

- Multi-plant operation: a plant registry with a default plant, per-plant
  stock pools, contracts and deliveries served by a named plant, and
  inter-plant transfers with dispatch, partial receipt, damaged-on-arrival
  splitting, loss write-off and return.
- Repair orders: reservation from a plant's repair pool, inspection into
  repairable / condemned / return-as-is, bench labour and parts costing
  with an uneconomic-repair flag against replacement value.
- Machine registry per plant with programs and capacity that wash batches
  must respect, maintenance schedules due by days or wash cycles, downtime
  events and availability reporting.
- Plant capacity, transfer performance, repair yield, machine cycle and
  stock ageing reports; export format v9 covering the new tables; doctor
  checks for transfer and repair accounting.

### Changed

- Domain mutations go through one `mutation` decorator (actor required,
  one transaction boundary) and coded-record plumbing (duplicate-code,
  fetch-by-code, status transitions) is shared in `records`.

## [0.4.0] - 2023-12-24

### Added

- Statement, loss-rate, wash-backlog, contracts-expiring and
  vehicle-utilisation reports.
- Property/fuzz tests for money, parsers and CLI input; a
  documentation test that executes every documented command and checks
  the command reference against the real parser; listing-completeness,
  crash-rollback and layering guards.

### Fixed

- JSON export now includes every operational table (deliveries, wash
  batches, stock movements, audit log and the rest); previously several
  tables were silently omitted from the "complete snapshot".
- A corrupt database file now produces a typed environment error
  instead of a raw sqlite traceback.

### Changed

- Coverage raised to 96% with the CI floor at 95; duplication is
  measured raw, filtered, by repeated blocks and by near-duplicate
  function pairs, with CI ceilings re-baselined under the fuller
  measure.

## [0.3.0] - 2023-12-24

### Added

- Customer sites with delivery windows and coordinates; contracts can
  serve a named site. Contacts by role with one primary per role.
- Rate cards with volume tiers, assigned to contracts from an effective
  date; invoice pricing resolves contract override, then rate-card tier,
  then catalogue, per delivery date and quantity.
- Loss and damage charges generated from delivery variance (with a
  tolerance), damaged pieces recorded at collection into the repair pool,
  and pending charges collected by the next invoice.
- Vehicles with gram and piece capacities, routes with ordered stops,
  load simulation against capacity, capacity-checked dispatch, and
  nearest-neighbour stop optimisation from site coordinates.
- Open-charges and route-day reports; par shortages name the site.

## [0.2.0] - 2023-12-24

### Added

- Structured logging (`--log-level`, `--log-format text|json`) on stderr,
  with command, actor, exit status and duration fields.
- `health` liveness probe and a deeper `doctor` report with named checks
  (integrity, schema, foreign keys, negative stock, invoice totals,
  overpayments) and per-table counts.
- Container image built from the locked dependency set, running as a
  non-root user with a healthcheck, plus a compose file with a persistent
  data volume.
- Release workflow: tag/version verification, tests, sdist/wheel build,
  container smoke test, and PyPI publishing via OIDC trusted publishing.

### Changed

- The CLI is now a package with one module per command group
  (`catalogue`, `operations`, `accounts`, `system`) over shared rendering
  and registration helpers. Duplicate item quantities in delivery actuals
  are refused instead of silently keeping the last value.

## [0.1.0] - 2023-12-24

### Added

- Initial operations core: customers, items, contracts with par levels,
  stock pools and movements, deliveries and collections, wash batches,
  invoicing and payments, reporting, import/export, backup/restore, and an
  audit trail, behind a single CLI with text and JSON output.

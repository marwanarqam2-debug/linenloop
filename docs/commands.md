# Command reference

Global options come before the command group:

```bash
linenloop --db plant.db --actor sam --json customer list
```

- `--db PATH` — SQLite database (default `linenloop.db`, or `LINENLOOP_DB`).
- `--actor NAME` — who is making a change; required for mutations, recorded
  in the audit trail (or set `LINENLOOP_ACTOR`).
- `--json` — machine-readable output on stdout; errors are JSON on
  stderr, after any log lines at the configured level.
- `--log-level LEVEL` — diagnostic log level on stderr (`DEBUG`, `INFO`,
  `WARNING`, `ERROR`, `CRITICAL`; default `WARNING`, or
  `LINENLOOP_LOG_LEVEL`).
- `--log-format text|json` — diagnostic log format (default `text`, or
  `LINENLOOP_LOG_FORMAT`). Logs never go to stdout, so `--json` output
  stays parseable while logging is on.

Exit codes: `0` answered, `1` negative or partial answer (for example
`report par-shortages` finding shortages), `2` unusable input or
environment. Money is entered as decimal amounts (`1.85`) and stored as USD
cents; fractional cents are refused.

## Groups

| Group | Commands |
|---|---|
| (top level) | `init`, `doctor`, `health`, `metrics` |
| `errors` | `list`, `resolve` |
| `customer` | `add`, `list`, `show`, `suspend`, `activate`, `close`, `position`, `stock` |
| `item` | `add`, `list`, `show`, `price`, `retire` |
| `contract` | `add`, `list`, `show`, `activate`, `pause`, `end`, `line`, `lines` |
| `site` | `add`, `list`, `show`, `close`, `activate` |
| `contact` | `add`, `list`, `primary`, `set-primary`, `deactivate` |
| `plant` | `add`, `list`, `show`, `activate`, `pause`, `close`, `set-default`, `stock`, `items` |
| `transfer` | `create`, `line`, `list`, `show`, `lines`, `dispatch`, `return`, `cancel`, `receive`, `loss`, `open` |
| `repair` | `create`, `line`, `list`, `show`, `lines`, `inspect`, `start`, `complete`, `cancel`, `work`, `backlog`, `costs` |
| `machine` | `add`, `list`, `show`, `activate`, `maintenance`, `retire`, `schedule`, `schedules`, `due`, `downtime`, `close-downtime`, `events`, `availability` |
| `schedule` | `create`, `preview`, `list`, `show`, `assignments`, `apply` |
| `forecast` | `create`, `list`, `show`, `lines`, `par-advice`, `backtest` |
| `planning` | `generate-deliveries` |
| `calendar` | `shift`, `shifts`, `blackout`, `blackouts` |
| `stock` | `receive`, `move`, `adjust`, `summary`, `movements` |
| `delivery` | `plan`, `line`, `list`, `show`, `lines`, `pick`, `dispatch`, `cancel`, `complete` |
| `wash` | `create`, `line`, `list`, `show`, `lines`, `advance`, `fail` |
| `vehicle` | `add`, `list`, `show`, `activate`, `maintenance`, `retire` |
| `route` | `create`, `list`, `show`, `stops`, `add-stop`, `remove-stop`, `reorder`, `optimise`, `optimise-windows`, `load`, `dispatch`, `complete`, `cancel`, `complete-stop` |
| `invoice` | `generate`, `line`, `list`, `show`, `lines`, `issue`, `pay`, `void`, `mark-overdue` |
| `rate-card` | `create`, `line`, `remove-line`, `list`, `show`, `lines`, `activate`, `retire`, `assign`, `assignments` |
| `charge` | `generate`, `add`, `list`, `show`, `waive`, `dispute`, `reinstate` |
| `staff` | `add`, `list`, `show`, `activate`, `suspend`, `leave-employment`, `renew-licence`, `expiring`, `headcount` |
| `leave` | `request`, `list`, `approve`, `reject`, `cancel`, `balance`, `calendar` |
| `training` | `course-add`, `courses`, `course-retire`, `record`, `records`, `compliance`, `summary`, `expiring`, `completion` |
| `roster` | `assign`, `list`, `show`, `confirm`, `complete`, `cancel`, `no-show`, `hours`, `coverage` |
| `defect` | `add`, `list`, `retire` |
| `inspection` | `plan`, `open`, `record`, `list`, `show`, `defects`, `close`, `cancel`, `pareto`, `yield`, `defect-rate`, `inspectors` |
| `incident` | `report`, `list`, `show`, `investigate`, `close`, `rates`, `days-since` |
| `action` | `add`, `list`, `show`, `start`, `complete`, `verify`, `cancel`, `overdue`, `ageing` |
| `supplier-invoice` | `record`, `match`, `pay`, `ageing`, `list`, `show`, `approve` |
| `purchasing-report` | `price-variance`, `lead-time`, `commitments`, `storage-audit`, `hazard-summary`, `spend`, `receipt-accuracy`, `scorecard` |
| `supplier` | `add`, `product-add`, `products`, `cheapest`, `list`, `show`, `activate`, `suspend`, `close` |
| `purchase-order` | `create`, `line`, `lines`, `send`, `cancel`, `overdue`, `list`, `show`, `approve` |
| `receipt` | `record`, `lines`, `list`, `show` |
| `tax` | `add-jurisdiction`, `set-rate`, `rates`, `assign-site`, `site-rate`, `list`, `liability` |
| `escalation` | `add-index`, `record-value`, `set-clause`, `apply`, `history`, `propose-renewal`, `decide-renewal`, `pipeline`, `expiring`, `list` |
| `deposit` | `receive`, `apply`, `refund`, `forfeit`, `ageing`, `position`, `list`, `show` |
| `statement` | `generate`, `list-for-run`, `customer`, `list`, `show`, `send` |
| `claim` | `open`, `submit`, `settle`, `ageing`, `list`, `show`, `assess`, `reject`, `withdraw`, `recovery` |
| `credit` | `behaviour`, `assess`, `latest`, `exposure`, `watchlist`, `show`, `apply-limit`, `profitability`, `unit-costs` |
| `meter` | `add`, `reading`, `consumption`, `set-rate`, `batch`, `allocate`, `batch-cost`, `list`, `show`, `intensity` |
| `load-plan` | `create`, `queued`, `show`, `balance` |
| `kpi` | `dashboard`, `compare`, `snapshot`, `list`, `show` |
| `piece` | `register`, `register-range`, `move`, `history`, `counts`, `coverage`, `life-rule`, `life-rules`, `due`, `approaching`, `sweep`, `age-profile`, `wash-distribution`, `forecast`, `loss-candidates`, `declare-losses`, `losses`, `write-off`, `recovery`, `position`, `attribution`, `show`, `list` |
| `scan` | `import`, `lines`, `anomalies`, `reconcile`, `list`, `show` |
| `trace` | `batch`, `forward`, `co-washed`, `site`, `exposure`, `dwell`, `turnaround`, `stale` |
| `notify` | `template-add`, `templates`, `rule-add`, `rules`, `overdue`, `outbox`, `show`, `sent`, `failed`, `summary`, `delivery`, `invoice`, `template-retire`, `rule-retire`, `requeue` |
| `document` | `generate`, `show`, `preview`, `list` |
| `service` | `add`, `otif`, `otif-by-customer`, `assess`, `credits`, `apply`, `list`, `approve` |
| `case` | `open`, `assign`, `respond`, `status`, `resolve`, `reopen`, `events`, `breaches`, `ageing`, `summary`, `show`, `list` |
| `asset` | `add`, `show`, `schedule`, `depreciate`, `dispose`, `summary`, `list` |
| `cashflow` | `run`, `show`, `compare`, `list` |
| `period` | `add`, `checklist`, `item-add`, `item-done`, `reopen`, `list`, `close`, `lock` |
| `gl` | `account-add`, `accounts`, `mapping-set`, `mappings`, `centre-add`, `centres`, `entry-add`, `entry-show`, `entries`, `entry-reverse`, `generate`, `post-drafts`, `trial-balance`, `ledger`, `export`, `account-retire`, `entry-post`, `entry-delete` |
| `budget` | `add`, `line`, `show`, `vs-actual`, `by-plant`, `copy`, `list`, `approve`, `archive` |
| `sustain` | `factor-set`, `factors`, `intensity`, `target-set`, `targets`, `target-progress` |
| `textile` | `dispose`, `summary`, `mass-balance`, `list`, `spec-add`, `spec-show`, `spec-list`, `spec-approve`, `spec-withdraw`, `spec-current`, `spec-history`, `spec-compare`, `spec-coverage`, `coverage-gaps`, `programme-add`, `programme-show`, `programme-list`, `programme-retire`, `check`, `check-preview`, `check-show`, `check-list`, `matrix`, `batch-check`, `programme-risks`, `spec-clone`, `spec-timeline`, `programme-rank`, `items-by-fibre`, `blend-exposure`, `chemical-summary`, `programme-usage`, `dosing-comparison`, `lab-add`, `lab-show`, `lab-list`, `lab-trend`, `lab-summary`, `batch-gate`, `assess`, `assessment-show`, `assessment-list`, `break-even`, `fleet-economics`, `failures`, `field-signals`, `proposal-add`, `proposal-show`, `proposal-list`, `proposal-evidence`, `digest`, `item-card`, `stale-specs`, `design-outcomes`, `lab-alerts`, `retest-due`, `sensitivity`, `assessment-summary`, `pipeline`, `top-failures`, `review`, `risk-register`, `wear`, `compare-programmes`, `care-label`, `headroom`, `lab-failures`, `replacement-wave`, `repair-history`, `proposal-impact`, `evidence-summary`, `temperature-sweep`, `contract-exposure`, `proposal-review`, `proposal-approve`, `proposal-reject`, `proposal-implement`, `proposal-withdraw`, `proposal-measure` |
| `wearer` | `add`, `show`, `left`, `fitting`, `exchange`, `exchanges`, `size-demand`, `list` |
| `room` | `add`, `show`, `line`, `par-model`, `scenario`, `list`, `retire` |
| `user` | `add`, `show`, `passwd`, `authenticate`, `update`, `list`, `disable`, `enable`, `unlock` |
| `role` | `add`, `show`, `grant`, `revoke`, `assign`, `unassign`, `permissions`, `effective`, `seed-defaults`, `matrix`, `list`, `delete` |
| `apikey` | `issue`, `show`, `rotate`, `expiring`, `authenticate`, `list`, `revoke` |
| `webhook` | `add`, `show`, `enqueue`, `deliveries`, `due`, `attempt`, `report`, `list`, `disable`, `enable` |
| `api` | `routes`, `openapi`, `drift`, `usage`, `prune-usage`, `summary`, `dormant`, `failed-logins`, `serve` |
| `consumable` | `add`, `list`, `show`, `receive`, `issue`, `adjust`, `movements`, `reorder`, `suggest`, `draft-orders`, `usage` |
| `dosing` | `rule`, `rules`, `plan`, `dose`, `forecast` |
| `count` | `abc`, `plan`, `list`, `show`, `lines`, `record`, `submit`, `approve`, `cancel`, `variance` |
| `valuation` | `consumables`, `totals`, `linen`, `layers` |
| `csv` | `export`, `import`, `entities` |
| `edi` | `export`, `parse` |
| `invoice-run` | `create`, `list`, `show`, `candidates`, `generate`, `approve`, `issue`, `cancel`, `invoices` |
| `credit-note` | `issue`, `list`, `void` |
| `dunning` | `run`, `history`, `ageing` |
| `payment` | `record`, `show`, `credit` |
| `workflow` | `seed`, `define`, `show`, `validate`, `activate`, `retire`, `start`, `transition`, `cancel`, `history`, `actions`, `instances`, `list` |
| `delegation` | `create`, `revoke`, `active`, `held`, `can-act`, `expiring`, `list` |
| `policy` | `create`, `retire`, `explain`, `seed`, `list` |
| `approval` | `request`, `decide`, `withdraw`, `show`, `inbox`, `expire`, `ageing`, `workload`, `latency`, `rates`, `bottlenecks`, `list` |
| `sod` | `add`, `retire`, `check`, `violations`, `strict-mode`, `rules` |
| `sla` | `breaches`, `clocks`, `escalate`, `events`, `ack` |
| `sim` | `scenario-add`, `scenario-list`, `scenario-show`, `scenario-clone`, `scenario-archive`, `scenario-run`, `run-list`, `compare`, `plant-run`, `capacity`, `contract`, `montecarlo-loss`, `montecarlo-demand`, `backtest`, `demand-paths`, `headroom`, `bottlenecks`, `overview` |
| `reportdef` | `catalogue`, `add`, `show`, `update`, `run`, `adhoc`, `clone`, `list`, `retire`, `delete` |
| `reportsched` | `add`, `due`, `run-due`, `pause`, `resume`, `list`, `history` |
| `dq` | `rule-add`, `run`, `run-all`, `quarantine`, `decide`, `score`, `seed`, `list`, `rule-retire` |
| `scd` | `capture`, `as-of`, `history`, `changes`, `reconstruct` |
| `auditx` | `activity`, `volume`, `actors`, `unusual`, `timeline` |
| `territory` | `add`, `assign`, `unassign`, `sites`, `unassigned`, `coverage`, `balance`, `rebalance`, `rebalance-apply`, `list`, `show`, `pause`, `activate`, `retire` |
| `zone` | `add`, `classify`, `classify-all`, `quote`, `no-coordinates`, `revenue`, `list`, `show`, `pause`, `activate`, `retire` |
| `vehicle-service` | `schedule`, `schedules`, `record`, `due`, `list`, `show`, `downtime`, `cost-per-km` |
| `fuel` | `record`, `segments`, `summary`, `anomalies`, `monthly`, `list`, `show` |
| `driver-hours` | `record`, `route-shift`, `void`, `violations`, `summary`, `rest`, `list`, `show` |
| `pod` | `record`, `verify`, `coverage`, `exceptions`, `list`, `show` |
| `reroute` | `report`, `exceptions`, `resolve`, `plan`, `apply`, `move-stop`, `show` |
| `logistics` | `digest`, `costs` |
| `bench` | `list`, `run`, `run-all`, `compare`, `history`, `budget` |
| `loadfix` | `generate`, `presets`, `runs`, `verify` |
| `scale` | `snapshot`, `growth`, `explain`, `checks`, `summary`, `largest`, `coverage` |
| `backup` | `register`, `verify`, `verify-all`, `drill`, `drills`, `retention`, `list` |
| `pitr` | `manifest`, `plan`, `restore` |
| `dbmaint` | `analyse`, `vacuum`, `integrity`, `sizes`, `indexes`, `history`, `recommend` |
| `carrier` | `add`, `rate`, `rates`, `quote`, `assign`, `assignment`, `assignments`, `complete`, `invoice`, `pay`, `cancel`, `settlement`, `list`, `show`, `pause`, `activate`, `retire` |
| `tenant` | `add`, `list`, `show`, `update`, `activate`, `suspend`, `close`, `assign`, `reassign`, `unassign`, `members`, `owner`, `check-pair`, `isolation`, `unassigned`, `summary`, `overview` |
| `tenant-config` | `keys`, `list`, `show`, `effective`, `set`, `unset`, `diff`, `history`, `snapshot`, `flag-add`, `flags`, `flag-show`, `flag-update`, `flag-retire`, `flag-override`, `flag-clear`, `flag-eval`, `flag-matrix`, `flag-overrides`, `flag-history` |
| `theme` | `add`, `list`, `show`, `update`, `activate`, `retire`, `assign`, `unassign`, `usage`, `preview` |
| `locale` | `add`, `list`, `show`, `update`, `activate`, `retire`, `assign`, `unassign`, `usage`, `preview` |
| `purchplan` | `generate`, `lines`, `adjust`, `add-line`, `convert`, `cancel`, `overdue`, `show`, `approve`, `list` |
| `rebate` | `add-contract`, `contracts`, `add-tier`, `tiers`, `activate`, `terminate`, `spend`, `accrue`, `accruals`, `add-claim`, `claims`, `submit-claim`, `settle-claim`, `reject-claim`, `summary`, `expiring`, `show` |
| `sourcing` | `digest`, `concentration`, `conversion`, `yield`, `exposure`, `bands`, `coverage` |
| `spares` | `profile`, `show`, `matrix`, `recommend`, `apply`, `optimise`, `unprofiled`, `suggest-cost`, `list` |
| `consignment` | `add`, `activate`, `suspend`, `close`, `receive`, `consume`, `return`, `reconcile`, `movements`, `payables`, `settle`, `overdue`, `position`, `show`, `list` |
| `vmi` | `add`, `activate`, `suspend`, `close`, `record-proposal`, `generate`, `proposals`, `accept`, `reject`, `convert`, `compliance`, `show`, `list` |
| `tunnel` | `add`, `compartment-add`, `compartments`, `compartment-status`, `capacity`, `progression`, `occupancy`, `what-if`, `required-transfer`, `run-create`, `run-advance`, `runs`, `show`, `list`, `activate`, `pause`, `retire`, `run-show`, `run-cancel` |
| `sequence` | `rule-set`, `rules`, `matrix`, `plan`, `plan-queue`, `compare`, `lines`, `show`, `list`, `apply`, `cancel` |
| `timestudy` | `operation-add`, `operations`, `operation-show`, `operation-retire`, `study-create`, `observe`, `observe-many`, `exclude`, `analyse`, `finalise`, `history`, `efficiency`, `show`, `list`, `cancel` |
| `linebalance` | `study-create`, `task-add`, `tasks`, `balance`, `assignments`, `what-if`, `show`, `list`, `finalise`, `cancel` |
| `oee` | `category-add`, `seed-categories`, `categories`, `tree`, `event-record`, `event-close`, `events`, `run-create`, `compute`, `finalise`, `report`, `pareto`, `loss-tree`, `show`, `list`, `cancel` |
| `health-score` | `config-add`, `config-show`, `config-list`, `config-retire`, `explain`, `snapshot`, `show`, `list`, `trend`, `fleet` |
| `churn` | `rules`, `assess`, `show`, `list`, `watchlist`, `assess-all`, `movement` |
| `onboard` | `template-add`, `template-show`, `template-list`, `template-retire`, `template-activate`, `task-add`, `task-remove`, `plan-start`, `plan-show`, `plan-list`, `task-done`, `task-skip`, `task-block`, `task-reopen`, `task-assign`, `readiness`, `overdue`, `plan-hold`, `plan-resume`, `plan-complete`, `summary`, `plan-cancel` |
| `whitespace` | `gaps`, `matrix`, `adoption`, `opportunities` |
| `qbr` | `preview`, `generate`, `generate-all`, `show`, `list` |
| `reference` | `add`, `show`, `list`, `consent`, `pause`, `resume`, `eligibility`, `fatigue`, `visit-request`, `visit-schedule`, `visit-complete`, `visit-cancel`, `visit-decline`, `visit-show`, `visit-list`, `feedback` |
| `risk` | `add`, `rescore`, `status`, `appetite`, `control-add`, `controls`, `control-test`, `control-retire`, `review`, `reviews`, `heatmap`, `breaches`, `currency`, `summary`, `control-health`, `show`, `list` |
| `bcp` | `add`, `status`, `review`, `dependency-add`, `dependencies`, `dependency-risks`, `exercise-schedule`, `exercise-conduct`, `exercise-cancel`, `exercises`, `finding-add`, `findings`, `finding-status`, `currency`, `show`, `list` |
| `insurance` | `policy-add`, `policy-show`, `policies`, `policy-status`, `policy-renew`, `renewal-pipeline`, `cover-summary`, `claim-open`, `claim-show`, `claims`, `claim-notify`, `claim-reserve`, `claim-payment`, `claim-settle`, `claim-close`, `loss-ratio`, `frequency-severity`, `claim-ageing`, `exposure` |
| `audit-mgmt` | `plan`, `show`, `list`, `start`, `status`, `complete`, `programme`, `finding-add`, `finding-show`, `findings`, `finding-respond`, `finding-status`, `finding-verify`, `findings-overdue`, `findings-ageing`, `findings-summary` |
| `compliance-cal` | `obligation-add`, `obligation-show`, `obligations`, `obligation-status`, `generate`, `occurrences`, `occurrence-show`, `upcoming`, `evidence-add`, `evidence`, `complete`, `waive`, `overdue`, `summary` |
| `cohort` | `run`, `show`, `matrix`, `curve`, `retention`, `list` |
| `anomaly` | `scan`, `show`, `flags`, `list` |
| `elasticity` | `estimate`, `show`, `scenarios`, `list` |
| `predict` | `dataset`, `train`, `show`, `score`, `scores`, `explain`, `list` |
| `experiment` | `create`, `show`, `start`, `stop`, `assign`, `assignments`, `observe`, `summary`, `analyse`, `plan`, `decide`, `list` |
| `energy` | `tariff-add`, `tariff-band`, `tariff-bands`, `tariff-coverage`, `tariff-compare`, `compare-show`, `shift-plan`, `shift-show`, `heat-add`, `heat-assess`, `heat-show`, `tariff-bill`, `tariff-clone`, `cheapest-window`, `heat-run-show`, `tariff-activate`, `tariff-retire`, `heat-approve`, `heat-install`, `heat-retire`, `tariff-list`, `tariff-show`, `compare-list`, `shift-list`, `heat-list`, `heat-runs`, `tank-add`, `tank-show`, `tank-list`, `water-simulate`, `water-show`, `water-list`, `dr-create`, `dr-show`, `dr-list`, `dr-settle`, `dr-report`, `dr-capacity`, `measure-add`, `measure-show`, `measure-list`, `measure-categories`, `curve`, `curve-show`, `curve-list`, `plant-report`, `profile`, `forecast`, `audit`, `batch-costs`, `scenario`, `summary`, `savings`, `tank-approve`, `tank-install`, `tank-retire`, `dr-notify`, `dr-activate`, `dr-cancel`, `measure-approve`, `measure-implement`, `measure-reject` |
| `workforce` | `skill-add`, `skills`, `skill-show`, `skill-retire`, `assess`, `assessments`, `requirement-add`, `requirements`, `requirement-show`, `requirement-retire`, `gaps`, `person-gaps`, `matrix`, `expiring-skills`, `matrix-summary`, `shift-post`, `shifts`, `shift-show`, `shift-cancel`, `bid`, `bids`, `bid-withdraw`, `award-preview`, `award`, `awards`, `bidding-summary`, `plan-create`, `plans`, `plan-show`, `plan-gap`, `plan-optimise`, `plan-allocations`, `plan-summary`, `plan-approve`, `plan-cancel`, `plan-reopen`, `plan-scenarios`, `overtime-overview`, `payroll-preview`, `payroll-prepare`, `payroll-runs`, `payroll-show`, `payroll-lines`, `payroll-finalise`, `payroll-cancel`, `payroll-export`, `payroll-verify`, `payroll-compare`, `payroll-summary`, `absence-report`, `absences`, `absence-show`, `absence-cover`, `absence-uncovered`, `absence-close`, `absence-cancel`, `bradford`, `patterns`, `absence-costs`, `cover-success`, `absence-rate`, `triggers`, `absence-overview`, `fairness`, `fairness-summary`, `readiness`, `dashboard`, `succession`, `coverage`, `bid-demand`, `demand-by-role`, `gap-plan`, `risks` |
| `tender` | `add`, `show`, `list`, `status`, `score`, `assessment`, `decide`, `pipeline`, `doc-add`, `doc-status`, `docs`, `doc-standard`, `checklist`, `competitor-add`, `competitors`, `competitor-status`, `competitor-record`, `intel`, `intel-list`, `position`, `outcome`, `outcome-show`, `intel-summary`, `win-loss`, `buildup-add`, `buildup-show`, `buildups`, `buildup-line`, `buildup-line-remove`, `buildup-lines`, `buildup-terms`, `buildup-finalise`, `buildup-summary`, `buildup-compare`, `expiring`, `buildup-sensitivity` |
| `price-experiment` | `add`, `show`, `list`, `guardrails`, `start`, `stop`, `assign`, `observe`, `results`, `observations`, `decide` |
| `margin` | `band-add`, `bands`, `band-retire`, `authority-set`, `authorities`, `evaluate`, `quote-request`, `quote-show`, `quotes`, `quote-approve`, `quote-reject`, `queue`, `stale`, `band-gaps`, `summary` |
| `variation` | `add`, `show`, `list`, `line`, `line-remove`, `lines`, `preview`, `submit`, `approve`, `reject`, `cancel`, `apply`, `due`, `summary`, `history` |
| `abc` | `pool-add`, `pool-show`, `pools`, `driver-set`, `drivers`, `drivers-copy`, `derive`, `allocate`, `allocations`, `pool-close`, `reconcile`, `profitability`, `reconciliation`, `summary`, `contracts` |
| `platform` | `plugin-register`, `plugin-update`, `plugin-list`, `plugin-show`, `plugin-events`, `plugin-hook`, `plugin-hook-runs`, `plugin-catalogue`, `plugin-enable`, `plugin-disable`, `plugin-retire`, `connector-create`, `connector-list`, `connector-show`, `connector-remap`, `connector-run`, `connector-runs`, `connector-errors`, `connector-enable`, `connector-disable`, `connector-retire`, `job-create`, `job-list`, `job-show`, `job-handlers`, `job-preview`, `job-due`, `job-enqueue`, `job-enqueue-due`, `job-run-due`, `job-execute`, `job-runs`, `job-dead`, `job-requeue`, `job-pause`, `job-resume`, `job-retire`, `config-export`, `config-plan`, `config-apply`, `config-plans`, `config-show`, `diagnostics-bundle`, `diagnostics-list`, `diagnostics-show` |
| `healthcare` | `protocol-create`, `protocol-line`, `protocol-list`, `protocol-show`, `protocol-status`, `protocol-due`, `compliance-run`, `compliance-list`, `compliance-show`, `finding-resolve`, `pack-type-create`, `pack-type-line`, `pack-type-list`, `pack-type-status`, `pack-assemble`, `pack-list`, `pack-issue`, `pack-return`, `pack-reprocess`, `pack-quarantine`, `pack-release`, `pack-expire`, `cycle-create`, `cycle-complete`, `cycle-list`, `cycle-show`, `recall-create`, `recall-show`, `recall-disposition`, `recall-close`, `procedure-create`, `procedure-line`, `procedure-list`, `procedure-status`, `case-schedule`, `case-list`, `case-show`, `case-allocate`, `case-start`, `case-open-pack`, `case-complete`, `case-cancel`, `outbreak-declare`, `outbreak-list`, `outbreak-show`, `outbreak-action`, `outbreak-advance`, `quarantine-create`, `quarantine-list`, `quarantine-decide` |
| `hospitality` | `forecast-create`, `forecast-line`, `forecast-list`, `forecast-show`, `forecast-publish`, `forecast-revise`, `actual-record`, `actual-correct`, `forecast-variance`, `forecast-accuracy`, `demand-derive`, `demand-shortages`, `package-create`, `package-line`, `package-show`, `event-create`, `event-line`, `event-list`, `event-show`, `event-confirm`, `event-cancel`, `event-advance`, `event-tasks`, `task-done`, `task-reschedule`, `event-deliver`, `event-return`, `event-outstanding`, `event-bill`, `bill-show`, `bill-pay`, `bill-void`, `towel-programme-create`, `towel-pool-item`, `towel-programme-status`, `towel-point-create`, `towel-exchange`, `towel-replenish`, `towel-balances`, `towel-loss`, `towel-count`, `towel-count-decide`, `season-create`, `season-role`, `season-status`, `staffing-plan-create`, `staffing-plan-derive`, `staffing-plan-advance`, `staffing-gaps`, `digest` |
| `workwear` | `ppe-category-add`, `ppe-category-list`, `ppe-category-retire`, `ppe-requirement-add`, `ppe-requirement-list`, `ppe-requirement-retire`, `ppe-asset-add`, `ppe-asset-list`, `ppe-asset-retire`, `ppe-issue`, `ppe-return`, `ppe-inspect`, `ppe-inspection-due`, `ppe-fit-test`, `ppe-compliance`, `ppe-site-compliance`, `ppe-escalate`, `ppe-escalations`, `ppe-escalation-decide`, `spec-add`, `spec-list`, `spec-approve`, `order-create`, `order-line`, `order-submit`, `order-approve`, `order-reject`, `order-produce`, `order-complete`, `order-cancel`, `order-list`, `order-show`, `bank-add`, `locker-generate`, `locker-list`, `locker-assign`, `locker-release`, `round-create`, `round-line`, `round-line-complete`, `round-complete`, `locker-occupancy`, `model-create`, `model-activate`, `evaluate`, `break-even`, `sensitivity`, `scenario-create` |
| `supply-chain` | `door-add`, `door-list`, `door-show`, `door-status`, `window-add`, `window-list`, `window-show`, `window-status`, `appointment-book`, `appointment-list`, `appointment-show`, `appointment-advance`, `appointment-reschedule`, `dock-report`, `lane-add`, `lane-list`, `lane-status`, `shipment-create`, `shipment-list`, `shipment-show`, `shipment-line`, `shipment-sort`, `shipment-load`, `shipment-advance`, `crossdock-dwell`, `centre-add`, `centre-list`, `centre-show`, `centre-status`, `intake-open`, `intake-list`, `intake-show`, `intake-line`, `intake-count`, `intake-grade`, `intake-route`, `disposition-complete`, `intake-advance`, `returns-report`, `trolley-add`, `trolley-list`, `trolley-show`, `trolley-move`, `trolley-history`, `trolley-advance`, `maintenance-schedule`, `maintenance-list`, `maintenance-advance`, `trolley-census`, `trolley-overdue` |
| `treasury` | `bank-add`, `bank-list`, `bank-show`, `bank-status`, `bank-movement`, `bank-movements`, `cash-position`, `liquidity`, `transfer-create`, `transfer-show`, `transfer-execute`, `transfer-cancel`, `transfer-reverse`, `currency-add`, `fx-rate-add`, `fx-rate-on`, `fx-convert`, `invoice-fx-assign`, `invoice-fx-show`, `fx-stale`, `fx-revalue`, `currency-retire`, `gateway-add`, `settlement-import`, `settlement-show`, `settlement-match`, `settlement-exceptions`, `settlement-resolve`, `settlement-manual-match`, `settlement-summary`, `dunning-policy-add`, `dunning-policy-list`, `dunning-preview`, `dunning-run`, `dunning-items`, `dunning-item-status`, `promise-add`, `promise-list`, `promise-evaluate`, `promise-cancel`, `revenue-schedule-add`, `revenue-schedule-show`, `revenue-recognize`, `revenue-reverse`, `revenue-deferred`, `revenue-waterfall`, `gateway-retire`, `dunning-policy-retire`, `revenue-activate`, `revenue-cancel` |
| `catering` | `group-add`, `group-list`, `group-show`, `group-status`, `group-member-add`, `group-member-leave`, `group-split-preview`, `programme-add`, `programme-list`, `programme-show`, `programme-status`, `programme-line-set`, `programme-line-remove`, `programme-covers`, `programme-par`, `service-day-record`, `service-day-close`, `service-days`, `chef-assign`, `chef-list`, `chef-show`, `chef-status`, `chef-size`, `chef-exchange`, `chef-overdue`, `hygiene-audit-add`, `hygiene-item-add`, `hygiene-start`, `hygiene-score`, `hygiene-complete`, `hygiene-show`, `hygiene-action-add`, `hygiene-action-status`, `hygiene-reaudit`, `hygiene-overdue`, `soil-assess`, `soil-apply`, `soil-list`, `loss-report`, `loss-status`, `loss-summary`, `season-add`, `season-line-set`, `season-status`, `season-forecast`, `billing-run-create`, `billing-run-show`, `billing-run-finalise`, `billing-run-cancel`, `site-scorecard` |
| `care-education` | `institution-add`, `institution-list`, `institution-status`, `house-add`, `house-list`, `segregation-rule-add`, `person-add`, `person-list`, `person-show`, `person-status`, `bag-add`, `bag-list`, `garment-add`, `garment-list`, `garment-status`, `collection-add`, `collection-show`, `collection-list`, `collection-status`, `collection-item-add`, `collector-add`, `collector-list`, `collector-revoke`, `handover-add`, `access-record`, `access-list`, `term-add`, `term-list`, `par-set`, `par-report`, `demand-profile-add`, `demand-forecast`, `plan-add`, `plan-list`, `subscription-add`, `subscription-show`, `subscription-status`, `credit-grant`, `credit-use`, `credit-balance`, `locker-add`, `locker-list`, `drop-add`, `drop-status`, `drop-pickup`, `drop-list`, `lost-add`, `lost-claim`, `lost-dispose`, `lost-list`, `charge-add`, `charge-settle`, `billing-split` |
| `franchise` | `franchisee-add`, `franchisee-list`, `franchisee-show`, `franchisee-status`, `agreement-add`, `agreement-list`, `agreement-show`, `agreement-activate`, `agreement-status`, `agreement-renew`, `agreement-terminate`, `grant-add`, `grant-list`, `grant-end`, `grant-conflict-check`, `plant-assign`, `plant-assignments`, `plant-unassign`, `statement-add`, `statement-show`, `statement-list`, `statement-issue`, `statement-void`, `payment-add`, `payment-list`, `arrears`, `marketing-balance`, `marketing-spend`, `marketing-adjust`, `pool-add`, `pool-show`, `pool-allocate`, `pool-issue`, `pool-void`, `benchmark-network`, `benchmark-for`, `audit-add`, `audit-show`, `audit-status`, `finding-add`, `finding-cure`, `finding-waive`, `findings-overdue`, `transfer-add`, `transfer-show`, `transfer-status`, `transfer-decide`, `transfer-complete`, `opening-add`, `opening-advance`, `opening-checklist`, `opening-item`, `network-summary` |
| `esg` | `definition-add`, `definition-list`, `definition-show`, `scope-map-add`, `scope-map-list`, `scope-categorise`, `inventory-preview`, `report-generate`, `report-list`, `report-show`, `report-lines`, `report-finalise`, `report-restate`, `report-compare`, `pack-create`, `pack-list`, `pack-show`, `pack-items`, `pack-completeness`, `pack-seal`, `pack-verify`, `definition-retire`, `statement-run`, `statement-run-show`, `statement-list`, `statement-show`, `statement-reconcile`, `target-add`, `target-list`, `target-show`, `target-path`, `target-progress-record`, `target-progress`, `target-required`, `finding-add`, `finding-list`, `finding-show`, `finding-respond`, `finding-close`, `findings-overdue`, `disclosure-item-add`, `disclosure-item-list`, `disclosure-assess`, `disclosure-signoff`, `disclosure-reject`, `disclosure-checklist`, `overview`, `trend`, `target-retire`, `disclosure-item-retire` |
| `maritime` | `port-add`, `port-list`, `port-status`, `vessel-add`, `vessel-list`, `vessel-status`, `route-add`, `voyage-add`, `voyage-list`, `voyage-status`, `port-call-add`, `port-call-list`, `port-call-status`, `ship-programme-add`, `ship-programme-line-add`, `ship-programme-list`, `ship-programme-status`, `turnaround-plan`, `turnaround-list`, `turnaround-advance`, `station-add`, `blanket-programme-add`, `flight-add`, `flight-advance`, `airline-list`, `airline-status`, `depot-add`, `sleeper-add`, `carriage-add`, `depot-cycle-plan`, `depot-cycle-advance`, `rail-list`, `rail-status`, `billing-run`, `billing-list`, `report` |
| `events` | `venue-add`, `venue-list`, `venue-show`, `venue-status`, `venue-hold-add`, `venue-calendar`, `package-add`, `package-line-add`, `package-show`, `package-quote`, `booking-add`, `booking-list`, `booking-show`, `booking-status`, `booking-conflicts`, `deposit-hold`, `deposit-release`, `deposit-forfeit`, `deposit-statement`, `window-plan`, `window-status`, `window-board`, `count-record`, `count-variance`, `towel-profile-add`, `towel-snapshot`, `towel-depth`, `settlement-generate`, `settlement-show`, `settlement-finalise`, `deposit-exposure`, `window-conflicts`, `towel-forecast`, `overview`, `harm-report`, `venue-utilisation` |
| `intl` | `region-add`, `country-add`, `country-list`, `country-show`, `assignment-add`, `assignment-list`, `assignment-end`, `commodity-add`, `tariff-add`, `tariff-list`, `duty-quote`, `transfer-create`, `transfer-line-add`, `transfer-show`, `transfer-list`, `transfer-declare`, `transfer-advance`, `declaration-create`, `declaration-show`, `declaration-decide`, `language-add`, `template-add`, `template-string-add`, `translation-set`, `translation-approve`, `completeness`, `template-render`, `window-add`, `window-list`, `window-convert`, `window-conflicts`, `exception-add`, `report-generate`, `report-show`, `report-finalise`, `overview` |
| `portal` | `account-add`, `account-list`, `account-show`, `account-status`, `grant-add`, `grant-revoke`, `rule-add`, `rule-list`, `rule-show`, `rule-retire`, `rule-line-set`, `stock-count`, `suggest`, `order-create`, `order-list`, `order-show`, `order-cancel`, `policy-add`, `policy-list`, `policy-retire`, `delegation-add`, `delegation-revoke`, `order-submit`, `approval-pending`, `approval-decide`, `approval-escalate`, `usage-dashboard`, `usage-snapshot`, `sla-generate`, `sla-show`, `sla-publish`, `pref-set`, `pref-list`, `notify-queue`, `notify-list`, `overview` |
| `defence` | `unit-add`, `unit-show`, `unit-status`, `contract-add`, `contract-line-add`, `contract-status`, `contract-statement`, `kit-add`, `kit-line-add`, `kit-quote`, `deployment-add`, `deployment-show`, `deployment-status`, `deployment-issue`, `deployment-return`, `programme-add`, `programme-line-add`, `programme-show`, `issue-add`, `issue-return`, `issue-overdue`, `decon-add`, `decon-status`, `decon-complete`, `stockpile-add`, `stockpile-line-set`, `stockpile-show`, `stockpile-movement`, `relief-add`, `relief-demand-add`, `relief-show`, `relief-status`, `allocation-run`, `allocation-dispatch`, `allocation-cancel`, `readiness-generate`, `readiness-publish`, `overview` |
| `retail` | `store-add`, `store-list`, `store-status`, `machine-add`, `machine-list`, `machine-status`, `till-open`, `till-movement`, `till-close`, `till-show`, `cycle-sale`, `machine-board`, `plan-add`, `plan-list`, `plan-retire`, `member-add`, `member-show`, `member-status`, `subscription-add`, `subscription-renew`, `subscription-status`, `credit-statement`, `credit-adjust`, `loyalty-statement`, `loyalty-adjust`, `loyalty-expire`, `order-add`, `order-line-add`, `order-show`, `order-list`, `order-status`, `order-pay`, `order-burn`, `refund-open`, `refund-decide`, `refund-pay`, `overview` |
| `smart-plant` | `sensor-add`, `sensor-list`, `sensor-show`, `sensor-status`, `calibration-record`, `calibration-list`, `calibration-due`, `import-file`, `import-show`, `import-failures`, `reading-add`, `reading-list`, `rollup-build`, `rollup-list`, `series-stats`, `rule-add`, `rule-list`, `rule-status`, `alert-evaluate`, `alert-list`, `alert-status`, `model-add`, `model-list`, `model-show`, `assess`, `remaining-life`, `work-order-generate`, `work-order-list`, `work-order-status`, `twin-node-add`, `twin-node-list`, `twin-node-status`, `twin-link-add`, `twin-snapshot`, `twin-snapshot-show`, `twin-bottleneck`, `twin-what-if`, `overview` |
| `market` | `rule-add`, `rule-list`, `rule-show`, `rule-activate`, `rule-retire`, `demand-record`, `demand-list`, `price-quote`, `price-simulate`, `simulation-list`, `simulation-show`, `lot-add`, `lot-list`, `lot-show`, `lot-open`, `lot-cancel`, `bid-place`, `bid-list`, `bid-withdraw`, `lot-clear`, `lot-settle`, `settlement-list`, `auction-report`, `portfolio-create`, `portfolio-line-add`, `portfolio-finalise`, `portfolio-list`, `portfolio-show`, `portfolio-analyse`, `renewal-candidates`, `scenario-create`, `scenario-evaluate`, `scenario-list`, `scenario-show`, `scenario-compare`, `overview` |
| `construction` | `site-add`, `site-list`, `site-show`, `site-activate`, `site-complete`, `crew-add`, `crew-list`, `worker-add`, `worker-list`, `garment-issue`, `garment-return`, `garment-list`, `exchange-due`, `ppe-check`, `ppe-compliance`, `hire-item-add`, `hire-item-list`, `hire-contract-add`, `hire-contract-show`, `hire-inspect`, `hire-settle`, `hire-report`, `sub-add`, `sub-list`, `batch-send`, `batch-return`, `batch-check`, `batch-settle`, `batch-list`, `welfare-unit-add`, `welfare-service`, `welfare-list`, `welfare-overdue`, `charge-add`, `charge-allocate`, `overview` |
| `pharma` | `grade-add`, `grade-list`, `grade-show`, `grade-status`, `programme-add`, `programme-list`, `programme-show`, `garment-add`, `programme-status`, `gowning-add`, `gowning-attempt`, `gowning-check`, `gowning-status`, `batch-plan`, `batch-list`, `batch-show`, `batch-process`, `dose-record`, `batch-submit`, `batch-release`, `batch-reject`, `batch-audit`, `test-record`, `test-list`, `oos-open`, `oos-close`, `protocol-add`, `protocol-step-add`, `protocol-step-execute`, `protocol-status`, `deviation-open`, `deviation-close`, `capa-add`, `capa-status`, `overview`, `billing-report` |
| `efleet` | `ev-add`, `ev-list`, `ev-show`, `ev-status`, `charger-add`, `charger-list`, `charger-status`, `compatibility`, `tariff-add`, `tariff-list`, `tariff-status`, `session-record`, `session-list`, `session-show`, `session-void`, `charge-quote`, `charging-report`, `plan-add`, `plan-list`, `plan-confirm`, `plan-cancel`, `plan-complete`, `plan-board`, `battery-record`, `battery-list`, `battery-report`, `battery-fleet`, `route-plan-add`, `route-plan-list`, `route-plan-select`, `route-plan-reject`, `route-compare`, `carbon-report`, `assignment-record`, `assignment-list`, `assignment-void`, `wellbeing-report`, `wellbeing-fleet`, `overview` |
| `capital` | `policy-add`, `policy-list`, `policy-status`, `limit-add`, `limit-list`, `limit-status`, `cover-check`, `claim-file`, `claim-list`, `claim-assess`, `claim-decide`, `claim-pay`, `claim-recovery`, `claim-close`, `batch-add`, `batch-line-add`, `batch-show`, `batch-list`, `batch-fund`, `batch-collect`, `batch-settle`, `batch-cancel`, `facility-add`, `facility-list`, `facility-move`, `covenant-add`, `covenant-list`, `covenant-test`, `test-list`, `waiver-request`, `waiver-decide`, `pack-create`, `pack-line-add`, `pack-finalise`, `pack-show`, `overview` |
| `agri` | `holding-add`, `holding-list`, `holding-status`, `site-add`, `site-list`, `site-status`, `cohort-add`, `cohort-list`, `cohort-status`, `issue-add`, `issue-list`, `issue-return`, `issue-close`, `programme-add`, `programme-list`, `programme-status`, `demand-check`, `audit-record`, `audit-list`, `audit-close`, `plan-add`, `plan-line-add`, `plan-show`, `plan-approve`, `plan-status`, `charge-add`, `charge-line-add`, `charge-show`, `charge-assess`, `charge-decide`, `block-add`, `block-list`, `block-status`, `block-week-add`, `block-show`, `overview` |
| `depot` | `depot-add`, `depot-list`, `depot-show`, `shift-add`, `status`, `uniform-add`, `uniform-line-add`, `uniform-show`, `issue-add`, `issue-list`, `issue-return`, `issue-close`, `cold-add`, `cold-garment-add`, `cold-show`, `rotation-record`, `inspection-record`, `kit-add`, `kit-line-add`, `kit-show`, `agency-issue`, `agency-list`, `agency-return`, `agency-close`, `welfare-add`, `welfare-list`, `towel-count`, `peak-add`, `peak-line-add`, `peak-show`, `peak-confirm`, `peak-check`, `charge-add`, `charge-line-add`, `charge-finalise`, `overview` |
| `civic` | `framework-add`, `framework-list`, `framework-status`, `calloff-add`, `calloff-line-add`, `calloff-show`, `calloff-list`, `calloff-move`, `programme-add`, `programme-show`, `programme-status`, `void-add`, `void-move`, `pack-issue`, `pack-move`, `lot-add`, `lot-show`, `lot-move`, `bid-add`, `bid-move`, `lot-award`, `kpi-add`, `kpi-record`, `credit-list`, `credit-decide`, `disclosure-add`, `disclosure-item-add`, `disclosure-show`, `disclosure-list`, `disclosure-move`, `budget-add`, `budget-allocate`, `budget-spend-add`, `budget-report`, `budget-status`, `overview` |
| `spc` | `gauge-add`, `gauge-list`, `gauge-status`, `cal-add`, `cal-list`, `cal-due`, `chart-add`, `chart-list`, `chart-show`, `chart-status`, `subgroup-add`, `chart-freeze`, `capability-add`, `capability-list`, `capability-approve`, `msa-add`, `msa-reading-add`, `msa-analyse`, `msa-list`, `msa-approve`, `bias-add`, `bias-reading-add`, `bias-analyse`, `audit-add`, `audit-section-add`, `audit-close`, `audit-list`, `scorecard-add`, `scorecard-finalise`, `scorecard-list`, `ncr-add`, `ncr-move`, `ncr-list`, `ncr-pareto`, `ncr-trend`, `overview` |
| `leisure` | `venue-add`, `venue-list`, `venue-status`, `zone-add`, `fixture-add`, `fixture-list`, `fixture-status`, `fixture-complete`, `fixture-demand`, `chain-add`, `site-add`, `site-list`, `tier-add`, `member-add`, `member-list`, `member-status`, `programme-add`, `programme-list`, `point-add`, `count-add`, `loss-report`, `treatment-add`, `session-add`, `spa-report`, `job-add`, `job-move`, `job-list`, `turnaround-report`, `charge-add`, `charge-show`, `charge-finalise`, `pass-add`, `pass-redeem`, `pass-list`, `peak-add`, `peak-day-add`, `peak-approve`, `overview` |
| `factory` | `plant-add`, `plant-list`, `line-add`, `line-list`, `shift-add`, `shift-list`, `programme-add`, `programme-item-add`, `programme-list`, `programme-status`, `worker-add`, `worker-list`, `locker-add`, `locker-changeover`, `locker-list`, `garment-add`, `garment-list`, `garment-status`, `issue-add`, `issue-return`, `issue-lost`, `issue-overdue`, `paint-add`, `paint-validate`, `paint-list`, `esd-test-add`, `esd-due`, `esd-list`, `repair-add`, `repair-approve`, `repair-complete`, `charge-add`, `charge-finalise`, `charge-show`, `audit-add`, `audit-section-add`, `audit-close`, `audit-list`, `compliance`, `overview` |
| `people2` | `programme-add`, `programme-list`, `programme-status`, `milestone-add`, `milestone-list`, `cohort-add`, `cohort-status`, `mentor-add`, `mentor-status`, `apprentice-enrol`, `apprentice-list`, `mentor-assign`, `apprentice-hours`, `assessment-add`, `apprentice-progress`, `apprentice-status`, `cohort-report`, `wellbeing-add`, `wellbeing-status`, `wellbeing-summary`, `initiative-add`, `participation-add`, `survey-add`, `survey-question-add`, `survey-open`, `survey-response-add`, `survey-close`, `absence-add`, `absence-linkage`, `pattern-add`, `pattern-list`, `pattern-evaluate`, `pattern-status`, `optimisation-run`, `optimisation-adopt`, `overtime-add`, `overtime-allocate`, `overtime-fairness`, `overview` |
| `warehouse` | `target-add`, `target-list`, `target-status`, `job-add`, `job-list`, `job-show`, `job-status`, `job-column-add`, `job-watermark-reset`, `run-execute`, `run-retry`, `run-list`, `run-show`, `run-render`, `dimension-add`, `dimension-list`, `dimension-status`, `metric-add`, `metric-list`, `metric-show`, `metric-status`, `metric-evaluate`, `metric-link-dimension`, `usage-record`, `usage-top`, `contract-add`, `contract-list`, `contract-show`, `contract-status`, `version-add`, `version-column-add`, `version-publish`, `version-compatibility`, `contract-evaluate`, `breach-list`, `breach-move`, `overview` |
| `stay` | `property-add`, `property-list`, `property-show`, `property-status`, `unit-add`, `unit-list`, `unit-status`, `pack-add`, `pack-line-add`, `pack-list`, `pack-show`, `pack-status`, `season-add`, `season-list`, `season-status`, `booking-add`, `booking-list`, `booking-show`, `booking-status`, `changeover-add`, `changeover-list`, `changeover-complete`, `changeover-status`, `term-add`, `term-list`, `term-show`, `term-status`, `claim-add`, `claim-list`, `claim-move`, `charge-run-build`, `charge-run-list`, `charge-run-show`, `charge-run-move`, `peak-add`, `peak-show`, `peak-status`, `occupancy-report`, `overview` |
| `clinic` | `site-add`, `site-list`, `site-status`, `unit-add`, `unit-list`, `unit-status`, `programme-add`, `programme-list`, `programme-show`, `programme-status`, `par-set`, `par-list`, `pack-add`, `pack-list`, `pack-move`, `pack-expire-sweep`, `exchange-record`, `exchange-list`, `exchange-show`, `exchange-reconcile`, `exchange-dispute`, `outstanding`, `quarantine-list`, `quarantine-move`, `wearer-add`, `wearer-list`, `wearer-move`, `visit-add`, `visit-list`, `visit-move`, `charge-run`, `charge-list`, `charge-show`, `charge-approve`, `charge-settle`, `charge-void`, `compliance-evaluate`, `compliance-list`, `compliance-show`, `overview` |
| `flow` | `network-add`, `network-list`, `network-status`, `node-add`, `node-list`, `node-status`, `link-add`, `link-list`, `profile-add`, `profile-list`, `profile-status`, `demand-add`, `demand-list`, `plan-generate`, `plan-list`, `plan-show`, `allocation-add`, `plan-approve`, `plan-adopt`, `plan-move`, `bottleneck-analyse`, `bottleneck-list`, `bottleneck-show`, `toc-add`, `toc-list`, `toc-show`, `toc-step`, `constraint-record`, `dbr-add`, `dbr-status`, `dbr-check`, `throughput-add`, `throughput-list`, `throughput-finalise`, `scenario-add`, `scenario-evaluate`, `scenario-decide`, `overview` |
| `bid-desk` | `block-add`, `block-list`, `block-show`, `block-status`, `block-expiring`, `version-add`, `version-list`, `version-approve`, `version-reject`, `usage-record`, `usage-list`, `opp-add`, `opp-list`, `opp-show`, `opp-move`, `scorecard-add`, `criterion-add`, `scorecard-score`, `scorecard-decide`, `scorecard-show`, `competitor-add`, `competitor-show`, `intel-add`, `intel-list`, `checklist-add`, `item-add`, `item-move`, `checklist-move`, `checklist-submit`, `checklist-show`, `review-add`, `review-show`, `reason-analysis`, `lesson-add`, `lesson-move`, `report-pipeline`, `report-win-rate`, `report-deadlines`, `overview` |
| `campus` | `inst-add`, `inst-list`, `inst-show`, `term-add`, `hall-add`, `hall-show`, `hall-occupancy`, `hall-programme`, `hall-status`, `wave-add`, `wave-list`, `wave-move`, `team-add`, `team-show`, `team-restock`, `fixture-add`, `fixture-list`, `fixture-issue`, `fixture-return`, `fixture-settle`, `fitting-add`, `fitting-book`, `fitting-move`, `credit-open`, `credit-topup`, `credit-spend`, `credit-waive`, `credit-show`, `credit-status`, `lost-add`, `lost-claim`, `lost-dispose`, `lost-list`, `charge-add`, `charge-approve`, `charge-post`, `charge-show`, `peak-plan`, `report-occupancy`, `overview` |
| `attire` | `garment-add`, `garment-list`, `garment-show`, `garment-status`, `ensemble-add`, `ensemble-piece`, `ensemble-activate`, `ensemble-show`, `member-add`, `member-show`, `member-credits`, `member-tier`, `season-add`, `quote`, `booking-add`, `booking-list`, `booking-show`, `booking-confirm`, `booking-cancel`, `booking-dispatch`, `booking-return`, `deposit-hold`, `deposit-ledger`, `deposit-settle`, `booking-no-show`, `damage-add`, `damage-approve`, `damage-reject`, `wearer-add`, `wearer-show`, `fitting-add`, `fitting-list`, `fitting-move`, `alteration-add`, `alteration-move`, `cleaning-queue`, `cleaning-move`, `report-utilisation`, `report-revenue`, `overview` |
| `circular` | `partner-add`, `partner-fibre-add`, `partner-list`, `partner-show`, `partner-status`, `partner-capacity`, `lot-add`, `lot-fibre-add`, `lot-list`, `lot-show`, `lot-seal`, `lot-close`, `sorting-add`, `sorting-outcome-add`, `sorting-complete`, `sorting-show`, `shipment-add`, `shipment-show`, `shipment-dispatch`, `shipment-receive`, `shipment-abandon`, `custody-add`, `custody-list`, `output-add`, `output-decide`, `output-show`, `epr-add`, `epr-placement-add`, `epr-accrue`, `epr-settle`, `epr-show`, `claim-add`, `claim-decide`, `claim-publish`, `claim-show`, `report-diversion`, `report-circularity`, `report-epr`, `scorecard`, `overview` |
| `addons` | `listing-add`, `listing-list`, `listing-show`, `listing-status`, `version-add`, `version-list`, `review-submit`, `review-start`, `review-check`, `review-decide`, `review-list`, `review-show`, `version-suspend`, `manifest-declare`, `manifest-capability`, `manifest-scope`, `manifest-decide`, `manifest-show`, `install-add`, `install-list`, `install-move`, `install-version`, `api-add`, `api-list`, `api-move`, `change-add`, `change-list`, `compat-matrix`, `usage-record`, `usage-add-calls`, `usage-close`, `revenue-prepare`, `revenue-approve`, `revenue-pay`, `revenue-list`, `report-marketplace`, `report-risk`, `report-exposure`, `overview` |
| `report` | `par-shortages`, `customer-balances`, `revenue`, `delivery-variance`, `wash-throughput`, `stock-value`, `open-charges`, `route-day`, `statement`, `loss-rates`, `wash-backlog`, `contracts-expiring`, `vehicle-utilisation`, `plant-capacity`, `transfer-performance`, `repair-yield`, `machine-cycles`, `stock-ageing` |
| `audit` | `list` |
| `data` | `export`, `import`, `backup`, `restore` |

Run `linenloop <group> <command> --help` for the exact flags of any command.

`health` is the cheap liveness probe (integrity and schema version) used
by the container healthcheck. `doctor` runs the deeper checks — foreign
keys, negative stock balances, invoice totals, overpayments — and prints
a record count for every table. Both exit `1` when a check fails or warns.

## A working day

```bash
linenloop --db plant.db init
linenloop --db plant.db --actor sam customer add --code HTL-01 --name "Harbour Hotel" --kind hotel --credit-limit 5000.00
linenloop --db plant.db --actor sam item add --code SHT-Q --name "Queen sheet" --category sheet --rental 1.85 --replacement 24.00 --weight-grams 650
linenloop --db plant.db --actor sam contract add --code C-100 --customer HTL-01 --starts 2027-01-01 --weekdays mon,thu
linenloop --db plant.db --actor sam contract line C-100 --item SHT-Q --par 120
linenloop --db plant.db --actor sam contract activate C-100
linenloop --db plant.db --actor sam stock receive --item SHT-Q --quantity 300
linenloop --db plant.db --actor sam delivery plan --code D-1 --contract C-100 --on 2027-01-04
linenloop --db plant.db --actor sam delivery line D-1 --item SHT-Q --kind deliver --quantity 120
linenloop --db plant.db --actor sam delivery pick D-1
linenloop --db plant.db --actor sam delivery dispatch D-1
linenloop --db plant.db --actor sam delivery complete D-1
linenloop --db plant.db report par-shortages
linenloop --db plant.db --actor sam invoice generate --code INV-1 --customer HTL-01 --period-start 2027-01-01 --period-end 2027-01-31
linenloop --db plant.db --actor sam invoice issue INV-1 --on 2027-02-01
```

Sites, contacts, rate cards, routes and charges compose with that day:

```bash
linenloop --db plant.db --actor sam site add --customer HTL-01 --code north --name "North Wing" --window-start 06:00 --window-end 09:00 --latitude 51.51 --longitude -0.12
linenloop --db plant.db --actor sam contact add --customer HTL-01 --name Jo --role operations --email jo@example.com --site north --primary
linenloop --db plant.db --actor sam rate-card create --code RC-2027 --name "2027 rates"
linenloop --db plant.db --actor sam rate-card line RC-2027 --item SHT-Q --min-quantity 100 --rental 1.50
linenloop --db plant.db --actor sam rate-card activate RC-2027
linenloop --db plant.db --actor sam rate-card assign RC-2027 --contract C-100 --effective-from 2027-01-01
linenloop --db plant.db --actor sam vehicle add --code VAN-1 --name Sprinter --capacity-grams 800000 --capacity-pieces 2000
linenloop --db plant.db --actor sam delivery plan --code D-2 --contract C-100 --on 2027-01-07
linenloop --db plant.db --actor sam delivery line D-2 --item SHT-Q --kind deliver --quantity 100
linenloop --db plant.db --actor sam delivery line D-2 --item SHT-Q --kind collect --quantity 100
linenloop --db plant.db --actor sam route create --code R-1 --name "Thursday north" --on 2027-01-07 --vehicle VAN-1 --driver Jo --depot-latitude 51.50 --depot-longitude -0.14
linenloop --db plant.db --actor sam route add-stop R-1 --delivery D-2
linenloop --db plant.db route load R-1
linenloop --db plant.db --actor sam delivery pick D-2
linenloop --db plant.db --actor sam route dispatch R-1
linenloop --db plant.db --actor sam delivery dispatch D-2
linenloop --db plant.db --actor sam delivery complete D-2 --delivered SHT-Q=100 --collected SHT-Q=94 --damaged SHT-Q=2
linenloop --db plant.db --actor sam route complete-stop R-1 --delivery D-2
linenloop --db plant.db --actor sam route complete R-1
linenloop --db plant.db --actor sam charge generate --delivery D-2 --tolerance 1 --damage-unit 6.00
linenloop --db plant.db report open-charges
linenloop --db plant.db report route-day --on 2027-01-07
linenloop --db plant.db report statement --customer HTL-01 --period-start 2027-01-01 --period-end 2027-01-31
linenloop --db plant.db report loss-rates --period-start 2027-01-01 --period-end 2027-01-31
linenloop --db plant.db report wash-backlog
linenloop --db plant.db report contracts-expiring --on 2027-01-07 --within-days 365
linenloop --db plant.db report vehicle-utilisation --period-start 2027-01-01 --period-end 2027-01-31
```

Multiple plants, transfers, repair and machines compose the same way.
Stock pools are per plant once a plant is named; the unassigned pool
(`plant_code=-` in reports) is the legacy single-plant bucket:

```bash
linenloop --db plant.db --actor sam plant add --code NORTH --name "North plant" --daily-capacity-grams 5000000
linenloop --db plant.db --actor sam plant add --code SOUTH --name "South plant"
linenloop --db plant.db --actor sam stock receive --item SHT-Q --quantity 100 --plant NORTH
linenloop --db plant.db --actor sam transfer create --code TR-1 --from NORTH --to SOUTH --on 2027-01-08
linenloop --db plant.db --actor sam transfer line TR-1 --item SHT-Q --quantity 40
linenloop --db plant.db --actor sam transfer dispatch TR-1
linenloop --db plant.db --actor sam transfer receive TR-1 --received SHT-Q=38 --damaged SHT-Q=2
linenloop --db plant.db plant stock
linenloop --db plant.db --actor sam repair create --code RO-1 --plant SOUTH --opened-on 2027-01-09 --labour-rate 30.00
linenloop --db plant.db --actor sam repair line RO-1 --item SHT-Q --quantity 2
linenloop --db plant.db --actor sam repair inspect RO-1 --item SHT-Q --repairable 1 --condemned 1
linenloop --db plant.db --actor sam repair start RO-1
linenloop --db plant.db --actor sam repair work RO-1 --item SHT-Q --labour-minutes 20 --parts 1.50 --repaired 1
linenloop --db plant.db --actor sam repair complete RO-1
linenloop --db plant.db --actor sam machine add --code W-1 --plant NORTH --name "Washer 1" --kind washer --capacity-grams 120000 --programs standard,whites_hot
linenloop --db plant.db --actor sam machine schedule W-1 --name descale --interval-days 30 --last-done-on 2027-01-01
linenloop --db plant.db machine due --as-of 2027-01-15
linenloop --db plant.db --actor sam stock move --item SHT-Q --from plant --to wash --quantity 10 --plant NORTH
linenloop --db plant.db --actor sam wash create --code WB-1 --program standard --machine-code W-1
linenloop --db plant.db --actor sam wash line WB-1 --item SHT-Q --quantity 10
linenloop --db plant.db --actor sam wash advance WB-1
linenloop --db plant.db --actor sam wash advance WB-1
linenloop --db plant.db --actor sam wash advance WB-1
linenloop --db plant.db --actor sam wash advance WB-1
linenloop --db plant.db report plant-capacity --period-start 2027-01-01 --period-end 2027-01-31
linenloop --db plant.db report stock-ageing
```

Scheduling, forecasting and recurring generation plan before they act:
previews write nothing, and conflicts are reported with exit `1`.

```bash
linenloop --db plant.db --actor sam calendar shift --machine W-1 --weekdays mon,tue,wed,thu,fri --start 06:00 --end 22:00
linenloop --db plant.db calendar shifts --machine W-1
linenloop --db plant.db schedule preview --horizon-start 2027-01-11T06:00 --horizon-end 2027-01-12T22:00 --plant NORTH
linenloop --db plant.db --actor sam schedule create --code SCH-1 --horizon-start 2027-01-11T06:00 --horizon-end 2027-01-12T22:00 --plant NORTH
linenloop --db plant.db schedule assignments SCH-1
linenloop --db plant.db --actor sam schedule apply SCH-1
linenloop --db plant.db planning generate-deliveries --start 2027-02-01 --end 2027-02-07 --contract C-100 --preview
linenloop --db plant.db --actor sam planning generate-deliveries --start 2027-02-01 --end 2027-02-07 --contract C-100
linenloop --db plant.db forecast par-advice --contract C-100 --lead-days 3 --service-level 95
```

Interchange and receivables close the loop. CSV files move one entity
per file (`csv entities` lists the columns; import reports bad rows by
number and `--dry-run` validates without applying). LLX1 fixed-format
files carry deliveries and invoices to partners who still batch by
file; see `docs/edi.md`. Month-end billing runs as a batch that a
second person approves before anything is issued:

```bash
linenloop --db plant.db csv entities
linenloop --db plant.db --actor sam invoice-run create --code RUN-2027-01 --period-start 2027-01-01 --period-end 2027-01-31
linenloop --db plant.db invoice-run candidates RUN-2027-01
linenloop --db plant.db --actor sam invoice-run generate RUN-2027-01
linenloop --db plant.db --actor pat invoice-run approve RUN-2027-01
linenloop --db plant.db --actor pat invoice-run issue RUN-2027-01 --on 2027-02-01
linenloop --db plant.db --actor sam credit-note issue --code CN-1 --invoice INV-1 --amount 22.00 --reason "short delivery agreed"
linenloop --db plant.db --actor sam payment record --code PAY-1 --customer HTL-01 --amount 100.00 --method bank_transfer --on 2027-02-10 --allocate INV-1=100.00
linenloop --db plant.db payment show PAY-1
linenloop --db plant.db dunning ageing --as-of 2027-02-15
linenloop --db plant.db metrics
linenloop --db plant.db errors list
```

People, quality and safety compose with the operating day. Rostering
refuses a shift the member may not work -- expired training or licence,
approved leave, or a working-time rule -- and names every reason:

```bash
linenloop --db plant.db --actor sam staff add --code DRV-1 --name Dana --role driver --plant NORTH --hourly-rate 18.00 --licence-class C --licence-expires 2028-01-01 --medical-expires 2028-01-01
linenloop --db plant.db --actor sam training course-add --code SAFE-DRIVE --name "Safe driving" --validity-days 365 --roles driver
linenloop --db plant.db --actor sam training record --staff DRV-1 --course SAFE-DRIVE --on 2026-12-01
linenloop --db plant.db training compliance --as-of 2027-01-01
linenloop --db plant.db --actor sam roster assign --code SH-1 --staff DRV-1 --role driver --starts 2027-01-11T06:00 --ends 2027-01-11T14:00 --plant NORTH
linenloop --db plant.db --actor sam roster confirm SH-1
linenloop --db plant.db roster coverage --on 2027-01-11
linenloop --db plant.db --actor sam defect add --code STN-01 --name Stain --category stain
linenloop --db plant.db inspection plan --lot-size 500 --aql-bps 250
linenloop --db plant.db --actor sam inspection open --code QC-1 --lot-size 100 --plant NORTH --item SHT-Q --inspector ivy --on 2027-01-11
linenloop --db plant.db --actor sam inspection record QC-1 --defects STN-01=1
linenloop --db plant.db --actor sam inspection close QC-1
linenloop --db plant.db --actor sam incident report --code INC-1 --kind near_miss --severity major --occurred 2027-01-11T07:30 --description "Forklift crossed the walkway" --plant NORTH
linenloop --db plant.db --actor sam incident investigate INC-1 --investigation "Walkway markings faded" --root-cause "No repaint schedule"
linenloop --db plant.db --actor sam action add --code CA-1 --incident INC-1 --description "Repaint walkway" --due 2027-01-20
linenloop --db plant.db --actor sam action complete CA-1 --evidence "Photos of new markings"
linenloop --db plant.db --actor pat action verify CA-1
linenloop --db plant.db --actor sam incident close INC-1
```

Purchasing closes the loop from catalogue to payment. Prices snapshot at
order time, approval and payment are segregated, and the three-way match
must pass before an invoice is approved:

```bash
linenloop --db plant.db --actor sam consumable add --code DET-ALK --name "Alkali detergent" --category chemical --reorder-level 5000 --hazard corrosive
linenloop --db plant.db --actor sam supplier add --code CHEMCO --name "Chem Co" --lead-time 5
linenloop --db plant.db --actor sam supplier product-add --supplier CHEMCO --sku ALK-25L --name "Alkali drum" --price 50.00 --unit drum --consumable DET-ALK --pack-quantity 25000
linenloop --db plant.db --actor sam purchase-order create --code PO-1 --supplier CHEMCO --plant NORTH --ordered 2027-01-04
linenloop --db plant.db --actor sam purchase-order line PO-1 --sku ALK-25L --quantity 4
linenloop --db plant.db --actor pat purchase-order approve PO-1
linenloop --db plant.db --actor sam purchase-order send PO-1
linenloop --db plant.db --actor sam receipt record --code GR-1 --purchase-order PO-1 --accepted ALK-25L=4 --on 2027-01-08
linenloop --db plant.db --actor sam supplier-invoice record --code SINV-1 --supplier CHEMCO --number INV-900 --issued 2027-01-09 --lines ALK-25L=4@50.00 --purchase-order PO-1
linenloop --db plant.db --actor sam supplier-invoice match SINV-1
linenloop --db plant.db --actor pat supplier-invoice approve SINV-1
linenloop --db plant.db --actor sam supplier-invoice pay SINV-1 --payment-code SPAY-1 --amount 200.00 --on 2027-01-20
linenloop --db plant.db --actor sam dosing rule --program standard --consumable DET-ALK --quantity-per-kg 8 --minimum 200
linenloop --db plant.db dosing rules --program standard
linenloop --db plant.db valuation totals --plant NORTH
linenloop --db plant.db count abc
```

Commercial depth ties tax, escalation, deposits, statements, claims and
credit to the same records:

```bash
linenloop --db plant.db --actor sam tax add-jurisdiction --code EG-VAT --name "Egypt VAT" --country EG
linenloop --db plant.db --actor sam tax set-rate --jurisdiction EG-VAT --rate-bps 1400 --effective-from 2026-01-01
linenloop --db plant.db --actor sam tax assign-site --customer HTL-01 --site north --jurisdiction EG-VAT --effective-from 2026-01-01
linenloop --db plant.db tax site-rate --customer HTL-01 --site north --on 2027-01-01
linenloop --db plant.db --actor sam deposit receive --code DEP-1 --customer HTL-01 --amount 500.00 --received-on 2027-01-01 --method bond
linenloop --db plant.db deposit position --customer HTL-01
linenloop --db plant.db --actor sam statement generate --code STMT-2027-01 --period-start 2027-01-01 --period-end 2027-01-31
linenloop --db plant.db statement list-for-run STMT-2027-01
linenloop --db plant.db --actor sam credit assess --code CR-1 --customer HTL-01 --on 2027-02-01
linenloop --db plant.db credit latest --customer HTL-01
```

Telemetry and optimisation close the loop from meter to load to route:

```bash
linenloop --db plant.db --actor sam meter add --code ELEC-1 --kind energy --plant NORTH
linenloop --db plant.db --actor sam meter set-rate --kind energy --millicents-per-unit 25000 --effective-from 2026-01-01
linenloop --db plant.db --actor sam meter reading ELEC-1 --at 2027-01-01T00:00 --cumulative-milli 1000000
linenloop --db plant.db --actor sam meter reading ELEC-1 --at 2027-01-01T12:00 --cumulative-milli 1045000
linenloop --db plant.db meter consumption ELEC-1 --start 2027-01-01T00:00 --end 2027-01-01T23:59
linenloop --db plant.db load-plan queued --plant NORTH
linenloop --db plant.db kpi dashboard --period-start 2027-01-01 --period-end 2027-01-31
linenloop --db plant.db --actor sam kpi snapshot --code KPI-2027-01 --period-start 2027-01-01 --period-end 2027-01-31
```

Piece traceability tracks identity under the pooled balances. Scanner
imports exit `1` when any line is anomalous; the anomaly lines are
stored for follow-up:

```bash
linenloop --db plant.db --actor sam piece register-range --item SHT-Q --prefix SHT --first-serial 1 --count 4 --plant NORTH
linenloop --db plant.db --actor sam piece life-rule --item SHT-Q --max-washes 100 --warn-washes 80
linenloop --db plant.db --actor sam scan import --code SC-1 --event deliver --tags SHT-000001,SHT-000002 --customer HTL-01 --site north --at 2027-01-12T10:00
linenloop --db plant.db trace site --customer HTL-01 --site north --on 2027-01-12
linenloop --db plant.db piece position --customer HTL-01
linenloop --db plant.db piece coverage
```

Customer-facing work queues before it sends: the outbox is the
delivery log, and `notify sent`/`notify failed` record what the
transport did:

```bash
linenloop --db plant.db --actor sam notify template-add --code DEL-DONE --event delivery_completed --subject "Delivery {delivery_code} complete" --body "{delivered_pieces} pieces delivered to {customer_name}."
linenloop --db plant.db --actor sam notify rule-add --code R-DEL --event delivery_completed --template DEL-DONE
linenloop --db plant.db --actor sam notify delivery D-2
linenloop --db plant.db notify outbox --status queued
linenloop --db plant.db --actor sam document generate --code DOC-INV-1 --kind invoice --entity INV-1 --format html
linenloop --db plant.db --actor sam service add --code SL-HTL --customer HTL-01 --otif-target-bps 9500
linenloop --db plant.db service otif --period-start 2027-01-01 --period-end 2027-01-31 --customer HTL-01
linenloop --db plant.db --actor sam case open --code CASE-1 --customer HTL-01 --kind shortage --subject "Short collection" --severity major --opened-at 2027-01-12T12:00
linenloop --db plant.db --actor sam case respond CASE-1 --note "Investigating with the plant" --at 2027-01-12T15:00
linenloop --db plant.db --actor sam case resolve CASE-1 --resolution "Credited and re-delivered" --root-cause "Cage miscount" --at 2027-01-13T12:00
```

Finance journals operational events through role mappings, so account
numbers live in the chart, not in code. Entries must balance to post,
and a closed period refuses back-dated posting:

```bash
linenloop --db plant.db --actor sam gl account-add --code 1000 --name Cash --kind asset
linenloop --db plant.db --actor sam gl account-add --code 1100 --name Receivables --kind asset
linenloop --db plant.db --actor sam gl account-add --code 4000 --name Revenue --kind revenue
linenloop --db plant.db --actor sam gl account-add --code 2100 --name "Tax payable" --kind liability
linenloop --db plant.db --actor sam gl mapping-set --role cash --account 1000
linenloop --db plant.db --actor sam gl mapping-set --role accounts_receivable --account 1100
linenloop --db plant.db --actor sam gl mapping-set --role revenue --account 4000
linenloop --db plant.db --actor sam gl mapping-set --role tax_payable --account 2100
linenloop --db plant.db --actor sam gl account-add --code 2000 --name Payables --kind liability
linenloop --db plant.db --actor sam gl account-add --code 5000 --name Purchases --kind expense
linenloop --db plant.db --actor sam gl account-add --code 1200 --name "Input tax" --kind asset
linenloop --db plant.db --actor sam gl account-add --code 2200 --name "Deposits held" --kind liability
linenloop --db plant.db --actor sam gl account-add --code 4100 --name "Sales returns" --kind revenue
linenloop --db plant.db --actor sam gl mapping-set --role accounts_payable --account 2000
linenloop --db plant.db --actor sam gl mapping-set --role purchases --account 5000
linenloop --db plant.db --actor sam gl mapping-set --role input_tax --account 1200
linenloop --db plant.db --actor sam gl mapping-set --role deposits_held --account 2200
linenloop --db plant.db --actor sam gl mapping-set --role sales_returns --account 4100
linenloop --db plant.db --actor sam gl centre-add --code CC-NORTH --name "North ops" --plant NORTH
linenloop --db plant.db --actor sam gl generate --period-start 2027-01-01 --period-end 2027-01-31
linenloop --db plant.db --actor sam gl post-drafts --period-start 2027-01-01 --period-end 2027-01-31
linenloop --db plant.db gl trial-balance --as-of 2027-01-31
linenloop --db plant.db --actor sam budget add --code B-2027-02 --name February --period-start 2027-02-01 --period-end 2027-02-28
linenloop --db plant.db --actor sam budget line B-2027-02 --centre CC-NORTH --category expense --amount 5000.00
linenloop --db plant.db --actor sam budget approve B-2027-02
linenloop --db plant.db budget vs-actual B-2027-02
linenloop --db plant.db --actor sam cashflow run --code CF-2027-02 --as-of 2027-02-01 --weeks 8 --opening 10000.00
linenloop --db plant.db --actor sam period add --code 2027-01
```

Sustainability figures divide metered consumption by load weight;
carbon factors are operator-entered with their source, never invented
by the software:

```bash
linenloop --db plant.db --actor sam sustain factor-set --kind energy --grams 400 --effective-from 2026-01-01 --source "operator grid factor"
linenloop --db plant.db sustain intensity --period-start 2027-01-01 --period-end 2027-01-31
linenloop --db plant.db --actor sam sustain target-set --code T-WATER --metric water_per_kg --target-milli 9000 --period-start 2027-01-01 --period-end 2027-01-31 --plant NORTH
linenloop --db plant.db textile summary --period-start 2027-01-01 --period-end 2027-01-31
linenloop --db plant.db textile mass-balance --item SHT-Q
linenloop --db plant.db --actor sam wearer add --code W-1 --customer HTL-01 --name Ana --site north
linenloop --db plant.db --actor sam wearer fitting W-1 --item SHT-Q --size M --sets 3
linenloop --db plant.db wearer size-demand --customer HTL-01
linenloop --db plant.db --actor sam room add --code RT-STD --customer HTL-01 --name Standard --rooms 50 --occupancy-bps 8000
linenloop --db plant.db --actor sam room line RT-STD --item SHT-Q --pieces-per-room-milli 2000
linenloop --db plant.db room scenario --customer HTL-01 --occupancy-bps 5000
```

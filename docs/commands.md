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
| (top level) | `init`, `doctor`, `health` |
| `customer` | `add`, `list`, `show`, `suspend`, `activate`, `close`, `position`, `stock` |
| `site` | `add`, `list`, `show`, `close`, `activate` |
| `contact` | `add`, `list`, `primary`, `set-primary`, `deactivate` |
| `item` | `add`, `list`, `show`, `price`, `retire` |
| `contract` | `add`, `list`, `show`, `activate`, `pause`, `end`, `line`, `lines` |
| `plant` | `add`, `list`, `show`, `activate`, `pause`, `close`, `set-default`, `stock`, `items` |
| `transfer` | `create`, `line`, `list`, `show`, `lines`, `dispatch`, `return`, `cancel`, `receive`, `loss`, `open` |
| `repair` | `create`, `line`, `list`, `show`, `lines`, `inspect`, `start`, `complete`, `cancel`, `work`, `backlog`, `costs` |
| `machine` | `add`, `list`, `show`, `activate`, `maintenance`, `retire`, `schedule`, `schedules`, `due`, `downtime`, `close-downtime`, `events`, `availability` |
| `stock` | `receive`, `move`, `adjust`, `summary`, `movements` |
| `delivery` | `plan`, `line`, `list`, `show`, `lines`, `pick`, `dispatch`, `complete`, `cancel` |
| `wash` | `create`, `line`, `list`, `show`, `lines`, `advance`, `fail` |
| `vehicle` | `add`, `list`, `show`, `activate`, `maintenance`, `retire` |
| `route` | `create`, `list`, `show`, `stops`, `add-stop`, `remove-stop`, `reorder`, `optimise`, `load`, `dispatch`, `complete`, `cancel`, `complete-stop` |
| `invoice` | `generate`, `line`, `list`, `show`, `lines`, `issue`, `pay`, `void`, `mark-overdue` |
| `charge` | `generate`, `add`, `list`, `show`, `waive`, `dispute`, `reinstate` |
| `rate-card` | `create`, `line`, `remove-line`, `list`, `show`, `lines`, `activate`, `retire`, `assign`, `assignments` |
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

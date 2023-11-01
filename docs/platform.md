# Platform: plugins, connectors, jobs, config-as-code, diagnostics

The platform group (`linenloop platform ...`) is where other
systems and scheduled work meet Linenloop. Its security posture is
uniform: **everything supplied from outside is data, validated
against a closed catalogue**. There is no plugin code to execute,
no job command to shell out to, no connector script. Adding a
capability, transformation or handler is a code change with tests.

File inputs and outputs are confined to `--base` (default: the
working directory). A path that escapes the base — `../`, an
absolute path elsewhere, a symlink out — is refused. Documents are
size-bounded, duplicate JSON keys are refused, and written
documents are `0600` and never silently overwritten (`--force`).

## Plugins

A plugin is a manifest: declared capabilities, granted
permissions, and hooks naming transformations from a closed
catalogue (`platform plugin-catalogue` lists all three).

```json
{
  "code": "tidy-names",
  "name": "Tidy Names",
  "version": "1.0.0",
  "api_version": "1.2.0",
  "requires": ">=0.27.0,<1.0.0",
  "capabilities": ["transform_records", "read_customers"],
  "permissions": ["records:transform", "customers:read"],
  "hooks": [
    {"name": "clean-customer", "event": "customer.created",
     "transform": "trim_fields", "params": {"fields": ["name", "email"]}}
  ]
}
```

```console
linenloop platform plugin-register --file manifest.json --base ./imports
linenloop platform plugin-enable tidy-names
linenloop platform plugin-hook tidy-names clean-customer \
  --record '{"name": "  Harbour ", "email": " jo@example.com "}'
```

Rules enforced at registration and again at enable time:

- Unknown capabilities/permissions are refused; dangerous ones
  (`filesystem`, `network`, `subprocess`, `*`, …) are refused by
  name. Keys that would carry code (`entrypoint`, `command`,
  `module`, `url`, `script`) are refused outright.
- Every capability requires its mapped permission in the same
  manifest. Hooks require the `transform_records` capability.
- `api_version` must be major-equal to the platform API and not
  newer in minor; `requires` comparators (`>=`, `<=`, `>`, `<`,
  `==`) are checked against the running build.
- Lifecycle: `registered → enabled ⇄ disabled → retired`
  (terminal). A replacement manifest (`plugin-update`) needs a
  strictly greater version and a disabled/registered plugin, so
  what an enabled plugin does never changes underneath you.
- Hook records are flat maps of scalars (≤64 fields, ≤2000 chars
  per field; floats refused — money is integer cents). Every hook
  run, including refused ones, is recorded with the input hash.

Transformations: `trim_fields`, `lower_fields`, `upper_fields`,
`redact_fields`, `drop_fields`, `default_field`, `rename_field`
(refuses to overwrite), `clamp_int`, `prefix_field`,
`suffix_field`. Fields a transform names but the record lacks are
skipped, except `default_field`, whose job is absence.

## Connectors

A connector maps a supplier file onto a target entity
(`customers`, `items`, `plants`, `vehicles` — records derived
from operations, like invoices, are not importable). The mapping
is validated when defined: unknown fields, unmapped required
fields and transform/kind mismatches fail immediately. The
`status` field is not mappable; imported records start life
through the domain creators.

```json
{
  "code": "supplier-hotels",
  "name": "Supplier hotels",
  "target_entity": "customers",
  "source_format": "csv",
  "mapping": {
    "code":  {"source": "Ref", "transform": "upper"},
    "name":  {"source": "Hotel Name", "transform": "trim"},
    "kind":  {"default": "hotel"},
    "email": {"source": "Email", "transform": "lower"},
    "credit_limit": {"source": "Credit", "transform": "cents"}
  }
}
```

```console
linenloop platform connector-create --file connector.json --base ./imports
linenloop platform connector-run supplier-hotels hotels.csv --base ./imports
linenloop platform connector-run supplier-hotels hotels.csv \
  --mode apply --base ./imports
linenloop platform connector-errors supplier-hotels-0002
```

- Default mode is `dry_run`: every row is attempted through the
  real domain creators and rolled back, so "would import" means
  the same rules. The run and its row errors are recorded either
  way; a dry run with failures exits 1.
- `apply` commits good rows in one transaction with a savepoint
  per row (the CSV import discipline). Partial success exits 1
  and names the run; row errors carry spreadsheet row numbers.
- Money: a JSON integer is already cents, a string is a decimal
  amount (`"1.85"`), a float is refused.
- Bounds: 2 MiB source, 5000 rows, 64 columns, 2000 chars/cell.
  Only the source basename and SHA-256 are stored.
- Remapping requires disabling the connector first, so the
  meaning of the next scheduled import never changes silently.

## Jobs

Jobs run catalogue handlers on cron-like schedules (UTC):
`health_snapshot`, `diagnostics_bundle`, `config_export`,
`connector_import`, `plugin_hook`, `outbox_summary`,
`webhook_due` (`platform job-handlers`). This complements report
schedules (report files on a cadence) and the outbox/webhook
retry loops (delivery attempts); it is the general "run this
declared handler at these times" engine.

```console
linenloop platform job-create --code nightly-health --name "Nightly health" \
  --handler-kind health_snapshot --schedule "30 2 * * *"
linenloop platform job-preview --schedule "0 9 * * mon-fri" \
  --after 2027-01-08T10:00:00
linenloop platform job-run-due          # from cron/systemd timer
linenloop platform job-dead             # dead letters (exit 1 when any)
linenloop platform job-requeue nightly-health-20270105-023000
```

Schedules are five fields (minute hour day-of-month month
day-of-week) with `*`, `*/n`, `a-b`, `a-b/n`, lists, month and
weekday names, and `@hourly/@daily/@weekly/@monthly`. When both
day-of-month and day-of-week are restricted, standard cron **OR**
semantics apply. A schedule that can never fire (31 February) is
refused at definition time.

- **Idempotency:** scheduled runs key on `job@moment`; re-running
  the sweep or racing two schedulers creates one run. Manual
  `job-enqueue --key ...` returns the existing run for a repeat.
- **Overlap:** with the default `skip` policy a run claimed while
  a sibling holds an unexpired lock is recorded
  `skipped_overlap`. `--overlap allow` permits concurrency.
- **Retries:** exponential backoff (`--backoff-seconds × 2ⁿ`,
  capped at a day) until `--max-attempts`, then `dead` for a
  human. `job-run-due` exits 1 when any run failed or died.
- **Missed occurrences** collapse into one run after downtime,
  matching report schedules. Pausing and resuming recomputes the
  next occurrence; a stale one never fires on resume.
- A claimed run whose worker died becomes claimable again when
  its lease expires, with the attempt counted.
- `connector_import` jobs must declare `base` in params:
  unattended imports never resolve paths against the scheduler's
  working directory.

## Configuration as code

Tenant config values, feature flags (with tenant overrides) and
rate cards as one versioned JSON document:

```console
linenloop platform config-export --tenant ACME --out config.json --base .
linenloop platform config-plan --file config.json --base .   # exit 1 on conflicts
linenloop platform config-show PLAN-0001
linenloop platform config-apply PLAN-0001
```

- `plan` diffs the document against current state and persists
  the change set: `create` / `update` / `delete` / `noop` /
  `conflict` per entry. Semantic problems (unknown config key,
  scope violations, a retired flag asked back, lines changed on
  an active card, missing items/tenants) are conflict items, so
  one plan shows every problem. Structural problems (unknown
  keys, wrong types, float money) refuse the document.
- `apply` re-exports current state and compares it with the
  plan's base hash. Any drift marks the plan `conflicted` and
  refuses; plan again to see the new diff. Execution goes through
  the domain functions in one transaction, histories included.
- `"prune": true` makes absence meaningful: config values are
  unset, flags and cards retired, overrides cleared. Without it,
  absent entries are kept.
- Identity is not config: flag/card names and descriptions cannot
  change through a document (declare a new flag/card), and active
  rate-card lines are immutable, as everywhere else.
- With `--tenant`, config values and overrides are scoped to
  global-plus-that-tenant; without, every scope is exported.
  Rate cards are not tenant-scoped and always travel.

## Diagnostics bundle

```console
linenloop platform diagnostics-bundle --out bundle.json --base .
linenloop platform diagnostics-list
linenloop platform diagnostics-show DIAG-0001
```

A bundle is support evidence built from an allowlist: versions
(Linenloop/schema/export), doctor checks, table counts, platform
state by status, recent error events, audit action counts, and
config keys/scopes. It contains no customer rows, no config
values, no mappings or manifest bodies, no webhook secrets or key
hashes, no file paths, and no actor names in error history. The
assembled document then passes a redactor (secret/PII-shaped keys
and substrings: emails, bearer tokens, credential assignments,
long opaque runs, phone numbers) as a second line of defence, and
reports `redaction_count`. The stored bundle is the redacted
document with its SHA-256, so what was sent can be re-shown
exactly. The command exits 1 when health is not `ok` — the bundle
is still produced; exit 1 reports the finding.

`doctor` also gains platform checks: run counts that add up,
active jobs with a next occurrence, applied change sets without
conflicts, manifest/bundle hash shape (failures), plus
dead-lettered runs, expired locks, partial imports and refused
hook runs (warnings).

# Tenancy and configuration

Tenants are organisations whose data must stay apart. A tenant is a
registry record; existing customers, sites, plants, users, staff and
contracts are assigned to it, and the isolation report flags any
reference that crosses from one tenant's records to another's.

```bash
linenloop --db plant.db --actor sam tenant add --code ACME --name "Acme Linen"
linenloop --db plant.db --actor sam tenant assign --tenant ACME --kind customer --ref HTL-01
linenloop --db plant.db --actor sam tenant assign --tenant ACME --kind site --ref HTL-01/north
linenloop --db plant.db tenant isolation
linenloop --db plant.db tenant unassigned
```

Site references are `CUSTOMER/site` because site codes are unique per
customer. An entity belongs to at most one tenant. Assigning an entity
whose related records belong elsewhere answers with exit `1` and names
the crossings; `--strict` refuses the assignment instead (exit `2`).
Suspending a tenant freezes assignments and tenant-scoped settings;
closing requires the tenant to be empty first.

## Configuration

Settings are declared in code with a type, default and allowed scopes
(`tenant-config keys`). A tenant value wins over the global value,
which wins over the declared default. Every set and unset is recorded
in `tenant-config history` with its actor and reason.

```bash
linenloop --db plant.db tenant-config keys
linenloop --db plant.db --actor sam tenant-config set billing.payment_terms_days --value 45
linenloop --db plant.db --actor sam tenant-config set billing.payment_terms_days --value 14 --tenant ACME --reason "pilot terms"
linenloop --db plant.db tenant-config show billing.payment_terms_days --tenant ACME
linenloop --db plant.db tenant-config diff --tenant ACME
linenloop --db plant.db --actor sam tenant-config unset billing.payment_terms_days --tenant ACME
```

Money settings are entered as decimal amounts and stored as USD cents;
percent settings are basis points (`1400` is 14.00%).

## Feature flags

A flag has a master switch, a rollout percentage and optional per-tenant
pins. Evaluation reports its reason; the rollout bucket is a
deterministic hash of flag, tenant and subject, so raising the
percentage only ever adds subjects.

```bash
linenloop --db plant.db --actor sam tenant-config flag-add --code new-flow --name "New flow"
linenloop --db plant.db --actor sam tenant-config flag-override new-flow --tenant ACME --state on
linenloop --db plant.db tenant-config flag-eval new-flow --tenant ACME
linenloop --db plant.db --actor sam tenant-config flag-update new-flow --enabled --rollout 25
linenloop --db plant.db tenant-config flag-matrix new-flow
```

`flag-eval` exits `1` when the flag is disabled for the subject;
`flag-matrix` exits `1` when any tenant is off.

## Themes

Themes brand a tenant's customer documents: validated `#rrggbb`
colours (text on background must reach 4.5:1 contrast), a font family
from a closed list, and logo/header/footer text. The preview renders
the header and footer in the text and HTML document conventions.

```bash
linenloop --db plant.db --actor sam theme add --code ACME-TH --name Acme --logo-text "Acme Linen" --footer-text "Thank you"
linenloop --db plant.db --actor sam theme assign --tenant ACME --code ACME-TH
linenloop --db plant.db theme preview --tenant ACME
```

## Locale profiles

A locale profile is formatting data: date pattern, grouping and
decimal separators, week start, timezone name (stored, never applied
to stored UTC moments) and time format. UI text remains English and
money remains USD cents.

```bash
linenloop --db plant.db --actor sam locale add --code EU --name Euro --date-pattern DD.MM.YYYY --grouping-separator . --decimal-separator , --week-start mon --timezone-name Europe/Berlin
linenloop --db plant.db --actor sam locale assign --tenant ACME --code EU
linenloop --db plant.db locale preview --tenant ACME
```

The doctor gains tenancy checks: cross-tenant references, orphan
members, unparseable stored config values, and retired themes, locale
profiles or flag overrides still in use. An empty registry is healthy;
tenancy can be adopted gradually.

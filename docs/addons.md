# Addons: plugin marketplace, sandbox governance and API versions

The plugin runtime registers and runs extensions and the HTTP API
serves them; the addons round governs what may be listed,
installed and charged for, and executes no extension code. Money
is entered as decimal amounts and stored as integer USD cents,
risk scores and revenue shares are basis points, versions are
exact semantic versions, and every date a decision depends on is
an explicit flag — nothing reads the clock. Exit 1 is the
negative answer: a rejected review or manifest, exposure found,
an overview that is not ready. Exit 2 is unusable input.

## Marketplace listings and pricing

A listing is the catalogue entry: publisher, category
(`reporting`, `scheduling`, `billing`, `inventory`, `quality`,
`integration`, `automation`, `compliance`), trust tier
(`community`, `verified`, `partner`) and pricing. The pricing
shape constrains the numbers exactly: `free` means zero cents
and no period, `one_off` a positive price and no period,
`subscription` a positive price over a stated number of months.
The publisher revenue share is basis points, copied onto each
settlement when it is prepared. Listings move `draft`,
`published`, `suspended`, `retired`. Publishing demands an
approved version behind an approved manifest; retiring refuses
while enabled installations remain. A published listing cannot
be repriced under its tenants.

```bash
linenloop --actor sam addons listing-add --code ADD-ROUTE \
  --title "Route optimiser" --publisher PUB-ACME \
  --category scheduling --tier verified \
  --pricing-model subscription --price 49.00 \
  --period-months 12 --publisher-bps 7000
linenloop addons listing-list --status published
linenloop addons listing-show ADD-ROUTE
```

## Versions and compatibility

Each listing version is an exact `MAJOR.MINOR.PATCH` semantic
version with a changelog and an inclusive compatibility range
against platform API versions (`--api-min`, `--api-max`).
Ordering is integer-tuple ordering, so 1.10.0 sorts above
1.2.9. A version at or below an approved one is refused; a
breaking version (major step, or minor step before 1.0) must say
"breaking" in its changelog. Versions mirror their review
outcome: `draft`, `in_review`, `approved`, `rejected`,
`suspended`.

```bash
linenloop --actor sam addons version-add --code ADD-ROUTE-V1 \
  --listing ADD-ROUTE --semver 1.2.0 \
  --changelog "Nightly route optimisation." \
  --api-min 2.0 --api-max 2.1
linenloop addons version-list --listing ADD-ROUTE
linenloop addons compat-matrix
```

The compatibility matrix reports every approved or suspended
version against every registered API version: covered or not,
installable or not, with the API lifecycle beside each cell.

## Sandbox permission manifests

Every version declares exactly what it needs before it may
install: capabilities from a closed allowlist (`read_reports`,
`custom_fields`, `notifications`, `scheduled_jobs`, `webhooks`,
`file_export`, `billing_hooks`, `external_sync`, `bulk_import`,
`raw_queries`), read or write data scopes per entity kind
(`customers`, `contracts`, `orders`, `inventory`, `invoices`,
`staff`, `sites`, `audit`), and network egress with a declared
host count. Nothing is implied: write is not granted by read,
and a capability the allowlist does not name cannot be declared.

Each declaration carries a risk weight in basis points and the
manifest score is their exact sum. Policy ceilings per tier cap
the score, the capability count, the write-scope count and
whether egress is allowed at all: community 2500 bps, no egress,
one write scope; verified 5500 bps; partner 8500 bps. The
ceiling is checked as each permission is added and again at
approval, which is a second-person act. Permissions freeze once
decided; changing the ask means a new version.

```bash
linenloop --actor sam addons manifest-declare --code MAN-1 \
  --version ADD-ROUTE-V1 --network-egress --egress-host-count 2
linenloop --actor sam addons manifest-capability \
  --manifest MAN-1 --capability webhooks
linenloop --actor sam addons manifest-scope --manifest MAN-1 \
  --entity-kind orders --access write
linenloop --actor jo addons manifest-decide MAN-1 \
  --decision approved --on 2027-01-20
linenloop addons manifest-show MAN-1
linenloop addons report-risk --min-risk-bps 4000
```

## The review pipeline

A version enters review by submission, is taken up by a reviewer
who is not the submitter, and is judged against eight criteria
with evidence: `security`, `privacy`, `sandbox`,
`compatibility`, `documentation`, `support`, `pricing_clarity`,
`accessibility`. The first four are mandatory and must pass;
none may be left unjudged, and any failure blocks approval.
Approval is second-person against the submitter and demands an
approved manifest. Rejection needs a note. An approved version
can later be suspended, which stops new installations and
upgrades onto it; it returns only through a fresh review.

```bash
linenloop --actor sam addons review-submit --code REV-1 \
  --version ADD-ROUTE-V1 --on 2027-02-01
linenloop --actor jo addons review-start REV-1
linenloop --actor jo addons review-check REV-1 \
  --criterion security --verdict pass \
  --evidence "pen test 2027-01" --on 2027-02-03
linenloop --actor jo addons review-decide REV-1 \
  --decision approved --on 2027-02-05
linenloop --actor sam addons listing-status ADD-ROUTE \
  --status published
```

## Installations

An installation pins a tenant and site to an exact version,
running against a named API version. Installing checks the whole
chain: listing published, version approved, manifest approved,
API inside the declared range and not sunset. One installation
per tenant, site and listing. Upgrades and downgrades move the
pin under semver rules: a downgrade across a breaking line is
refused, an upgrade across one needs `--acknowledge-breaking`,
recorded in the audit trail. Uninstall refuses while metering
is open.

```bash
linenloop --actor sam addons install-add --code INS-1 \
  --version ADD-ROUTE-V1 --api API-21 \
  --tenant TEN-HOSP --site north --on 2027-02-10 --seats 5
linenloop addons install-list --status enabled
linenloop --actor sam addons install-version INS-1 \
  --version ADD-ROUTE-V2 --on 2027-03-10
linenloop --actor sam addons install-move INS-1 --status disabled
```

## The API version registry

API versions are exact `MAJOR.MINOR` pairs moving `preview`,
`stable`, `deprecated`, `sunset`, in order and without skipping.
Deprecation is a dated act carrying a notice and a sunset date
at least the version's minimum notice days ahead (180 by
default); the sunset move refuses before that date and while
enabled installations still pin the version. Every API change is
classified by its kind: `added` is additive, `changed` and
`removed` are breaking, `deprecated` is non-breaking with the
break deferred. Breaking changes belong in preview versions and
need a migration note.

```bash
linenloop --actor sam addons api-add --code API-30 \
  --version 3.0 --released-on 2027-01-01
linenloop --actor sam addons change-add --code CHG-1 \
  --api API-30 --kind removed --surface "GET /v2/routes" \
  --summary "Route listing removed." --recorded-on 2027-01-15 \
  --migration-note "Use GET /v3/routes."
linenloop --actor sam addons api-move API-20 \
  --status deprecated --on 2027-01-01 \
  --sunset-on 2027-06-30 --notice "Move to 2.1."
linenloop addons api-list
linenloop addons change-list --classification breaking
```

## Metering and revenue share

Each installation meters by period: calls counted exactly,
included calls, and the cent price of each call beyond the
allowance. Overage is calls minus included, priced by exact
integer multiplication. Periods may not overlap, closed periods
are immutable, and closing needs a date at or after the period
end. A settlement covers one listing for one period: gross,
refunds, net, and the publisher/platform split in basis points
rounded once so the two shares always sum to the net exactly.
Approval is second-person; payment follows approval and the
period end.

```bash
linenloop --actor sam addons usage-record --code USE-1 \
  --installation INS-1 --period-start 2027-03-01 \
  --period-end 2027-03-31 --calls 12500 \
  --included-calls 10000 --unit-price 0.02
linenloop --actor sam addons usage-close USE-1 --on 2027-04-01
linenloop --actor sam addons revenue-prepare --code SET-1 \
  --listing ADD-ROUTE --period-start 2027-03-01 \
  --period-end 2027-03-31 --gross 1000.00 --refunds 10.00
linenloop --actor jo addons revenue-approve SET-1 --on 2027-04-02
linenloop --actor sam addons revenue-pay SET-1 --on 2027-04-05
```

## Reports and readiness

`report-marketplace` groups listings, installs and paid revenue
by category or tier. `report-risk` lists approved manifests by
score against their ceiling, headroom included.
`report-exposure` names enabled installations pinned to
suspended versions or deprecated and sunset APIs, exiting 1
when any exist. `overview` is the readiness digest: it is not
ready when tenants are exposed on suspended versions or sunset
APIs, a sunset is overdue with installs pinned, or approved
settlements are unpaid.

```bash
linenloop addons report-marketplace --group-by tier
linenloop addons report-exposure
linenloop addons overview --as-of 2027-04-10
```

# Franchise & network

Franchisees are royalty-bearing operators of plants and territories —
distinct from tenants, which group data that must stay apart. An
agreement binds a franchisee to a term, a royalty and marketing rate
(basis points) on a named revenue base, a monthly minimum royalty,
and notice/cure/transfer terms. Territory grants reference existing
territories, plant assignments existing plants; this area adds who
may operate them under franchise, and what they owe.

All money is USD integer cents (decimal strings at the CLI, parsed
exactly), rates are integer basis points, and every figure a command
needs is explicit: there are no default rates, fees, dates or
participants anywhere in the group.

## Parties and agreements

```bash
linenloop franchise franchisee-add --code FR-1 --name Riverside \
  --legal-name "Riverside Laundry Ltd" --entity-kind company
linenloop franchise franchisee-status FR-1 --status active
linenloop franchise agreement-add --code AGR-1 --franchisee FR-1 \
  --starts-on 2027-01-01 --ends-on 2029-12-31 --royalty-bps 600 \
  --marketing-bps 200 --minimum-royalty 500.00 \
  --revenue-base net_of_tax_refunds --initial-fee 1000.00 \
  --renewal-term-months 36 --notice-days 90 --cure-days 30 \
  --transfer-fee-bps 200
linenloop franchise agreement-activate AGR-1 --signed-on 2026-12-15
```

Activation needs an active franchisee and a signature date on or
before the term start. `agreement-status` suspends, resumes or
expires (expiry only once the term has actually run out).
`agreement-renew CODE --new-code AGR-2 --on DATE` drafts the renewal
term starting the day after expiry, inside the notice window, with
no arrears and no overdue major/critical findings; terms carry
forward unless `--royalty-bps`, `--marketing-bps` or
`--minimum-royalty` override them. Activating the renewal
supersedes the old agreement.

`agreement-terminate` takes `--kind for_cause|without_cause|mutual`.
Without cause needs the contracted notice between notice and
effective dates; for cause needs an overdue major/critical finding
or arrears on record at the notice date; mutual needs the stated
reason. Grants and assignments running past the effective date end
on it, in the same transaction.

## Territory grants and plant assignments

```bash
linenloop franchise grant-add --code GR-1 --agreement AGR-1 \
  --territory TER-1 --exclusivity exclusive \
  --starts-on 2027-01-01 --ends-on 2029-12-31
linenloop franchise plant-assign --code AS-1 --agreement AGR-1 \
  --plant PL-1 --starts-on 2027-01-01 --ends-on 2029-12-31
```

An exclusive grant conflicts with any overlapping grant of the same
territory to another agreement; shared grants coexist; one agreement
cannot hold the same territory twice at once. A plant has at most
one franchise operator at a time. Dates must sit inside the
agreement term. `grant-conflict-check` dry-runs a proposed grant
(exit 1 listing conflicts). Ending a grant or assignment
(`grant-end`, `plant-unassign`) frees the future without rewriting
the past: overlap is judged on effective ends.

## Royalty statements and the marketing fund

A statement is one calendar month. The franchisee declares gross
revenue and its tax, refund and discount components, with a source
reference; the agreement's revenue base decides what comes off:

| base | definition |
| --- | --- |
| `gross` | gross |
| `net_of_tax` | gross − tax collected |
| `net_of_tax_refunds` | gross − tax − refunds |
| `net_of_all` | gross − tax − refunds − discounts |

```bash
linenloop franchise statement-add --code ST-2027-01 --agreement AGR-1 \
  --period-start 2027-01-01 --period-end 2027-01-31 \
  --gross 10000.00 --tax 800.00 --refunds 200.00 --discounts 100.00 \
  --source-ref POS-2027-01
linenloop franchise statement-issue ST-2027-01 \
  --issued-on 2027-02-05 --due-on 2027-02-20
```

Royalty due is the greater of the rate amount on the base and the
monthly minimum prorated by covered days (a mid-month term start
pays a stated fraction of the minimum). Marketing due is the
marketing rate on the same base. Rounding is half away from zero,
once, at the final division. Issuing posts the marketing
contribution to the fund ledger; `statement-void` reverses it, but
only while the statement is unpaid and the fund has not spent the
contribution. One live statement per agreement per month.

`marketing-balance --as-of DATE` reports contributions, spend,
adjustments, balance and the contributions expected from issued
statements. `marketing-spend` cannot overdraw the balance on its
date; `marketing-adjust` is a signed correction that cannot take
the fund negative.

## Payments and arrears

```bash
linenloop franchise payment-add --code PAY-1 --target-kind statement \
  --target ST-2027-01 --amount 720.00 --paid-on 2027-02-18 \
  --method bank_transfer --reference REF-1
linenloop franchise arrears --as-of 2027-03-01
```

Payments target a statement or a shared-service allocation
(`--target-kind allocation`), may be partial, and never overpay —
there are no invented credit balances. `arrears` lists issued,
unpaid, past-due statements and allocations at the as-of date and
exits 1 when any exist.

## Shared services

Central laundry, IT and insurance pools are recharged by a stated
allocation key: `equal`, `declared_units` (participants carry
units), `revenue_base` (base actually reported in the pool period),
`plant_count` or `territory_count` (operated in the period).
Participants are named explicitly; a participant whose derived
weight is zero refuses the allocation by name. Shares use
cumulative rounding and sum to the pool total to the cent.

```bash
linenloop franchise pool-add --code POOL-1 --name Insurance \
  --kind insurance --period-start 2027-01-01 --period-end 2027-01-31 \
  --total 2370.00 --allocation-key revenue_base
linenloop franchise pool-allocate POOL-1 \
  --participants AGR-1,AGR-2,AGR-3,AGR-4
linenloop franchise pool-issue POOL-1 --issued-on 2027-02-10 \
  --due-on 2027-02-25
```

Declared units look like `--participants AGR-1=10,AGR-2=20`.
Issued allocations are payable via `payment-add`; a pool is `paid`
when every allocation settles, and cannot be voided after payment.

## Benchmarking

```bash
linenloop franchise benchmark-network --metric revenue_base \
  --period-start 2027-01-01 --period-end 2027-01-31
linenloop franchise benchmark-for --agreement AGR-1 \
  --metric effective_rate_bps \
  --period-start 2027-01-01 --period-end 2027-01-31
```

Metrics: `revenue_base`, `royalty_due`, `total_due`,
`effective_rate_bps` (royalty due over base reported — where the
minimum royalty bites, small plants show a higher effective rate)
and `audit_score_bps` (latest completed audit in the period). Only
agreements with data in the period participate — missing is not
zero — and fewer than four participants refuse, because quartiles
of three plants identify them. The network view is anonymised
(rank, value, percentile, quartile band; no codes or names); the
per-agreement view names only that agreement. Quartiles are
nearest-rank, so every figure is a value some plant reported.

## Audits and cure periods

```bash
linenloop franchise audit-add --code AUD-1 --agreement AGR-1 \
  --kind compliance --scheduled-on 2027-03-01 --auditor inspector
linenloop franchise audit-status AUD-1 --status completed \
  --on 2027-03-05 --score-bps 7500 --outcome conditional
linenloop franchise finding-add --code F-1 --audit AUD-1 \
  --severity critical --description "no hot water" \
  --raised-on 2027-03-05 --cure-days 14
linenloop franchise findings-overdue --as-of 2027-03-25
linenloop franchise finding-cure F-1 --cured-on 2027-03-26 \
  --evidence-ref PHOTO-1
```

Outcome must match the score band (pass ≥ 8000, conditional
6000–7999, fail below). Findings carry an explicit cure period;
overdue is derived at the as-of date (`findings-overdue` exits 1),
cures cite evidence and record lateness, and critical findings
cannot be waived. Overdue major/critical findings block renewal
and transfer approval and ground for-cause termination.

## Transfers

```bash
linenloop franchise transfer-add --code TR-1 --agreement AGR-1 \
  --to-franchisee FR-2 --proposed-on 2028-01-01 \
  --effective-on 2028-03-01 --price 50000.00
linenloop franchise transfer-status TR-1 --status submitted
linenloop franchise transfer-decide TR-1 --decision approved \
  --on 2028-01-10
linenloop franchise transfer-complete TR-1 --on 2028-03-01
```

The transfer fee is the agreement's contracted rate on the stated
price, computed at proposal. Approval needs the incoming franchisee
active, no arrears at the effective date, no open critical
findings and no competing live transfer; rejection needs a reason.
Completion moves the agreement — grants, assignments and statement
history stay with it.

## Opening pipeline

```bash
linenloop franchise opening-add --code OP-1 --franchisee FR-1 \
  --site-name Riverside --target-open-on 2027-06-01 \
  --agreement AGR-1 --territory TER-1 --plant PL-1
linenloop franchise opening-checklist OP-1 --as-of 2027-03-01
linenloop franchise opening-item OP-1 --item site_lease \
  --status done --on 2027-02-20 --evidence-ref DOC-LEASE
linenloop franchise opening-advance OP-1 --stage site_review \
  --on 2027-02-01
```

Stages run prospect → site_review → site_approved → buildout →
training → ready → launched (or abandoned, with a reason), one step
at a time. The fixed ten-item checklist gates them: site items
before site approval, buildout before training, training before
ready, everything before launch. Launch also needs an active
agreement belonging to the franchisee and a plant assignment
covering the launch date. Permits, insurance and brand inspection
cannot be waived; other waivers need a reason, completions need
evidence. `opening-checklist` exits 1 when required items are
overdue at the as-of date.

`network-summary --as-of DATE` rolls the network up: franchisees
and agreements by status, live grants/assignments, arrears,
marketing fund balance, overdue findings, opening pipeline and
agreements expiring within 180 days (with renewal state). It exits
1 when arrears or overdue critical findings exist.

# Treasury, FX preparation, settlements, dunning and revenue

Finance II sits on top of the existing ledger. The rules that govern
all of it:

- **USD integer cents remain the ledger base.** Nothing here changes
  what an invoice owes, what a payment settled, or what a journal
  posted. Foreign amounts are preparation and presentation.
- **Exact arithmetic, one rounding rule.** Conversions and fees use
  rational arithmetic rounded half-up (away from zero) exactly once.
  Splits use cumulative rounding so shares sum to the total.
- **No silent defaults.** Opening balances, overdraft limits, fee
  expectations, grace days and as-of dates are stated explicitly or
  the command refuses. A missing FX rate is an error, never par.
- **Floats are not money.** Amounts enter as decimal strings;
  fractional cents (or fractional foreign minor units) are refused,
  and a JSON number in a settlement file is a row error.

Exit codes follow the house contract: `0` answered, `1` a negative
or partial answer (below minimum, below reserve, partial import,
open exceptions, broken promises, stale snapshots), `2` unusable
input.

## Bank accounts and cash position

Only the last four characters of an account number are stored --
enough to match a statement, never a credential.

```bash
linenloop --actor sam treasury bank-add --code OPS --name Operating \
  --bank "Example Bank" --tail 1234 --kind checking --currency USD \
  --opening 10000.00 --overdraft 500.00 --minimum 2000.00 \
  --opened-on 2027-01-01
linenloop --actor sam treasury bank-movement --account OPS \
  --kind receipt --amount 250.00 --value-on 2027-01-10 --reference INV-9
linenloop treasury cash-position --as-of 2027-01-31
```

Balances are derived (opening plus signed movements valued on or
before the date), so a back-dated movement restates history exactly.
Movement kinds carry the sign (`receipt`, `interest`, `refund` in;
`payment`, `fee`, `tax` out; `adjustment` signed as entered). A
movement that would breach the overdraft floor -- on its value date
or at the latest balance -- is refused. Frozen accounts refuse
movements; closing requires a zero balance and no pending transfers.
`cash-position` totals are kept apart by currency and exit 1 when an
account is below its stated minimum.

Internal transfers are pending, then executed as a movement pair in
one transaction, or cancelled; an executed transfer reverses with a
mirror pair, never by deleting history. Transfers are
same-currency only: a transfer does not convert currency.

```bash
linenloop --actor sam treasury transfer-create --code TR-1 \
  --from-account OPS --to-account SAVE --amount 3000.00 \
  --value-on 2027-02-01 --reference sweep
linenloop --actor sam treasury transfer-execute TR-1 --on 2027-02-01
```

`liquidity` runs the existing receivables/payables cash-flow
forecast opened from the real USD cash position (not a typed
figure), against a stated reserve. Weeks closing below the reserve
are named and exit 1; non-USD balances and pending transfers are
reported beside the forecast, not folded in at an invented rate.

## Currencies and FX preparation

Register each currency with its minor-unit exponent (0, 2 and 3 are
all real). Rates are foreign units per 1 USD, effective-dated, with
a named source; a second rate for the same day is a conflict --
corrections take a new effective date.

```bash
linenloop --actor sam treasury currency-add --code EUR --name Euro \
  --minor-exponent 2
linenloop --actor sam treasury fx-rate-add --currency EUR \
  --effective-on 2027-02-01 --rate 0.92 --source "treasury desk"
linenloop treasury fx-convert --currency EUR --amount 18.50 --on 2027-02-15
linenloop treasury fx-stale --as-of 2027-03-01 --max-age-days 30
```

Assigning a currency to an invoice derives its foreign subtotal,
tax, total and balance at the rate in force on the stated date and
stores the snapshot with the exact rate fraction. The foreign total
and tax convert from their USD amounts; the subtotal is total less
tax, so the identity holds exactly in the foreign currency. The
snapshot is immutable, and payments after assignment make it stale
-- shown as such, exit 1 -- rather than quietly recomputed.

```bash
linenloop --actor sam treasury invoice-fx-assign --invoice INV-1 \
  --currency EUR --as-of 2027-02-01
linenloop treasury fx-revalue --as-of 2027-03-15
```

`fx-revalue` converts open foreign balances back at current rates
and reports the unrealised gain or loss per invoice and currency.
It is a report, not a journal: the USD ledger does not move.

## Gateway settlement reconciliation

Register the gateway with its contracted fee (basis points) and the
tolerance a fee may vary by. Settlement files are CSV (exact header
below) or JSON (a list of row objects, amounts as strings), read
bounded and confined to `--base`; a path escaping the base, a wrong
header, or re-importing the same file (by SHA-256) for a gateway is
refused whole. Rows that fail validation -- gross less fee is not
net, fractional cents, duplicate settlement reference -- become
exceptions naming their row; the batch is partial and exits 1.

```csv
settlement_ref,payment_ref,invoice_code,gross,fee,net,currency,settled_on
S-1,gw-ref-1,INV-1,18.50,0.54,17.96,USD,2027-02-12
```

```bash
linenloop --actor sam treasury gateway-add --code GW-1 \
  --name Gateway --fee-bps 290 --fee-tolerance 0.00
linenloop --actor sam treasury settlement-import --code SET-1 \
  --gateway GW-1 settlements.csv --base ./inbox
linenloop --actor sam treasury settlement-match SET-1
linenloop treasury settlement-exceptions SET-1
```

Matching is exact or it is an exception: the payment reference must
name exactly one customer payment, gross must equal the payment to
the cent, currency must be USD, settlement must not predate the
payment, a named invoice must be one the payment allocated to, the
fee must be the contracted fee within tolerance, and no payment
settles twice. Unknown or ambiguous references, amount drift and
fee variance are named exceptions for a human.
`settlement-manual-match` lets an operator choose which payment an
ambiguous line settles, with a reason -- the exactness checks still
run. Exceptions close as resolved or waived with the reason kept;
waiving records the decision, it does not rewrite the line.

## Dunning policies and promises to pay

A policy is a declared ladder: `DAYS:ACTION:WAIT[:FEE_CENTS]` steps
with strictly increasing thresholds and non-decreasing actions
(`reminder`, `second_notice`, `final_notice`, `hold`,
`collections`). Preview before running; the preview and the run
share one selection, so they cannot disagree.

```bash
linenloop --actor sam treasury dunning-policy-add --code STD \
  --name "Standard ladder" \
  --steps "1:reminder:7,8:second_notice:14:250,22:final_notice:7:500"
linenloop treasury dunning-preview --policy STD --as-of 2027-03-10
linenloop --actor sam treasury dunning-run --code RUN-1 \
  --policy STD --as-of 2027-03-10
```

A run records items created and invoices skipped with reasons
(below first step, active promise, already escalated). Each item
also writes the legacy dunning event, so the fixed ladder and
invoice history stay consistent. Step fees are recorded on the
item; they are not charged to the invoice by the run.

A promise to pay snapshots the invoice balance; it is kept when the
balance falls by at least the promised amount, broken when the
promised date plus stated grace passes without that fall. An active
promise suppresses dunning for its invoice. A broken promise
forces at least one step of escalation on the next run, and a new
promise after a broken one needs an explicit `--override-reason`.

```bash
linenloop --actor sam treasury promise-add --code PR-1 \
  --invoice INV-1 --amount 18.50 --promised-on 2027-03-17 \
  --grace-days 0 --channel phone
linenloop --actor sam treasury promise-evaluate --as-of 2027-03-18
```

## Revenue recognition

A schedule spreads deferred revenue over calendar months, by
service days (`straight_line_days`) or equally
(`straight_line_months`), cumulative-rounded so lines sum to the
total to the cent. A schedule linked to an invoice may not defer
more than the invoice total across all its schedules.

```bash
linenloop --actor sam treasury revenue-schedule-add --code REV-1 \
  --description "Annual service" --total 100.00 \
  --starts-on 2027-01-15 --ends-on 2027-03-14 \
  --method straight_line_days
linenloop --actor sam treasury revenue-activate REV-1
linenloop --actor sam treasury revenue-recognize REV-1 --as-of 2027-02-15
linenloop treasury revenue-deferred --as-of 2027-02-15
linenloop treasury revenue-waterfall --as-of 2027-02-15 --months 3
```

Recognition takes whole ended periods only, in order, refusing
closed accounting periods. Each entry carries the deferred balance
before and after it; the chain reconciles to exactly zero at
completion. Reversal is latest-entry-first and reopens the line;
the reversed entry stays on record. `revenue-deferred` checks
recognised plus deferred equals each schedule total and exits 1
naming any schedule that does not reconcile. The waterfall shows
when pending revenue lands and names overdue pending lines instead
of spreading them forward.

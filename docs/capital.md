# Capital: credit insurance, factoring, covenants, investor pack

The `capital` command group answers the questions a lender or
investor asks. Finance I kept the books and finance II moved money
across borders and gateways; this round records the cover behind
the receivables, the price of selling them to a factor, the ratio
promises written into borrowing facilities, and a period pack
whose numbers reconcile to source.

Money is integer USD cents; every rate and ratio is basis points
(9000 bps is 90%, a 35000 bps leverage threshold is 3.50x). Money
flags are named in cents (`--limit-cents`) so every figure is
reproducible to the cent from the command line. Customer and
invoice references are coded strings validated in the domain, not
foreign keys: these tables stay self-contained, the way an
external report would. Exit 1 is the negative answer — an
exposure not fully covered, a settlement leaving a repayment or
a factor loss, a covenant breach, an overview with an unwaived
breach. Dates decisions depend on are explicit flags; nothing
reads the clock. Mutations need `--actor` (or `LINENLOOP_ACTOR`),
and claim approval, batch settlement and waiver decisions are
second-person: the originator can never decide their own item.

## Credit insurance: policies, insured limits, claims

A policy states the insurer's promise in numbers: an indemnity
share, a per-claim excess the house absorbs first, and an
aggregate limit across the term. An insured limit is the approved
ceiling for one customer under one policy; only one live limit
per customer per policy may stand, and it must sit inside the
policy term. `cover-check` answers the pre-shipment question from
the best single live limit — policies are never summed, because
two 60% policies do not make 120% cover.

```bash
linenloop --actor sam capital policy-add --code POL-1 \
  --name "Trade credit 2027" --insurer "Northgate Insurance" \
  --starts-on 2027-01-01 --ends-on 2027-12-31 \
  --indemnity-bps 9000 --aggregate-limit-cents 5000000 \
  --excess-cents 10000 --premium-cents 240000
linenloop --actor sam capital policy-status POL-1 --status active
linenloop --actor sam capital limit-add --code LIM-1 --policy POL-1 \
  --customer HTL-01 --limit-cents 1000000 \
  --approved-on 2027-01-01 --expires-on 2027-12-31
linenloop capital cover-check --customer HTL-01 \
  --amount-cents 400000 --on 2027-02-01   # exit 1: 351000 covered
```

A claim attaches to the customer's live limit on the filing date
and snapshots the excess. Eligible loss is the loss capped at the
insured limit less the excess; covered is the indemnity share of
eligible, rounded once. Claims move
`notified -> assessed -> approved -> paid -> closed`; approval
refuses to breach the policy aggregate. Recovery after payment
splits between insurer and house by the indemnity share of the
*cumulative* recovery, capped at what the insurer paid, so
instalments cannot drift a cent from the whole.

```bash
linenloop --actor sam capital claim-file --code CLM-1 \
  --customer HTL-01 --invoice INV-900 --loss-cents 400000 \
  --filed-on 2027-02-01
linenloop --actor sam capital claim-assess CLM-1 --on 2027-02-05
linenloop --actor jo capital claim-decide CLM-1 \
  --decision approved --on 2027-02-06
linenloop --actor sam capital claim-pay CLM-1 \
  --paid-cents 351000 --on 2027-02-10
linenloop --actor sam capital claim-recovery CLM-1 \
  --amount-cents 100000 --on 2027-03-01
linenloop --actor sam capital claim-close CLM-1 --on 2027-03-20
```

## Factoring preparation and settlement

A batch bundles receivables offered to a factor at an advance
rate and a fee, both basis points of gross face value; advance
plus fee may not exceed 10000 bps, or the reserve could never
cover the fee. An invoice sits in only one live batch — the same
receivable cannot be sold twice. Funding fixes the economics:
advance and fee are each rounded once on the gross, then
apportioned across lines by face value with largest remainder,
so line advances and fees sum to the batch totals exactly. A
line's reserve is its face less its advance.

```bash
linenloop --actor sam capital batch-add --code FB-1 \
  --factor "Meridian Factors" --recourse recourse \
  --advance-bps 8000 --fee-bps 150
linenloop --actor sam capital batch-line-add --batch FB-1 \
  --invoice INV-A --customer HTL-01 --face-cents 100001 \
  --due-on 2027-04-01
linenloop --actor sam capital batch-fund FB-1 --on 2027-03-01
linenloop --actor sam capital batch-collect --batch FB-1 \
  --invoice INV-A --amount-cents 100001 --on 2027-03-15
linenloop --actor jo capital batch-settle FB-1 --on 2027-04-02
```

Settlement reconciles collections against advance plus fee.
Collections beyond that are released to the house; under
recourse a shortfall is repaid by the house, under non-recourse
the factor absorbs it as its loss. The identities
`collected = advance + fee + release - repayment` (recourse) and
`collected + factor_loss = advance + fee + release`
(non-recourse) hold to the cent, release and repayment are never
both non-zero, and settlement is second-person against whoever
funded the batch. A settled batch frees its invoices.

## Facilities, covenants, tests and waivers

A facility is a committed limit with a drawn balance that moves
only through audited `facility-move` draws and repayments, never
past the limit and never below zero; it cannot be cancelled
while drawn. A covenant is one ratio promise on a facility —
leverage at most 35000 bps, interest cover at least 30000 bps —
with a `min` or `max` comparator, so every metric shares one
unit and one test shape.

```bash
linenloop --actor sam capital facility-add --code FAC-1 \
  --name "Revolving credit" --lender "Meridian Bank" \
  --kind revolving --limit-cents 20000000 \
  --starts-on 2027-01-01 --matures-on 2029-12-31 --margin-bps 275
linenloop --actor sam capital facility-move FAC-1 --kind activate
linenloop --actor sam capital facility-move FAC-1 --kind draw \
  --amount-cents 7000000 --on 2027-01-15
linenloop --actor sam capital covenant-add --code COV-LEV \
  --facility FAC-1 --name Leverage --metric leverage \
  --comparator max --threshold-bps 35000
linenloop --actor sam capital covenant-test --code TST-1 \
  --covenant COV-LEV --period-end 2027-03-31 \
  --numerator-cents 7000000 --denominator-cents 2000000 \
  --tested-on 2027-04-10
```

A test records both money inputs behind the ratio and derives
the ratio in basis points with one rounding; headroom is signed
in the direction of safety (positive passes, negative breaches
by that many basis points), and the threshold is snapshotted so
redefining a covenant never rewrites history. One test per
covenant per period end. A breach may be waived by a second
person against the requester; the test keeps its `fail` result
and gains a `waived` status, because a waived breach is still a
breach that happened.

```bash
linenloop --actor sam capital waiver-request --code WAV-1 \
  --test TST-2 --reason "seasonal leverage" \
  --requested-on 2027-07-15 --expires-on 2027-12-31
linenloop --actor jo capital waiver-decide WAV-1 \
  --decision approved --on 2027-07-20
linenloop capital test-list --result fail
linenloop capital covenant-list --facility FAC-1
```

## Investor reporting pack

A pack is built from revenue and receivable lines and finalising
derives every headline from those lines or the capital tables —
never from a typed-in total. Revenue and receivables are line
sums; the five ageing buckets (current, 1–30, 31–60, 61–90, 90+
days overdue at the as-of date) partition the receivables and
sum back to the total; per-customer concentration shares are
largest-remainder apportioned to sum to exactly 10000 bps;
covenant pass/fail/waived counts read tests whose period ends
inside the pack period; insured limits read live cover at the
as-of date; claims paid and factored gross read their tables for
the period. A finalised pack is frozen; a correction is a new
pack.

```bash
linenloop --actor sam capital pack-create --code PACK-Q1 \
  --name "Q1 investor pack" --period-start 2027-01-01 \
  --period-end 2027-03-31 --as-of 2027-03-31
linenloop --actor sam capital pack-line-add --pack PACK-Q1 \
  --kind revenue --customer HTL-01 --invoice REV-1 \
  --amount-cents 900000
linenloop --actor sam capital pack-line-add --pack PACK-Q1 \
  --kind receivable --customer HTL-01 --invoice INV-A \
  --amount-cents 300000 --due-on 2027-04-15
linenloop --actor sam capital pack-finalise PACK-Q1 --on 2027-04-05
linenloop --json capital pack-show PACK-Q1
linenloop capital overview --as-of 2027-04-15
```

`overview` is the readiness digest: live cover, open claims,
funded factoring, facility utilisation, and the numbers that
decide readiness — unwaived covenant breaches and draft packs
never finalised. The doctor (`health`/`doctor`) checks the
round's invariants: claim amounts against cap/excess/indemnity,
recovery splits, policy aggregates, batch apportionment and the
settlement identity, drawn balances, test arithmetic, waiver
consistency and pack reconciliation.

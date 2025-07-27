# Dynamic pricing and capacity auctions

The `market` command group prices peak capacity instead of
pretending every piece-day is worth the same. It builds on the
records the plant already keeps: rate cards and contract overrides
still resolve the base rental price, tender buildups still cost a
bid, elasticity still estimates demand response. What this round
adds is effective-dated multiplier rules with guardrails over that
base price, a uniform-price auction that allocates scarce peak
slots at one clearing price, and a contract-portfolio snapshot
whose margin and capacity shares reconcile exactly.

Money is integer USD cents; multipliers, margins and utilisation
are basis points (12500 bps is 1.25x). Money flags are named in
cents (`--reserve-cents`) so a price is reproducible to the cent
from the command line. Nothing here charges a customer: a
simulation records the price that was shown, and a settlement
records what the clearing price obliges, for invoicing elsewhere.

## Pricing rules and demand signals

A rule scopes to any combination of plant, customer, contract and
item — an empty scope is the house rule — and states, for one
trigger (`demand`, `peak`, `offpeak`, `lead_time`) and one
utilisation band, the multiplier to apply to the base price.
Guardrails bound the result: a floor and cap in basis points of
the base, optionally tightened by absolute `--min-cents` /
`--max-cents`. The multiplier must sit inside its own guardrails;
a rule that would always clamp is refused at creation. Two live
rules with the identical scope and trigger may not overlap in
effective dates.

```bash
linenloop --actor sam market rule-add --code PEAK-1 \
  --name "Peak demand premium" --trigger peak \
  --min-utilisation-bps 8500 --max-utilisation-bps 30000 \
  --multiplier-bps 12500 --floor-bps 10000 --cap-bps 14000 \
  --effective-from 2027-06-01 --plant NORTH
linenloop --actor sam market rule-activate PEAK-1
linenloop market rule-list --status active
```

A demand signal records one plant-day's capacity and demanded
pieces; utilisation is derived, never entered, so it cannot
disagree with its inputs.

```bash
linenloop --actor sam market demand-record --code DEM-0601 \
  --plant NORTH --on 2027-06-01 --capacity-pieces 10000 \
  --demanded-pieces 9200
linenloop market demand-list --plant NORTH
```

## Quotes and simulations

`price-quote` resolves the base price (contract override, then
rate-card tier, then catalogue), picks the most specific active
rule whose band contains the day's utilisation — supplied with
`--utilisation-bps` or read from the demand signal for the
contract's plant — and applies its multiplier, clamped into the
guardrails. The clamp is named (`clamp_kind`), and a clamped quote
exits 1. With `--strict`, a clamp refuses instead: a guardrail
breach is an error, not a silent reprice. With no rule in force
the base price stands.

`price-simulate` records the quote — base, source, multiplier,
raw and final price — so the price that was shown can be audited
after the rule retires.

```bash
linenloop market price-quote --contract C-1 --item SHT-Q \
  --on 2027-06-01 --quantity 100
linenloop --actor sam market price-simulate --code SIM-1 \
  --contract C-1 --item SHT-Q --on 2027-06-01 --quantity 100
linenloop market simulation-list --contract C-1
```

## Capacity auctions

A lot is one plant's capacity for one slot date and window,
offered at a reserve price per piece, with an optional settlement
fee in basis points. Lots move `draft -> open -> cleared ->
settled`; cancelling a draft or open lot rejects its live bids.

A bid names a customer, a quantity and the most it will pay per
piece. Bids below the reserve refuse at placement, a single bid
may not exceed the lot's whole capacity, and one live bid per
customer per lot keeps allocation unambiguous — withdraw and
rebid to change your mind.

```bash
linenloop --actor sam market lot-add --code LOT-0601 \
  --plant NORTH --slot-date 2027-06-01 --window-start 06:00 \
  --window-end 14:00 --capacity-pieces 5000 --reserve-cents 210 \
  --fee-bps 250
linenloop --actor sam market lot-open LOT-0601 --on 2027-05-20
linenloop --actor sam market bid-place --code BID-1 \
  --lot LOT-0601 --customer HTL-01 --quantity-pieces 3000 \
  --max-price-cents 260 --submitted-on 2027-05-21
linenloop market bid-list --lot LOT-0601
```

Clearing is uniform-price: bids fill in descending price order
(ties by placement order) until capacity runs out, the marginal
bid may fill partially, and every allocated piece pays the same
clearing price — the marginal allocated bid's price when demand
exceeds capacity, the reserve when it does not, so an
undersubscribed slot never charges above the published floor.
Allocated pieces never exceed capacity, and each amount is
allocated pieces times the clearing price, exact. A lot that
clears allocating nothing exits 1.

Settling writes one settlement per allocated bid. The fee pool is
the lot fee basis points of gross, rounded once; shares are
apportioned by largest remainder, so fee shares sum to the pool
and nets sum to gross minus the pool — never a cent created or
lost. A lot settles exactly once.

```bash
linenloop --actor sam market lot-clear LOT-0601 --on 2027-05-25
linenloop --actor sam market lot-settle LOT-0601 \
  --on 2027-05-26 --prefix SET
linenloop market settlement-list --lot LOT-0601
linenloop market auction-report --period-start 2027-06-01 \
  --period-end 2027-06-30 --plant NORTH
```

## Contract portfolio optimisation

A snapshot freezes one period's contract economics — revenue,
cost and committed pieces per contract, entered explicitly.
Finalising reconciles totals to the lines exactly, states margin
in basis points floored so it is never flattered, apportions
capacity share in basis points by largest remainder so shares sum
to 10000, and refuses a portfolio whose commitments exceed the
capacity it claims to optimise against.

Each line earns a recommendation with a stated reason: `exit` for
negative margin, `renegotiate` below the target margin, `renew`
for a healthy contract ending inside the renewal window, `review`
otherwise. Recommendations are advice, never an action: nothing
here ends or reprices a contract. `renewal-candidates` exits 1
when any line needs renegotiation or exit; `portfolio-analyse`
exits 1 when one customer is more than half of revenue.

```bash
linenloop --actor sam market portfolio-create --code PF-2027Q2 \
  --as-of 2027-06-01 --period-start 2027-04-01 \
  --period-end 2027-06-30 --capacity-pieces 20000 \
  --target-margin-bps 2000 --plant NORTH
linenloop --actor sam market portfolio-line-add \
  --snapshot PF-2027Q2 --contract C-1 --revenue-cents 1200000 \
  --cost-cents 900000 --committed-pieces 8000
linenloop --actor sam market portfolio-finalise PF-2027Q2 \
  --on 2027-07-01
linenloop market portfolio-analyse PF-2027Q2
linenloop market renewal-candidates PF-2027Q2
```

## Scenarios

A scenario applies price, volume and unit-cost deltas in basis
points to a finalised snapshot, optionally dropping contracts
below a margin threshold — the exit leg of an optimisation.
Projected revenue per line is revenue times (1 + price) times
(1 + volume), projected cost is cost times (1 + cost) times
(1 + volume), each rounded once and summed exactly. Nothing here
estimates demand response; a scenario that wants it feeds the
volume delta in explicitly. Scenarios evaluate once, and only
scenarios on the same snapshot compare.

```bash
linenloop --actor sam market scenario-create --code SC-UP \
  --snapshot PF-2027Q2 --name "Peak price up" \
  --price-delta-bps 500 --drop-below-margin-bps 0
linenloop --actor sam market scenario-evaluate SC-UP \
  --on 2027-07-02
linenloop market scenario-compare SC-UP --other SC-BASE
linenloop market overview --as-of 2027-07-02
```

`overview` counts live rules, stranded lots (open past their slot
date, or cleared but unsettled) and the latest snapshot's margin;
it exits 1 exactly when a lot is stranded.

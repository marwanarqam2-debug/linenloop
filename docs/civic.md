# Civic: frameworks, housing programmes, procurement, credits

The `civic` command group answers the questions a council or
housing association asks. A framework agreement states a ceiling;
call-offs commit against it; social housing programmes charge
voids and tenancy packs at snapshot unit prices; procurement lots
score bids by stated weights; service credits price KPI breaches;
disclosure packs account for every page; and budget years track
public money from allocation to actual. Nothing here holds
personal data: authorities, properties, tenancies, bidders and
documents are coded references, validated in the domain.

Money is integer USD cents; every ratio, score and weight is basis
points (9800 bps is 98% on-time, a 6000 bps price weight is 60% of
the evaluation). Money flags are named in cents (`--ceiling-cents`)
so every figure is reproducible to the cent from the command line.
Exit 1 is the negative answer — a KPI period that breaches its
target, an overview with an overdue disclosure or an undecided
service credit. Dates decisions depend on are explicit flags;
nothing reads the clock. Mutations need `--actor` (or
`LINENLOOP_ACTOR`), and lot award, credit decisions, disclosure
decisions and pack write-offs are second-person: the originator
can never decide their own item.

## Framework agreements and call-offs

A framework is an authority, a term and a ceiling. A call-off is
one order under it, inside the term, optionally charged to a
budget year. Draft call-offs may carry priced lines (quantity
times unit price); lines may never sum past the value, and
activation — the moment money commits — requires them to sum to
it exactly and the framework headroom to cover it. Committed is
recomputed from live call-offs, never typed in. Deliveries
accumulate against the value and complete the call-off when they
reach it; completing early records an underspend, and cancelling
is only for work that delivered nothing.

```bash
linenloop --actor sam civic framework-add --code FW-1 \
  --name "Laundry services framework" --authority CNCL-01 \
  --authority-kind council --starts-on 2027-04-01 \
  --ends-on 2031-03-31 --ceiling-cents 50000000
linenloop --actor sam civic framework-status FW-1 --status active
linenloop --actor sam civic budget-add --code BY-2027 \
  --authority CNCL-01 --label 2027-28 --starts-on 2027-04-01 \
  --ends-on 2028-03-31 --budget-cents 10000001
linenloop --actor sam civic budget-status BY-2027 --status active
linenloop --actor sam civic calloff-add --code CO-1 \
  --framework FW-1 --title "Council flat linen 2027-28" \
  --service-kind rental --starts-on 2027-04-01 \
  --ends-on 2028-03-31 --value-cents 1200001 --budget BY-2027
linenloop --actor sam civic calloff-line-add --calloff CO-1 \
  --item SHEET --quantity 1000 --unit-price-cents 800
linenloop --actor sam civic calloff-line-add --calloff CO-1 \
  --item TOWEL --quantity 1 --unit-price-cents 400001
linenloop --actor sam civic calloff-move CO-1 --kind activate \
  --on 2027-04-01
linenloop --actor sam civic calloff-move CO-1 --kind deliver \
  --amount-cents 200001 --on 2027-05-01
linenloop civic framework-list --status active
linenloop civic calloff-show CO-1
```

## Social housing: voids and tenancy packs

A programme prices a tenancy pack and a void turnaround once;
each void and pack snapshots its unit price, so repricing never
rewrites history. A void moves `notified -> in_progress -> ready
-> relet`, charges on ready, and derives its turnaround in days
from the explicit dates; one live void per property. A pack is
issued to a tenancy reference and closes by return, with a
basis-point refund share of its charge, or by second-person
write-off. Charged, packs issued and voids completed on the
programme are recomputed from their records.

```bash
linenloop --actor sam civic programme-add --code HP-1 \
  --name "Tenancy linen programme" --landlord HA-01 \
  --starts-on 2027-04-01 --ends-on 2028-03-31 --homes 5000 \
  --pack-unit-cents 12500 --void-unit-cents 45000 --framework FW-1
linenloop --actor sam civic programme-status HP-1 --status active
linenloop --actor sam civic void-add --code VOID-1 \
  --programme HP-1 --property PROP-1 --void-on 2027-04-03
linenloop --actor sam civic void-move VOID-1 --kind start \
  --on 2027-04-05
linenloop --actor sam civic void-move VOID-1 --kind ready \
  --on 2027-04-13
linenloop --actor sam civic pack-issue --code PACK-1 \
  --programme HP-1 --property PROP-2 --tenancy TEN-1 \
  --issued-on 2027-04-10 --items 24
linenloop --actor sam civic pack-move PACK-1 --kind return \
  --on 2027-10-10 --refund-bps 4000
linenloop --json civic programme-show HP-1
```

## Procurement lots, bids and award

A lot states its evaluation before any bid arrives: price,
quality and social-value weights summing to exactly 10000 bps, an
estimate and a closing date. Bids carry price plus assessed
quality and social-value scores; compliance is settled while the
lot is open. Evaluation derives the price score from the lowest
*compliant* price (`lowest / price`, so the cheapest compliant
bid scores 10000), weights the three scores with one rounding,
and ranks by total, then price, then code — deterministic, so
re-evaluation never reshuffles an award. The award is
second-person against the lot's creator and may only go to the
top-ranked compliant bid; the saving against estimate is stated
signed.

```bash
linenloop --actor sam civic lot-add --code LOT-1 \
  --name "Laundry lot 1" --authority CNCL-01 --category laundry \
  --estimated-cents 2000000 --price-weight-bps 6000 \
  --quality-weight-bps 3000 --social-weight-bps 1000 \
  --closes-on 2027-05-31 --framework FW-1
linenloop --actor sam civic lot-move LOT-1 --kind open
linenloop --actor sam civic bid-add --code BID-B --lot LOT-1 \
  --bidder SUP-B --bidder-name "Supplier SUP-B" \
  --price-cents 1500000 --submitted-on 2027-05-20 \
  --quality-bps 6000 --social-bps 9000
linenloop --actor sam civic bid-move BID-B --status compliant
linenloop --actor sam civic lot-move LOT-1 --kind evaluate \
  --on 2027-06-05
linenloop --actor jo civic lot-award LOT-1 --bid BID-B \
  --on 2027-06-10
linenloop civic lot-show LOT-1
```

## Service credits against public KPIs

A KPI is a target, a floor and a maximum credit, all basis
points. A measured period records the counts behind the ratio —
970 on-time of 1000, never a typed-in percentage — and the credit
share is proportional between floor and target: zero at or above
target, the maximum at or below floor, scaled by shortfall
between, rounded once, then applied to the period charge rounded
once. Recording a breach exits 1. Crediting or waiving is
second-person against the recorder, and a waived credit stays on
the record as waived, because the breach still happened.

```bash
linenloop --actor sam civic kpi-add --code KPI-OT \
  --framework FW-1 --name "On-time delivery" \
  --metric-kind on_time --target-bps 9800 --floor-bps 9000 \
  --max-credit-bps 1000
linenloop --actor sam civic kpi-record --code KP-2027-04 \
  --kpi KPI-OT --period-start 2027-04-01 \
  --period-end 2027-04-30 --numerator 970 --denominator 1000 \
  --period-charge-cents 800000 --recorded-on 2027-05-05
# exit 1: measured 9700, credit 125 bps of the charge = 100.00
linenloop --actor jo civic credit-decide KP-2027-04 \
  --decision credited --on 2027-05-10
linenloop civic credit-list --status credited
```

## Disclosure packs and budget years

A disclosure pack is metadata only — document code, title, pages,
and a classification of `release`, `redact` or `withhold`.
Redaction and withholding must state their exemption; release
must not carry one. Page totals and the released share are
recomputed from the items. The pack moves `received -> gathering
-> review -> released/refused`; both decisions are second-person,
release needs something actually released, and refusal needs a
ground.

A budget year is one authority's money for one period, apportioned
across categories by shares summing to exactly 10000 bps with
largest-remainder cents, so allocations sum to the budget to the
cent. Spend arrives as commitments, actuals and credits, dated
inside the year and charged to an allocated category; the caps
are hard — commitments and actuals may not pass the budget, a
credit may not take spend below zero. The forecast is the greater
of committed and spent, because outstanding commitments are money
already spoken for.

```bash
linenloop --actor sam civic disclosure-add --code FOI-1 \
  --authority CNCL-01 --requester REQ-1 \
  --subject "Laundry framework spend" --received-on 2027-04-02 \
  --due-on 2027-04-30
linenloop --actor sam civic disclosure-item-add \
  --disclosure FOI-1 --document DOC-1 \
  --title "Framework agreement" --classification release --pages 40
linenloop --actor sam civic disclosure-item-add \
  --disclosure FOI-1 --document DOC-3 --title "Pricing schedule" \
  --classification withhold --pages 10 \
  --exemption commercial_confidentiality
linenloop --actor sam civic disclosure-move FOI-1 --kind gathering
linenloop --actor sam civic disclosure-move FOI-1 --kind review
linenloop --actor jo civic disclosure-move FOI-1 --kind released \
  --on 2027-04-25
linenloop --actor sam civic budget-allocate BY-2027 \
  --allocations laundry=6000,packs=2500,voids=1500
linenloop --actor sam civic budget-spend-add --code SP-1 \
  --budget BY-2027 --category laundry --kind commitment \
  --amount-cents 1200001 --entry-on 2027-04-01 \
  --reference CO-1 --framework FW-1
linenloop --json civic budget-report BY-2027
linenloop civic overview --as-of 2027-05-11
```

`overview` is the readiness digest: framework headroom, active
call-offs, open voids and issued packs, lots in evaluation,
undecided credits, disclosure packs open and overdue at the
explicit as-of date, and the fullest budget year. The doctor
(`health`/`doctor`) checks the round's invariants: committed
against live call-offs, priced lines against call-off value,
programme charges against voids and packs, lot weights and award
consistency, KPI credit arithmetic, disclosure page totals, and
budget reconciliation and allocation sums.

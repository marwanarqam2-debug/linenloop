# Circular: recycling partners, fibre-to-fibre tracking, EPR depth

ESG states carbon and the textile round balances end-of-life mass
in aggregate; the circular desk follows the physical textile
itself. End-of-life lots carry a fibre composition in basis
points, sorting splits them into reuse, recycle, downcycle and
landfill streams reconciling to the gram, shipments move one
stream to a partner whose process, accepted fibres, share caps,
certification and period capacity all fit, custody handovers
prove who held the load, fibre-to-fibre output batches measure
yield net of contamination, and recycled-content claims never
exceed verified output. Extended producer responsibility accrues
an exact fee from placed-on-market grams and settles to the cent.
Mass is integer grams, money is entered as decimal amounts and
stored as integer USD cents, ratios are basis points, and every
date a decision depends on is an explicit flag. Exit 1 is the
negative answer: a flagged receipt discrepancy, a rejected batch
or claim, diversion below target, overdue EPR duties, a partner
below threshold, an overview that is not ready. Exit 2 is
unusable input.

## Recycling partners

A partner is a reuse sorter, a mechanical or chemical recycler, a
downcycler, or a disposal site for the landfill stream. It
declares a certification reference with an expiry date and a
capacity in grams for one explicit period — capacity without a
period is a slogan, not a ceiling. Accepted fibres are recorded
one by one, each with a maximum share cap: a mechanical recycler
may take cotton at any share but elastane only up to 500 bps of a
lot, because stretch fibre is what breaks its line. Activation
is dated and demands at least one accepted fibre and a
certification still in force. Suspension blocks new shipments
while loads already moving finish honestly; retirement refuses
while planned or dispatched shipments still point at the partner,
and reinstating lands in `draft`. Capacity renews into a fresh
period after the current one ends, so committed grams are always
measured against exactly one window.

```bash
linenloop --actor sam circular partner-add --code REC-1 \
  --name "ReFibre Mechanical" --process-kind mechanical_recycling \
  --country-code GB --capacity-grams 2000000 \
  --capacity-start-on 2027-01-01 --capacity-end-on 2027-12-31 \
  --certification-ref CERT-REC-1 --certified-until-on 2028-06-30
linenloop --actor sam circular partner-fibre-add --partner REC-1 \
  --fibre-kind cotton
linenloop --actor sam circular partner-fibre-add --partner REC-1 \
  --fibre-kind elastane --max-share-bps 500
linenloop --actor sam circular partner-status REC-1 \
  --status active --on 2027-01-05
linenloop circular partner-show REC-1
```

## Lots and fibre composition

A lot is one consignment of retired textile — customer return,
end of contract, plant reject, damage or surplus — weighed in
grams with an item count. Composition shares are declared while
the lot is `received`; the running total may never pass 10000
bps. Sealing freezes the composition, is a second-person act (the
person who booked the lot in does not certify what it is made
of), and refuses unless the shares sum to exactly 10000. The lot
view allocates the total across fibres by largest remainder, so
fibre grams always sum back to the weighed total.

```bash
linenloop --actor sam circular lot-add --code LOT-1 \
  --source end_of_contract --origin-code PLANT-1 \
  --received-on 2027-02-01 --total-grams 1000000 --item-count 4000
linenloop --actor sam circular lot-fibre-add --lot LOT-1 \
  --fibre-kind cotton --share-bps 6000
linenloop --actor sam circular lot-fibre-add --lot LOT-1 \
  --fibre-kind polyester --share-bps 3500
linenloop --actor sam circular lot-fibre-add --lot LOT-1 \
  --fibre-kind elastane --share-bps 500
linenloop --actor jo circular lot-seal LOT-1 --on 2027-02-03
linenloop circular lot-show LOT-1
```

## Sorting and grading

A sorting run opens only on a sealed lot. Each outcome — `reuse`,
`recycle`, `downcycle`, `landfill` — is recorded once in grams,
and the running total may never pass the lot total. Completing
the run refuses unless outcomes reconcile to the lot total to the
gram, and stamps the diversion rate (everything not landfilled)
in basis points. Only one live run may exist per lot.

```bash
linenloop --actor sam circular sorting-add --code SORT-1 \
  --lot LOT-1 --sorted-on 2027-02-05 --operator-code SORT-TEAM
linenloop --actor sam circular sorting-outcome-add --run SORT-1 \
  --outcome-kind recycle --grams 550000
linenloop --actor sam circular sorting-complete SORT-1 \
  --on 2027-02-06
linenloop circular sorting-show SORT-1
```

## Shipments and chain of custody

A shipment promises one sorted stream to one partner, and every
earlier promise is checked at once: stream grams still
unpromised, partner active, process honestly taking the stream
(a disposal site never takes the recycle stream), every lot fibre
accepted within its cap, planned date inside the capacity period
with room under the ceiling, certification covering the due
date. Custody handovers form a sequence with no gaps: the first
starts at the lot origin, each next starts where the previous
ended, dates never run backwards, grams never grow, and every
handover names its seal. Dispatch demands a first handover and a
vehicle reference. Receipt is a second-person act against the
dispatcher, demands the chain end at the partner, records the
grams that actually landed, and needs a written note when the
shortfall passes the threshold — that receipt exits 1 so scripts
notice. Abandoning a planned shipment cancels it; abandoning a
dispatched one records a rejection; both release stream grams
and capacity. A lot closes only when every stream gram has been
received at a partner, landfill included.

```bash
linenloop --actor sam circular shipment-add --code SHP-REC \
  --lot LOT-1 --partner REC-1 --stream-kind recycle \
  --grams 550000 --planned-on 2027-02-10 --due-on 2027-02-20 \
  --transport-cost 125.00
linenloop --actor sam circular custody-add --shipment SHP-REC \
  --from-party PLANT-1 --to-party CARRIER-1 \
  --handed-on 2027-02-10 --grams 550000 --seal-ref SEAL-1
linenloop --actor sam circular shipment-dispatch SHP-REC \
  --on 2027-02-10 --vehicle-ref VEH-1
linenloop --actor sam circular custody-add --shipment SHP-REC \
  --from-party CARRIER-1 --to-party REC-1 \
  --handed-on 2027-02-12 --grams 548000 --seal-ref SEAL-2
linenloop --actor jo circular shipment-receive SHP-REC \
  --on 2027-02-12 --received-grams 548000
linenloop circular custody-list --shipment SHP-REC
```

## Fibre-to-fibre output and claims

An output batch records what a recycler produced from one
received recycle shipment: input grams drawn against the landed
grams, gross output, contamination deducted, net fibre and yield
in basis points stamped exactly. Gross may never exceed input,
cumulative input may never exceed what landed, and the output
fibre must be one the lot contained and the partner accepts.
Verification is second-person with evidence required; rejection
needs a reason and releases the input grams.

A claim is a public statement — product, period, product grams,
claimed recycled grams, content rate derived exactly, evidence
reference. Drafts may be prepared freely, but verification is
second-person and enforces conservation: verified plus published
claims against a batch never exceed its verified net output.
Publishing stamps the date the claim went public.

```bash
linenloop --actor sam circular output-add --code OUT-1 \
  --shipment SHP-REC --fibre-kind cotton --produced-on 2027-03-01 \
  --input-grams 500000 --gross-grams 420000 \
  --contamination-grams 20000 --evidence-ref EV-OUT-1
linenloop --actor jo circular output-decide OUT-1 \
  --decision verified --on 2027-03-05
linenloop --actor sam circular claim-add --code CLM-1 \
  --output-batch OUT-1 --claim-kind recycled_content \
  --product-ref SHEET-RANGE --period-start-on 2027-04-01 \
  --period-end-on 2027-06-30 --product-grams 800000 \
  --claimed-grams 300000 --evidence-ref EV-CLM-1
linenloop --actor jo circular claim-decide CLM-1 \
  --decision verified --on 2027-04-02
linenloop --actor sam circular claim-publish CLM-1 --on 2027-04-03
```

## EPR obligations and settlement

An obligation is one market, one category, one explicit period,
a fee rate per kilogram and a recycled share that eco-modulates
the fee: at least 8000 bps recycled earns a 2000-bps discount,
5000 earns 1000, 2000 earns 500. The discount is derived at
creation and stored. Placements record placed-on-market grams
inside the period under unique references, and the fee is always
recomputed from the placed total — grams times rate, discounted,
rounded once — so splitting a placement never changes the fee by
a cent. Accrual freezes the duty; settlement is second-person
against the accruer and demands exactly the accrued fee.

```bash
linenloop --actor sam circular epr-add --code EPR-GB-1 \
  --market-code GB --category-name bed_linen \
  --period-start-on 2027-01-01 --period-end-on 2027-03-31 \
  --rate-per-kg 0.85 --recycled-share-bps 6000
linenloop --actor sam circular epr-placement-add \
  --obligation EPR-GB-1 --placed-on 2027-01-15 \
  --grams 400000 --reference REF-1
linenloop --actor sam circular epr-placement-add \
  --obligation EPR-GB-1 --placed-on 2027-02-15 \
  --grams 600000 --reference REF-2
linenloop --actor sam circular epr-accrue EPR-GB-1 --on 2027-04-05
linenloop --actor jo circular epr-settle EPR-GB-1 \
  --on 2027-04-10 --paid 765.00 --settlement-ref PAY-1
linenloop circular epr-show EPR-GB-1
```

## Reports, scorecards and overview

`report-diversion` states stream grams and shares for runs
completed in a period against an explicit target.
`report-circularity` sets verified output and claims against
placed-on-market grams. `report-epr` groups duties by market and
category with outstanding fees and overdue duties named.
`scorecard` judges one partner on yield, on-time receipt and
receipt accuracy, weighted 4000/3000/3000 bps and combined
exactly, with denominators shown — a component with no evidence
scores zero rather than being invented. `overview` counts the
physical flow, the proof flow, partner health and the money
duty; it is not ready exactly when a shipment or EPR duty is
overdue, an active certification has expired, or a capacity
window is full.

```bash
linenloop circular report-diversion --period-start-on 2027-02-01 \
  --period-end-on 2027-02-28
linenloop circular report-circularity \
  --period-start-on 2027-01-01 --period-end-on 2027-06-30
linenloop circular report-epr --as-of 2027-05-01
linenloop circular scorecard --partner REC-1 \
  --period-start-on 2027-02-01 --period-end-on 2027-03-31
linenloop circular overview --as-of 2027-04-20
```

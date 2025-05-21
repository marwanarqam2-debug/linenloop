# Retail and consumer

The `retail` command group serves the consumer face of the
laundry: laundrette stores selling coin-op cycles over a till,
wash-and-fold subscriptions granting credits, loyalty points with
tiers, prepaid consumer orders, and the refunds and chargebacks
that answer for them. It is distinct from the industrial contract
book and the customer portal: here the consumer pays at the till,
and every balance -- till cash, subscription credits, loyalty
points -- is a ledger with an exact mirror that doctor checks.

All money is integer USD cents; amounts enter the CLI as decimal
strings and fractional cents are refused. Credits and points are
whole units. Exit 1 is the negative answer: a till carrying
variance, a machine board with problems, a statement that does
not reconcile, an overview with issues. Exit 2 is unusable input.

## Stores, machines and the till

A store states its consumer tax rate in basis points; orders
snapshot it at placement. A machine's cycle price must be a whole
number of its coin denomination -- a price needing fractional
coins is refused at registration.

```bash
linenloop --actor sam retail store-add --code NORTH \
  --name "Northgate Laundrette" --tax-bps 800
linenloop --actor sam retail machine-add --code W1 --store NORTH \
  --kind washer --capacity-grams 9000 --cycle-price 4.50 \
  --cycle-minutes 30
linenloop --actor sam retail machine-add --code D1 --store NORTH \
  --kind dryer --capacity-grams 9000 --cycle-price 2.50 \
  --cycle-minutes 40
linenloop retail machine-list --store NORTH
```

One till session per store at a time. Expected cash is stated
exactly: opening float, plus cash cycle sales and cash order
payments, minus cash refunds paid from the till, plus float in,
minus float out, payouts and safe drops. Card and app money never
enters expected cash. Closing counts the drawer against that
figure to the cent; any variance needs a reason and stays named.

```bash
linenloop --actor sam retail till-open --code TILL-1 \
  --store NORTH --opened-on 2027-01-04 --float 50.00
linenloop --actor sam retail cycle-sale --machine W1 \
  --till TILL-1 --cycles 4 --tender cash --on 2027-01-04
linenloop --actor sam retail member-add --code MIA \
  --name "Mia Chen" --email mia@example.com
linenloop --actor sam retail cycle-sale --machine D1 \
  --till TILL-1 --cycles 2 --tender card --on 2027-01-04 \
  --member MIA --reference card-1
linenloop retail till-show TILL-1
linenloop retail machine-board --store NORTH --on 2027-01-04
```

The four washer cycles take 72 quarters (18.00 cash); the two
dryer cycles are 5.00 by card and earn Mia 5 loyalty points.
Expected cash is 68.00 -- the card money is not in the drawer.
The machine board reports sold minutes against a stated
720-minute trading day and exits 1 when a machine is out of
service or oversold.

## Wash-and-fold subscriptions

A plan states its price per period, period length, credits
granted each period, the rollover cap, and what one credit is
worth against an order. Subscribing grants the first period and
states the charge. Renewal is where rollover and expiry bite,
exactly: unused credits roll over only up to the cap, the rest
expire on a named ledger row, the new grant lands, and the period
advances from the old period end, so a late renewal buys no free
days. Pausing freezes use and renewal; cancelling expires the
whole remaining balance. Retiring a plan stops new subscriptions
while existing ones renew on the terms they joined.

```bash
linenloop --actor sam retail plan-add --code FAMILY \
  --name "Family wash-fold" --price 49.00 --period-days 30 \
  --credits 10 --credit-value 6.00 --rollover-cap 3
linenloop --actor sam retail subscription-add --code SUB-1 \
  --member MIA --plan FAMILY --store NORTH --started-on 2027-01-04
linenloop retail credit-statement SUB-1
```

## Consumer orders and loyalty

An order prices from its lines, discounts by a points burn
before tax, and taxes the discounted subtotal at the snapshotted
store rate, rounded once. Payment is exact and may split across
till cash, card with a reference, and subscription credits at
the plan's credit value -- never more than the amount due, so an
order cannot be overpaid. Cash and card payments earn loyalty
points (one per 100 cents, tier-scaled, floored); credit
payments earn nothing, the credits were already bought. Washing
starts only when paid in full.

Loyalty tiers follow lifetime earned points: bronze, silver at
1,000, gold at 5,000, platinum at 15,000, earning at 1x, 1.25x,
1.5x and 2x. Burning prices a point at one cent, in whole
hundreds from 500, capped at half the subtotal. Goodwill
adjustments move the balance but never lifetime points, so they
cannot buy a tier. Points expire whole after stated earn
inactivity.

```bash
linenloop --actor sam retail order-add --code ORD-1 \
  --member MIA --store NORTH --kind wash_fold \
  --placed-on 2027-01-05 --promised-on 2027-01-07
linenloop --actor sam retail order-line-add ORD-1 \
  --service wash_fold --description "Two bags" --qty 2 \
  --unit 18.00 --weight-grams 9000
linenloop --actor sam retail order-pay ORD-1 --tender credits \
  --credits 4 --subscription SUB-1 --on 2027-01-05
linenloop --actor sam retail order-pay ORD-1 --tender cash \
  --amount 14.88 --till TILL-1 --on 2027-01-05
linenloop retail order-show ORD-1
linenloop retail member-show MIA
linenloop retail loyalty-statement MIA
linenloop --actor sam retail subscription-renew SUB-1 \
  --on 2027-02-03
```

That order is subtotal 36.00, tax 2.88 at 8%, total 38.88: four
credits cover 24.00 and 14.88 cash settles it, earning 14 points.
Six credits remain, so the February renewal rolls over 3,
expires 3, grants 10, and the balance is 13. Till expected cash
after the order payment is 82.88; a 50.00 safe drop leaves
32.88 to count, exactly.

```bash
linenloop --actor sam retail till-movement TILL-1 --kind drop \
  --amount 50.00 --on 2027-01-05 --reference DROP-1
linenloop --actor sam retail till-close TILL-1 --counted 32.88 \
  --closed-on 2027-01-05
```

## Refunds and chargebacks

One case record, two kinds. A refund is requested, decided by
someone other than its requester, then paid by till cash, back to
card with a reference, or as store credit minted as loyalty
points at one point per cent. A chargeback arrives from the card
scheme already opened, carries its fee, and is decided won or
lost; losing counts the amount against the order exactly like a
paid refund, with the fee stated separately and never netted
silently. Exposure is capped in aggregate: live cases together
may never exceed what the order was paid. Settling a case claws
back the points that spend earned, proportionally and capped at
the member's balance, with the amount taken stated on the case.

```bash
linenloop --actor sam retail refund-open --code RF-1 \
  --order ORD-1 --kind refund --amount 9.72 --on 2027-01-08 \
  --reason "one bag late"
linenloop --actor rue retail refund-decide RF-1 \
  --decision approved --on 2027-01-08
linenloop --actor sam retail refund-pay RF-1 \
  --tender store_credit --on 2027-01-09
linenloop retail overview \
  --period-start 2027-01-01 --period-end 2027-01-31
```

That refund is a quarter of the order, so it claws back 3 of the
14 points the order earned and mints 972 store-credit points.
The overview reconciles order money, cycle revenue by tender,
till variance, and the standing liabilities -- credits and points
outstanding, open refund and chargeback exposure -- exiting 1
when the period carries a variance, an open chargeback, or ready
orders past their promised date.

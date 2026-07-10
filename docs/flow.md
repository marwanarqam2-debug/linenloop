# Flow: load balancing, bottlenecks and theory of constraints

Earlier operations rounds planned one plant at a time. This round
names the network those plants form and reasons about it whole:
which node constrains the system, what moving volume between sites
costs, and whether a what-if shock is worth adopting. Capacities
are integer grams/hour (kg/hour without floats) and pieces/hour,
scaled by operating minutes per day and an efficiency in basis
points; period capacity floors once, so a plan never promises the
fractional gram the arithmetic discarded. Transport is priced in
cents per tonne, money is integer USD cents, ratios are basis
points, and queue waits are exact rationals reported as
milli-minutes per tonne. Dates decisions depend on are explicit;
nothing reads the clock.

## Networks, nodes and links

A network holds nodes — whole plants, wash lines, finishing,
dispatch, buffers — and directed links between them, because
moving soiled linen north is not the same road or price as moving
it south. A node may name the plant it sits in; the plant must
exist. Retiring a node refuses while an adopted plan, an open TOC
cycle or an active drum-buffer-rope policy depends on it.

```bash
linenloop --actor sam flow network-add --code NET-1 \
  --name "North region" --owner OPS
linenloop --actor sam flow node-add --code NORTH --network NET-1 \
  --name "North plant" --kind plant --grams-per-hour 1000000 \
  --pieces-per-hour 2000 --operating-minutes 600
linenloop --actor sam flow node-add --code SOUTH --network NET-1 \
  --name "South plant" --kind plant --grams-per-hour 500000 \
  --pieces-per-hour 1000 --operating-minutes 600
linenloop --actor sam flow link-add --network NET-1 \
  --from-node SOUTH --to-node NORTH --max-grams-per-hour 1000000 \
  --cents-per-tonne 400 --transit-minutes 90
linenloop flow node-list --network NET-1
```

## Demand profiles and balancing plans

A demand profile states one period's ask per node in grams and
pieces. Lines edit only in draft; activating freezes the ask.
A plan allocates an active profile across serving nodes under a
strategy: `balanced` splits each source's demand in proportion to
remaining capacity by largest remainder (deterministic tie-breaks,
exact totals), `cheapest` fills the lowest transport price first,
`constraint_first` fills the least-utilised node first, and
`manual` starts empty for hand allocations. Every strategy
respects gram, piece and link ceilings; demand that cannot be
placed is reported as unallocated, never squeezed past capacity.
Hand allocations on a draft plan are refused the moment they would
break a ceiling.

Approval and adoption are second-person acts, and a plan with
unallocated demand cannot be approved — approving a shortfall
would ledger it as a decision nobody made. Adopting supersedes
the previously adopted plan for the same profile, so exactly one
adopted plan answers for a period.

```bash
linenloop --actor sam flow profile-add --code WK-10 --network NET-1 \
  --name "Week 10 contract volume" --period-start 2027-03-01 \
  --period-end 2027-03-07 --source contract
linenloop --actor sam flow demand-add --profile WK-10 --node NORTH \
  --grams 56000000 --pieces 70000
linenloop --actor sam flow demand-add --profile WK-10 --node SOUTH \
  --grams 35000000 --pieces 35000
linenloop --actor sam flow profile-status WK-10 --status active
linenloop --actor sam flow plan-generate --code PLAN-1 \
  --network NET-1 --profile WK-10 --name "Balanced week 10"
linenloop flow plan-show PLAN-1
linenloop --actor jo flow plan-approve PLAN-1 --on 2027-02-25
linenloop --actor jo flow plan-adopt PLAN-1 --on 2027-02-26
```

## Bottleneck analysis

A bottleneck run ranks every active node by utilisation against a
profile — or against the load an adopted plan actually places on
it, which is how you check whether balancing moved the constraint
or merely renamed it. Queue grams are the period backlog past
capacity; wait is the exact-rational estimate (the M/M/1 factor
below saturation, backlog clearance at or above it). The
constraint is rank one; a run whose constraint is at or above
saturation exits 1, with the data. A constraint at or above 85%
utilisation enters the constraint history once, until relieved.

```bash
linenloop --actor sam flow bottleneck-analyse --code BN-1 \
  --network NET-1 --profile WK-10 --on 2027-02-24
linenloop flow bottleneck-show BN-1
linenloop flow bottleneck-list --network NET-1
```

## Theory of constraints and drum-buffer-rope

A TOC cycle walks the five focusing steps — identify, exploit,
subordinate, elevate, repeat — in order, each owned, dated and
closed with an outcome. Skipping subordinate to buy capacity is
exactly the failure TOC exists to prevent, so out-of-order
completion is refused. One open cycle per network: one constraint
at a time. Completing `repeat` closes the cycle and relieves its
constraint-history entry; the next constraint is a new cycle.

Drum-buffer-rope sizes the buffer and rope from the drum's
effective rate, rounded up — a buffer that floors protects less
time than its minutes promise. The rope may not exceed the buffer.
Checking a queue reports buffer penetration and its
green/yellow/red third; red exits 1.

```bash
linenloop --actor sam flow toc-add --code TOC-1 --network NET-1 \
  --name "Relieve SOUTH" --constraint SOUTH --owner OPS \
  --started-on 2027-03-01
linenloop --actor sam flow toc-step TOC-1 --step identify \
  --on 2027-03-03 --outcome "SOUTH is the constraint at 100%"
linenloop flow toc-show TOC-1
linenloop --actor sam flow dbr-add --code DBR-1 --network NET-1 \
  --drum SOUTH --buffer-minutes 120 --rope-minutes 60 \
  --release-interval-minutes 60
linenloop flow dbr-check DBR-1 --queue-grams 500000
```

## Throughput accounting

TOC judges a period by throughput (revenue minus truly variable
cost), inventory and operating expense, all integer cents. Net
profit is T minus OE, ROI is basis points over investment,
inventory turns are milli-turns, and throughput per constraint
hour (milli-cents) ranks decisions when the constraint is the
scarce resource. Finalising is a second-person act and freezes the
period.

```bash
linenloop --actor sam flow throughput-add --code TP-W10 \
  --network NET-1 --period-start 2027-03-01 --period-end 2027-03-07 \
  --revenue-cents 1000000 --truly-variable-cents 300000 \
  --inventory-cents 350000 --operating-expense-cents 500000 \
  --investment-cents 2000000 --constraint SOUTH
linenloop --actor jo flow throughput-finalise TP-W10 --on 2027-03-08
linenloop flow throughput-list --network NET-1
```

## What-if scenarios and the overview

A scenario perturbs an active profile — capacity uplift at one
node, a node outage, a demand surge, a transport-price shock —
and evaluation re-runs the allocation engine under the
perturbation without touching any plan; a projection that leaves
demand unallocated exits 1. Adopting is a second-person act that
materialises the projection as an approved plan, ready for
adoption by a third hand; a scenario short of capacity cannot be
adopted. The overview digests networks, plans, constraints, open
TOC cycles and finalised throughput, exiting 1 when a TOC step is
overdue, an adopted plan peaks at or above 95%, or an open
constraint sits at saturation.

```bash
linenloop --actor sam flow scenario-add --code SC-UP \
  --network NET-1 --profile WK-10 --name "Double EAST" \
  --kind capacity_uplift --delta-bps 10000 --target EAST
linenloop --actor sam flow scenario-evaluate SC-UP --on 2027-02-24
linenloop --actor jo flow scenario-decide SC-UP --decision adopt \
  --on 2027-02-25 --plan-code PLAN-UP
linenloop flow overview --as-of 2027-02-27
```

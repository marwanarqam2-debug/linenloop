# Maritime & transport linen

The `maritime` command group models linen work that turns around
against a deadline the laundry does not control: cruise ships
swapping every cabin set between disembarkation and embarkation,
airlines uplifting blankets at a station and counting what returns,
and sleeper trains exchanging berth sets at a depot. Counts are
exact integers (pieces, sets, berths, blankets) and money is exact
integer USD cents; prices enter as decimal strings and fractional
cents are refused.

Leaves are grouped by entity: list leaves take `--code` for one
record's detail (and `--kind` where several entities share a list),
status leaves take the target `--status`, and advance leaves carry
a whole lifecycle. Exit 1 is the negative answer: an infeasible
turnaround, a billing run that does not reconcile, a report
carrying shortfalls, losses or over-capacity commitments. Exit 2
is unusable input or state.

## Ports, vessels and routes

A port states its berths and its laundry capacity in pieces per
day; both bound later feasibility answers, so neither defaults. A
vessel states its class, berths, crew and home port. A route
states origin, destination, distance and typical duration, with
ordered legs (`PORT:dwell_minutes`) whose first port is the origin
and whose last is the destination.

```bash
linenloop --actor sam maritime port-add --code SOU \
  --name Southampton --country GB --berths 2 \
  --laundry-capacity-pieces-per-day 48000 --turnaround-crews 4
linenloop --actor sam maritime port-add --code BCN \
  --name Barcelona --country ES --berths 3 \
  --laundry-capacity-pieces-per-day 36000 --turnaround-crews 3
linenloop --actor sam maritime vessel-add --code AURORA \
  --name "Aurora of the Seas" --vessel-class cruise \
  --operator "Aurora Cruises" --home-port SOU \
  --berths 1000 --crew 400 --gross-tonnage 100000
linenloop --actor sam maritime route-add --code MED \
  --name "Southampton to Barcelona" --origin-port SOU \
  --destination-port BCN --distance-nm 1200 \
  --typical-minutes 2880 --legs SOU:0,BCN:600
linenloop maritime vessel-list --kind route --code MED
linenloop maritime port-list --code SOU
```

Vessel classes are `cruise`, `ferry`, `cargo`, `offshore` and
`yacht`. Vessels move `active` to `laid_up` or `retired` (and back
from laid up); laying up or retiring refuses while the vessel is
sailing or in port. Closing a port refuses over live port calls.

## Voyages and port calls

A voyage binds a vessel (and optionally a route) to a date span;
one vessel holds at most one live voyage over any span. A port
call binds a vessel to a port for an explicit arrival/departure
window with passengers disembarking and embarking. One vessel
cannot hold overlapping live calls, a port cannot berth more live
calls than it has berths, and passenger counts are bounded by the
vessel's berths. Overlap is half-open: departing at 10:00 and
arriving elsewhere at 10:00 is allowed.

```bash
linenloop --actor sam maritime voyage-add --code VOY-1 \
  --vessel AURORA --route MED \
  --starts-on 2027-06-01 --ends-on 2027-06-08
linenloop --actor sam maritime port-call-add --code CALL-1 \
  --vessel AURORA --port SOU --purpose turnaround \
  --arrives-at 2027-06-01T06:00 --departs-at 2027-06-01T18:00 \
  --passengers-disembark 900 --passengers-embark 950 \
  --voyage VOY-1
linenloop --actor sam maritime port-call-status CALL-1 --status confirmed
linenloop maritime voyage-list --code VOY-1
```

Call purposes are `turnaround`, `transit`, `provisioning` and
`layover`; a turnaround call must disembark or embark passengers.
Calls move `planned` to `confirmed` to `in_port` to `departed`
(or `cancelled` before berthing). Voyages move `planned` to
`sailing` to `completed`; cancelling a planned voyage cancels its
planned/confirmed calls with it, each audited.

## Ship linen programmes

One active programme per vessel class states pieces per berth,
crew pieces per crew member, par sets, change interval, and unit
and replacement prices. Item lines itemise the berth set; they
must sum to exactly the pieces per berth before a turnaround may
plan against the programme.

```bash
linenloop --actor sam maritime ship-programme-add --code CRUISE-SET \
  --name "Cruise berth set" --vessel-class cruise \
  --pieces-per-berth 6 --crew-pieces-per-crew 2 --par-sets 1200 \
  --change-interval-days 1 --unit-price 1.85 --replacement 24.00
linenloop --actor sam maritime ship-programme-line-add \
  --programme CRUISE-SET --item-kind sheet \
  --pieces-per-set 2 --weight-grams 650
linenloop maritime ship-programme-list --code CRUISE-SET --vessel AURORA
```

Item kinds are `sheet`, `duvet`, `pillowcase`, `towel`, `napkin`,
`uniform` and `blanket`. The detail with `--vessel` states the
full-change requirement for that vessel: berth pieces, crew
pieces, par holding and whether par covers a full berth change.

## Cruise turnaround plans

A turnaround plans the swap inside one port call: disembark sets,
embark sets and crew sets in a stated window inside the call.
Required pieces are embark sets at pieces-per-berth plus crew sets
at crew pieces. Capacity is the port laundry's daily capacity
prorated to the window (floored), less pieces already committed
to overlapping live turnarounds at that port. The plan stores
required, capacity, shortfall and feasibility as a snapshot; an
infeasible plan is stored, exits 1, and cannot become ready.

```bash
linenloop --actor sam maritime turnaround-plan --code TA-1 \
  --port-call CALL-1 --programme CRUISE-SET \
  --window-start 2027-06-01T07:00 --window-end 2027-06-01T15:00 \
  --disembark-sets 900 --embark-sets 950 --crew-sets 100
linenloop maritime turnaround-list --code TA-1
linenloop --actor sam maritime turnaround-advance TA-1 --status ready
linenloop --actor sam maritime turnaround-advance TA-1 --status in_progress
linenloop --actor sam maritime turnaround-advance TA-1 \
  --status completed --delivered-pieces 5900 \
  --collected-pieces 5400 --on 2027-06-01
```

Here required is 950 x 6 + 100 x 2 = 5900 pieces and capacity is
48000 x 480 / 1440 = 16000, so the plan is feasible. Completion
charges delivered pieces at the programme price snapshotted at
planning; delivering short needs a `--note` stating the shortfall.

## Airline blanket programmes

A station states its daily piece capacity. A blanket programme
states, for one airline at one station, par count, standard
uplift per flight, unit price and loss charge. A flight service
reserves station capacity for its day, uplifts a counted number,
and later counts returns: the difference is loss (charged) or
surplus from earlier flights (named, never netted silently).

```bash
linenloop --actor sam maritime station-add --code LHR-S \
  --name "Heathrow station" --airport-code LHR --country GB \
  --daily-capacity-pieces 1000
linenloop --actor sam maritime blanket-programme-add --code BA-BLANKET \
  --airline BA --station LHR-S --blanket-kind blanket \
  --par-count 500 --uplift-per-flight 200 \
  --unit-price 1.20 --loss-charge 25.00
linenloop --actor sam maritime flight-add --code FL-1 \
  --programme BA-BLANKET --flight-number BA117 \
  --service-date 2027-06-02 --departs-at 2027-06-02T10:00
linenloop --actor sam maritime flight-advance FL-1 --status uplifted
linenloop --actor sam maritime flight-advance FL-1 \
  --status returned --return-count 180
linenloop --actor sam maritime flight-advance FL-1 \
  --status closed --on 2027-06-03
linenloop maritime airline-list --kind flight --code FL-1
```

Blanket kinds are `blanket`, `pillow`, `headrest_cover` and
`duvet`. Closing charges uplift at the unit price plus loss at
the loss charge: here 200 x 1.20 + 20 x 25.00 = 740.00.

## Rail sleeper linen

A depot states its daily set capacity. A sleeper service states
its operator, depot, route, sets per berth, cycle days and
prices; its carriages state their berths. A depot cycle's
required sets snapshot the active carriages' berths times sets
per berth, and reserve the depot's capacity for the day.

```bash
linenloop --actor sam maritime depot-add --code EUS-DEP \
  --name "Euston depot" --city London --capacity-sets-per-day 500
linenloop --actor sam maritime sleeper-add --code CALEDONIAN \
  --operator "Caledonian Sleeper" --depot EUS-DEP \
  --route-name London-Edinburgh --sets-per-berth 2 --cycle-days 1 \
  --unit-price 4.50 --replacement 60.00
linenloop --actor sam maritime carriage-add --code CAR-1 \
  --service CALEDONIAN --carriage-number C1 --berths 40
linenloop --actor sam maritime carriage-add --code CAR-2 \
  --service CALEDONIAN --carriage-number C2 --berths 36
linenloop --actor sam maritime depot-cycle-plan --code CY-1 \
  --service CALEDONIAN --cycle-date 2027-06-03
linenloop --actor sam maritime depot-cycle-advance CY-1 \
  --status delivered --sets-delivered 152
linenloop --actor sam maritime depot-cycle-advance CY-1 \
  --status collected --sets-collected 150
linenloop --actor sam maritime depot-cycle-advance CY-1 \
  --status closed --on 2027-06-04
linenloop maritime rail-list --kind cycle --code CY-1
```

Closing names shortfall (required but not delivered) and loss
(delivered but not collected) separately, and charges delivered
sets at the unit price plus lost sets at the replacement price.
Carriages move between `active`, `maintenance` and `retired`;
only active carriages count toward a new cycle's requirement.

## Billing splits

A billing run gathers chargeable work closed in a period --
completed turnarounds aggregated to their voyage, closed flights,
closed depot cycles aggregated to their sleeper service -- and
splits each service charge among stated payers by weight.
Allocation is largest-remainder per service, so lines sum to each
service charge and the run reconciles to the cent; share basis
points sum to exactly 10000. Runs may not overlap in period.

```bash
linenloop --actor sam maritime billing-run --code BILL-1 \
  --period-start 2027-06-01 --period-end 2027-06-30 \
  --splits operator=70,port=30
linenloop maritime billing-list --code BILL-1
linenloop --actor sam maritime billing-run --code BILL-1 \
  --finalise-on 2027-07-01
```

## Reports

```bash
linenloop maritime report --kind overview \
  --period-start 2027-06-01 --period-end 2027-06-30
linenloop maritime report --kind shortfalls \
  --period-start 2027-06-01 --period-end 2027-06-30
linenloop maritime report --kind capacity \
  --period-start 2027-06-01 --period-end 2027-06-01
linenloop maritime report --kind losses \
  --period-start 2027-06-01 --period-end 2027-06-30
```

`overview` states work, charges by kind and loss for the period;
`shortfalls` names every infeasible or short turnaround, flight
loss and cycle shortfall/loss; `capacity` compares committed work
with stated capacity per port, station and depot (utilisation in
basis points, infeasible turnarounds counted so a window-level
problem is never hidden by a period average); `losses` states
loss by operator with rates in basis points of what was issued.

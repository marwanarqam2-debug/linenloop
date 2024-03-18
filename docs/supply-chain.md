# Supply chain: dock scheduling, cross-dock, returns, trolleys

The `supply-chain` group (`linenloop supply-chain ...`) covers the
physical edges of the plant: vehicles booked onto dock doors,
freight flowing across the dock without being put away, returned
linen graded and routed, and the trolley/cage fleet that carries
it all. It builds on the existing records — plants, suppliers,
customers, vehicles, carriers, routes, transfers, purchase orders,
deliveries, items and stock pools are referenced, never copied.

Conventions, uniform across the group:

- Timestamps are explicit UTC moments (`2027-02-01T07:00`). Nothing
  defaults to "now", so a backdated check-in is a stated fact.
  Bare dates and timezone offsets are refused.
- Money arguments are decimal amounts (`12.50`) parsed exactly to
  integer cents; fractional cents are refused.
- Quantities that must be stated are stated: all four grade
  counts, load pieces and grams (zero for an empty trolley), where
  routed stock sits (including `none`).
- Exit 1 is a negative answer: `dock-report` with competing
  requests, `crossdock-dwell` with an open breach,
  `returns-report` with an overdue backlog, `trolley-overdue`
  with rows. Unusable input exits 2.

## Dock doors and supplier windows

A door belongs to a plant, faces inbound, outbound or both, keeps
operating hours, and caps pallets and weight per booking.
Detention — a vehicle still on the door after its slot — is priced
per started quarter hour at the door's declared rate.

```console
linenloop supply-chain door-add --code DOCK-IN --plant NORTH \
  --name "Inbound 1" --kind inbound --open-time 06:00 \
  --close-time 18:00 --max-pallets 20 --max-weight-grams 20000000 \
  --detention 12.50
linenloop supply-chain window-add --code WIN-1 --supplier CHEMCO \
  --plant NORTH --weekdays mon,tue,wed,thu,fri \
  --starts-on 2027-01-01 --ends-on 2027-12-31 \
  --window-start 06:00 --window-end 12:00 --slot-minutes 60 \
  --max-pallets 30
```

A supplier delivery window is a standing agreement: weekdays,
hours, slot length, daily pallet cap, effective dates. Once an
active window governs a supplier at a plant, that supplier's
appointments must fit it — weekday, containment, slot alignment,
slot-multiple duration, daily pallets. Overlapping active windows
on a shared weekday are refused as double agreements. Windows
pause and retire (`window-status`); doors go to maintenance or
close (`door-status`), refused while open appointments or active
cross-dock lanes still point at them.

## Dock appointments

```console
linenloop supply-chain appointment-book --code APT-1 \
  --door DOCK-IN --direction inbound \
  --source-kind supplier_delivery --start 2027-02-01T07:00 \
  --end 2027-02-01T08:00 --pallets 5 --pieces 100 \
  --weight-grams 65000 --supplier CHEMCO --purchase-order PO-1
linenloop supply-chain appointment-advance APT-1 confirm \
  --at 2027-01-31T09:00
linenloop supply-chain appointment-advance APT-1 check_in \
  --at 2027-02-01T07:20
linenloop supply-chain appointment-advance APT-1 start \
  --at 2027-02-01T07:25
linenloop supply-chain appointment-advance APT-1 complete \
  --at 2027-02-01T08:40
```

Source kinds are `supplier_delivery`, `customer_collection`,
`carrier_delivery`, `transfer_inbound` and `route_dispatch`
(outbound only), each carrying exactly its own reference. A
purchase order must be sent, from that supplier, for that plant;
a transfer must be inbound to the plant; a route must run that
day (and on that vehicle, when one is named). A carrier and an
own vehicle cannot both be named — a carrier's vehicle goes in
`--vehicle-registration`.

Requested appointments are tentative and may compete for a slot;
confirming re-checks every capacity rule: door overlap with
reserving appointments, vehicle double-booking, the supplier
window, door caps and hours. `dock-report --plant --date` shows
utilisation per door in basis points, late arrivals, no-shows,
detention charged, and the competing request pairs (exit 1).
Check-in opens two hours before the slot and closes at its end;
late minutes are recorded. Unloading cannot start while another
vehicle is on the door. Completion 40 minutes past the slot at
12.50 a quarter charges 37.50. No-show and cancellation require a
reason. `appointment-reschedule` moves requested or confirmed
bookings, re-checking capacity.

## Cross-dock

A lane pairs an inbound with an outbound door, caps pallets on the
lane, and declares a target dwell. A shipment has exactly one
source (`supplier`, `customer`, `transfer`, `appointment`) and one
destination (`customer`, `plant`, `route`), declares expected
lines per item, and flows expected → received → sorting → staged
→ loading → departed, with hold/release preserving its status.

```console
linenloop supply-chain lane-add --code LANE-1 --plant NORTH \
  --name "Lane 1" --inbound-door DOCK-IN --outbound-door DOCK-OUT \
  --max-pallets 10 --target-dwell-minutes 240
linenloop supply-chain shipment-create --code XD-1 --lane LANE-1 \
  --source-kind supplier --destination-kind customer \
  --expected-at 2027-02-01T07:30 --pallets 4 --weight-grams 65000 \
  --supplier CHEMCO --destination-customer HTL-01
linenloop supply-chain shipment-line XD-1 --item SHT-Q --quantity 100
linenloop supply-chain shipment-advance XD-1 receive \
  --at 2027-02-01T07:40
linenloop supply-chain shipment-sort XD-1 --item SHT-Q --bin BIN-A \
  --quantity 95 --damaged 5 --at 2027-02-01T08:10
linenloop supply-chain shipment-advance XD-1 stage \
  --at 2027-02-01T08:20
linenloop supply-chain shipment-load XD-1 --item SHT-Q \
  --quantity 95 --at 2027-02-01T08:30
linenloop supply-chain shipment-advance XD-1 depart \
  --at 2027-02-01T10:40
```

Receipt binds lane capacity, and an appointment-sourced shipment
cannot be received before its vehicle is unloading. Sorting
records pieces into named bins and declares damaged pieces in the
same call, so sorted + damaged never exceeds expected. Staging
needs every line accounted for; loading is capped by sorted;
departure by loaded, and for route-bound shipments by the route
vehicle's piece and weight capacity across all its shipments.
Dwell is stamped at departure against the lane target.
`crossdock-dwell --as-of` ages open shipments (exit 1 on an open
breach) and summarises departed dwell.

## Returns processing centre

A centre declares daily grading capacity and handling rates per
piece for wash, repair, downgrade and disposal. Intakes declare
pieces up front (refused beyond daily capacity), carry exactly
one source reference (customer return, supplier reject, cross-dock
damage, plant reject), and must be counted before grading:
declared, counted and per-item line totals reconcile, with the
variance shown.

```console
linenloop supply-chain centre-add --code CTR-1 --plant NORTH \
  --name Returns --daily-capacity-pieces 1000 --wash-rate 0.35 \
  --repair-rate 1.80 --downgrade-rate 0.20 --disposal-rate 0.90
linenloop supply-chain intake-open --code RET-1 --centre CTR-1 \
  --source-kind customer_return --received-at 2027-02-01T09:00 \
  --declared-pieces 100 --customer HTL-01
linenloop supply-chain intake-line RET-1 --item SHT-Q --quantity 100
linenloop supply-chain intake-count RET-1 --counted-pieces 100 \
  --at 2027-02-01T10:00
linenloop supply-chain intake-grade RET-1 --item SHT-Q \
  --grade-a 70 --grade-b 20 --grade-c 6 --grade-d 4 \
  --at 2027-02-01T11:00 --reason torn
linenloop supply-chain intake-route RET-1 --stock-from customer \
  --at 2027-02-01T12:00
linenloop supply-chain disposition-complete RET-1-SHT-Q-a \
  --destination-ref WB-1 --at 2027-02-01T13:00
linenloop supply-chain intake-advance RET-1 close \
  --at 2027-02-01T14:00
```

Each line grades once, in full: A to wash, B to repair, C
downgraded, D disposed of (reason required; `--contaminated`
flags D pieces whose disposal must complete before any other
disposition travels). Routing prices handling at centre rates,
copied onto each disposition, and moves stock pools when the
operator states where stock sits — `customer` or `transit` into
wash / repair / plant / retired, checked in full before any pool
moves — or `none` when the pieces were never in stock. An intake
closes only when every disposition completes.
`returns-report` values graded pieces at grade recovery shares of
replacement cost (A 90%, B 60%, C 25%, D 0), sets handling against
recovery, and lists open intakes older than `--max-age-days`
(exit 1).

## Trolley and cage fleet

Each trolley, cage, pallet box or roll container is a tracked
asset: home plant, capacities, purchase cost, useful life, service
interval. Its location is exactly one of plant / customer /
vehicle / supplier (unknown only when lost), and every move is a
movement row with its load.

```console
linenloop supply-chain trolley-add --code TRL-1 --kind cage \
  --home-plant NORTH --name "Cage 1" --capacity-pieces 200 \
  --capacity-grams 300000 --purchase-cost 450.00 \
  --acquired-on 2026-01-15 --useful-life-months 60 \
  --service-interval-days 90
linenloop supply-chain trolley-move TRL-1 --to-kind customer \
  --at 2027-02-01T08:00 --load-pieces 150 --load-grams 97500 \
  --customer HTL-01
linenloop supply-chain trolley-overdue \
  --as-of 2027-02-20T08:00 --days 14
linenloop supply-chain trolley-census --as-of 2027-02-15
```

Loads are capped by capacity; a damaged trolley moves only to a
plant. Loss is declared with a reason (`trolley-advance ... lost`),
recovery names plant and condition (`found`), and write-off or
retirement charges straight-line book value in integer cents.
Maintenance (`maintenance-schedule`, `maintenance-advance`)
starts only with the trolley at a plant and completes with an
explicit cost and resulting condition; a service resets the
service clock, an inspection stamps its own date. The census
counts by kind/status/location, values the fleet (lost assets
separately), and lists maintenance due; `trolley-overdue` names
trolleys at customers too long plus every lost trolley (exit 1).

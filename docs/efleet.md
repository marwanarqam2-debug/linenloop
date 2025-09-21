# Electric fleet and route carbon

The `efleet` command group electrifies the fleet the plant
already runs: vehicles and routes keep their own records, plants
are the depots. What this round adds is the layer none of those
carry — an EV registry keyed to a vehicle code, depot chargers,
time-of-use tariffs, metered charging sessions, charge plans
checked against the next departure and a peak-load cap, battery
health, route plans compared by energy and carbon, and driver
assignments scored for wellbeing.

Units are exact integers, named in the flags: energy in
watt-hours (`--battery-wh`), power in watts (`--max-power-w`),
distance in metres, carbon in grams, money in USD cents, rates
in cents or grams per kWh (`--cents-per-kwh`), state of charge
and health in basis points. A session cost is one exact division
— watt-hours × cents-per-kWh ÷ 1000 — rounded once, half away
from zero, so a charge is reproducible to the cent from the
command line. Nothing here drives a charger or pays a bill:
sessions and plans are the record, for operations and invoicing
elsewhere.

## Registry and chargers

An EV record electrifies one existing vehicle; a vehicle carries
at most one live EV record. Battery capacity is nameplate
watt-hours with the usable window stated separately — charge
planning works in usable energy, battery health against
nameplate. A charger sits at a plant, states its connector
(`ccs`, `chademo`, `type2`, `type1`) and peak power, and may
carry the depot peak-load cap (`--peak-cap-w`) that charge plans
must respect.

```bash
linenloop --actor sam efleet ev-add --code EV-1 --vehicle VAN-1 \
  --name "Electric van one" --connector ccs --battery-wh 60000 \
  --usable-wh 54000 --rated-range-m 200000 \
  --consumption-wh-per-km 270 --max-charge-w 50000
linenloop --actor sam efleet ev-status EV-1 --status active
linenloop --actor sam efleet charger-add --code CH-1 --plant NORTH \
  --name "Depot fast charger" --connector ccs --max-power-w 50000 \
  --bays 2 --peak-cap-w 60000
linenloop --actor sam efleet charger-status CH-1 --status active
linenloop efleet compatibility --ev EV-1 --charger CH-1
```

`compatibility` exits 1 when the connectors mismatch; the
effective power is the lower of vehicle and charger limits.

## Tariffs and sessions

A tariff is a time-of-use window — which may wrap midnight, as
night rates do — with a price and a grid carbon intensity,
effective-dated. Two active tariffs may not claim the same
minute on overlapping dates, so the rate in force at a session
start is unambiguous.

```bash
linenloop --actor sam efleet tariff-add --code NIGHT \
  --name "Night rate" --window-start 22:00 --window-end 06:00 \
  --cents-per-kwh 12 --carbon-g-per-kwh 200 --effective-from 2027-01-01
linenloop --actor sam efleet tariff-status NIGHT --status active
linenloop --actor sam efleet session-record --code SES-1 --ev EV-1 \
  --charger CH-1 --started-at 2027-06-01T23:00 \
  --ended-at 2027-06-02T00:00 --meter-start-wh 100000 \
  --meter-end-wh 127000 --start-soc-bps 2000 --end-soc-bps 7000
linenloop efleet charge-quote --ev EV-1 --charger CH-1 \
  --energy-wh 27000 --at 2027-06-01T23:30
linenloop efleet charging-report \
  --period-start 2027-06-01 --period-end 2027-06-30
```

A session records meter readings, never a typed-in energy:
energy is the meter delta (27 kWh above, 324c and 5400 g at the
night tariff), and a session whose implied average power exceeds
what vehicle and charger allow is refused as a metering error.
Recording a session updates the EV's current state of charge;
`session-void` excludes a session from reports.

## Charge planning

A plan states the charge an EV must reach by a departure moment
(usually its next route), the window available, and the power it
may draw: the lower of vehicle and charger limits, further
capped by the depot peak cap. Needed energy and minutes are
ceiling arithmetic, and feasibility is stated on the plan —
`plan-add` exits 1 for an infeasible plan, which can be drafted
and inspected but not confirmed. Confirming re-checks the peak
cap against overlapping confirmed plans on the same charger and
refuses a second confirmed plan for the same EV in the window.

```bash
linenloop --actor sam efleet plan-add --code PL-1 --ev EV-1 \
  --charger CH-1 --planned-start 2027-06-02T04:00 \
  --departure-at 2027-06-02T06:00 --current-soc-bps 2000 \
  --target-soc-bps 8000 --route RT-1
linenloop --actor sam efleet plan-confirm PL-1
linenloop efleet plan-board --on 2027-06-02
linenloop --actor sam efleet plan-complete PL-1
```

20% → 80% of 54 kWh usable is 32.4 kWh; at 50 kW that is 39
minutes, so the latest start for a 06:00 departure is 05:21.
`plan-board` shows the day's departures and peak confirmed load,
exiting 1 when any plan is infeasible. Completing a plan updates
the EV's state of charge to the target.

## Battery health

A check measures remaining capacity at an odometer reading;
state of health is that capacity in basis points of nameplate,
derived on write. A pack under 80% health is flagged on the
check itself.

```bash
linenloop --actor sam efleet battery-record --code BC-1 --ev EV-1 \
  --checked-on 2027-06-01 --odometer-m 10000000 --capacity-wh 57000
linenloop efleet battery-report --ev EV-1
linenloop efleet battery-fleet
```

`battery-report` compares first and latest checks — health and
watt-hours lost, and the loss rate per 10,000 km as one exact
division — and exits 1 when the pack is flagged.
`battery-fleet` bands the latest check per EV (good / watch /
replace) in one query.

## Route carbon

A route plan prices one way of running a route on one EV:
energy is distance × consumption as one exact division, carbon
and cost follow from the named tariff, and the share of usable
battery consumed is stated with a within-range flag
(`route-plan-add` exits 1 out of range). Plans sharing a
`--group` are alternatives for the same work; one may be marked
`--baseline`.

```bash
linenloop --actor sam efleet route-plan-add --code RP-BASE \
  --group GRP-1 --ev EV-1 --tariff DAY --distance-m 120000 \
  --route RT-1 --baseline
linenloop --actor sam efleet route-plan-add --code RP-ALT \
  --group GRP-1 --ev EV-1 --tariff NIGHT --distance-m 100000
linenloop efleet route-compare --group GRP-1
linenloop --actor sam efleet route-plan-select RP-ALT
linenloop efleet carbon-report
```

`route-compare` ranks the group's live plans by carbon and
reports the best plan's saving against the baseline in grams,
cents and basis points, exiting 1 when there is no saving.
Selecting a plan rejects the group's other live plans, so a
group never claims two winners; `carbon-report` totals selected
plans and their saving over baselines.

## Driver wellbeing

An assignment records one driver's shift — optionally tied to a
route and an EV by code — with break and driving minutes. Night
minutes (22:00–06:00) are derived from the shift window, never
typed in. Compliance rules are stated constants: a shift over
ten hours, driving over four and a half hours without a
45-minute break, or more than four night hours each name a
violation (`long_shift`, `break`, `night`) on the record.

```bash
linenloop --actor sam efleet assignment-record --code AS-1 \
  --driver DRV-1 --shift-start 2027-06-02T06:00 \
  --shift-end 2027-06-02T14:00 --route RT-1 --ev EV-1 \
  --break-minutes 45 --driving-minutes 300
linenloop efleet wellbeing-report --driver DRV-1 \
  --period-start 2027-06-01 --period-end 2027-06-30
linenloop efleet wellbeing-fleet \
  --period-start 2027-06-01 --period-end 2027-06-30
```

The period report adds what one shift cannot show: totals,
night-shift count, longest shift, and rest gaps under eleven
hours between consecutive shifts. Both reports exit 1 when
non-compliant. `overview --as-of DATE` digests readiness —
live EVs and chargers, infeasible plans, flagged packs, the
week's energy, cost, carbon and violations — exiting 1 when not
ready.

## Wiring notes (integrator)

Schema v61 (`EFLEET_MIGRATIONS`), export v56
(`export_spec_efleet.TABLES`), health `efleet_checks`, CLI group
`efleet` (39 leaves). The eight coded tables (`efleet_evs`,
`efleet_chargers`, `efleet_tariffs`, `efleet_sessions`,
`efleet_charge_plans`, `efleet_battery_checks`,
`efleet_route_plans`, `efleet_assignments`) must join the coded
table allowlist in `records_tables.py`, as the market tables
did; renumber schema/export if earlier rounds land first.

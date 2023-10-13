# Energy and utilities optimisation

The `energy` group prices what the plant consumes and models how to
consume less of it. Everything is exact integer arithmetic:
milli-kWh, milli-kW, millicents per kWh, litres, deci-degrees
Celsius, basis points, money in USD cents. Rounding is half-up,
once, at the final division.

## Tariffs

A tariff (`energy tariff-add`) carries time-of-use bands
(`energy tariff-band`), a demand charge in millicents per kW of
peak interval demand, and a standing charge per day. Bands are
weekday-masked (`daily`, `weekdays`, `weekend`, or `mon,wed,fri`)
and never wrap midnight — an overnight cheap rate is two bands
(`22:00–24:00` and `00:00–06:00`). Overlapping bands are refused.
`energy tariff-coverage` reports unpriced minutes exactly and exits
1 while any remain; activation requires full-week coverage. Draft
tariffs can be billed (that is the what-if); retired ones cannot.

Billing splits each meter interval at band boundaries and
midnights, allocating milli-kWh by minutes with largest-remainder
conservation, then prices each band once. Demand is the peak
interval-average power, so a spike inside a long cumulative-reading
interval is averaged away — the honest limit of the meter data.
`energy tariff-compare` bills historical meter intervals under two
tariffs and persists the comparison; `energy tariff-bill` bills one
tariff without persisting. Demand ratchets, price escalation and
cheapest-window search are available in the domain API
(`bill_with_ratchet`, `escalated_bill`, `cheapest_window`).

## Load shifting

`energy shift-plan` moves constant-power wash jobs within their
windows (earliest start, latest finish, duration, power, baseline
start) against a tariff's per-minute prices plus the demand charge
on peak concurrent load, optionally under a capacity cap. Small
instances are solved exactly; larger ones by regret-ordered greedy
placement plus single-job local search. The operator's baseline
schedule is always evaluated as a candidate, so a plan is never
worse than doing nothing. Jobs are given as
`CODE=HH:MM,HH:MM,minutes,milli-kW,HH:MM` separated by semicolons.
Carbon-aware shifting adds a carbon price to band prices
(`carbon_adjusted_prices`) so money and emissions trade at a stated
rate.

## Heat recovery

`energy heat-add` registers an exchanger (effectiveness in basis
points, fouling derate, capex, opex); `energy heat-assess` runs the
effectiveness method: maximum transferable heat is set by the
smaller daily flow, recovered heat is the effectiveness fraction of
it, and displaced boiler fuel is grossed up by boiler efficiency.
Payback is whole months (ceiling), NPV discounts with exact
rationals. An assessment that never pays back exits 1. Sensitivity
tables, required-effectiveness inversion, NTU conversion and
heat-pump upgrade modelling are in the domain API.

## Water reuse

`energy tank-add` registers a rinse-water reclaim tank (capacity,
reclaim fraction, treatment removal, quality ceiling in
milli-mg/L); `energy water-simulate` day-steps the tank mass
balance. Contaminant mass is tracked in milli-mg so concentration
never floats. When the tank would breach its ceiling, blowdown
dumps and fresh-refills exactly enough to return to the ceiling,
and that freshwater is charged against savings — a dirty loop can
cost water, and the report says so. Overflow and blowdown exit 1.
Steady-state concentration, reclaim sensitivity and capacity
recommendation are in the domain API.

## Demand response

`energy dr-create` records a curtailment commitment (kW, window,
incentive and penalty in millicents per kWh). Events move
scheduled → notified → active → settled (or cancelled before
activation). Settlement compares actual consumption against a
baseline — supplied, or the mean of the same clock window on prior
days from cumulative meter readings, skipping days without
bracketing readings. Incentive pays on curtailed energy up to the
commitment; shortfall is charged at the penalty rate; net can be
negative and is recorded as a payable. Settling short of commitment
exits 1. Baseline caps and same-day adjustment guards are in the
domain API.

## Carbon abatement

`energy measure-add` registers measures (capex, opex, lifetime,
abatement kg/year, energy saved); `energy curve` annualises capex
with a capital recovery factor at the run's discount rate, nets off
energy savings, and ranks by marginal abatement cost in cents per
tonne — negative for measures that pay for themselves. The curve
walks cumulative abatement, selects greedily to a target, and
reports the marginal cost of the last tonne needed; missing the
target exits 1. Selection is greedy by MAC (optimal for the curve
as drawn, fractional measures aside); an exact budget knapsack,
carbon-price read-off and interaction discounting are in the
domain API.

## Profiles, audit and scenarios

`energy profile` builds an hour-of-week load shape from meter
intervals with peak/average demand, load factor and night share;
`energy forecast` replays that shape, labelled as a replay.
`energy audit` turns recorded data into findings (unpriced tariff
minutes, never-payback heat runs, blowdown, weak demand-response
performance, proposed abatement) and exits 1 on warnings or
failures. `energy scenario` annualises a named set of persisted
runs — shift plans, heat assessments, water simulations, settled
events — with every component itemised back to its run.
`energy summary`, `energy savings`, `energy plant-report` and
`energy batch-costs` aggregate the recorded estate.

## Exit codes

0 answered, 1 negative answer (coverage gaps, never-payback heat,
overflow/blowdown, shortfall settlement, missed abatement target,
audit warnings), 2 unusable input or missing references — the
usual contract.

# Smart plant

The `smart-plant` command group is the condition-monitoring layer
over the plant floor: a sensor registry with calibration, file-based
telemetry ingestion, time-series rollups, threshold alerts,
rule-based predictive maintenance with work-order generation, and a
digital twin of plant flow with bottleneck and what-if analysis. It
sits beside the existing machine, meter and OEE records and reads
them; it does not replace them.

Every measured quantity is an integer count of milli-units of the
sensor kind's canonical unit: `72500` is 72.5 degC, `4250` is
4.25 mm/s of vibration. Floats are refused at every boundary, in
files as in flags, so no binary rounding decides whether a
threshold was crossed. No float is stored anywhere in the schema:
rollups keep exact integer count/sum/min/max, means and trend
slopes are rounded once at the final division, utilisation is basis
points, and work-order money is integer USD cents. Timestamps are
naive local `YYYY-MM-DDTHH:MM:SS` moments — the plant clock the
gateway stamped. Exit 1 is the negative answer: calibration
overdue, an import with row failures, a series with gaps, new
alerts, a model due or overdue, a twin shortfall, an overview with
issues. Exit 2 is unusable input.

Honest limits: ingestion is file-based because that is what plant
gateways export; there is no socket listener pretending to be a
historian, and nothing here controls a machine. Predictive
maintenance is three named rules (threshold, trend, run-hours), not
a machine-learning model, and every assessment states the rule and
figures behind it. The twin is a linear flow model whose rates the
operator records; its answers are exact arithmetic over that model,
not a simulation of physics.

## Sensors and calibration

A sensor registers against a plant and usually the machine it
watches (which must be in that plant). Its kind — `temperature_c`,
`vibration_mm_s`, `pressure_kpa`, `humidity_pct`, `current_a`,
`flow_l_min`, `ph`, `concentration_ppm`, `run_hours` — fixes the
canonical unit and the hard physical range; the operator states a
plausible operating range inside it, the nominal sample interval,
and the linear calibration (gain in basis points, offset in
milli-units) applied to raw readings at ingest.

```bash
linenloop --actor sam smart-plant sensor-add --code TEMP-1 \
  --plant NORTH --machine W-1 --name "Washer bath temperature" \
  --kind temperature_c --min-value-milli 0 --max-value-milli 120000 \
  --sample-interval-seconds 3600 --calibration-due-on 2027-06-01
linenloop smart-plant sensor-list --kind temperature_c
linenloop smart-plant sensor-show TEMP-1
```

Calibration is a recorded event, not an edit: state a reference
value and what the sensor reported for it. The drift of the
currently-calibrated reading is computed exactly and the offset
shifts by that drift, so the same raw value would now read the
reference. Drift beyond the stated tolerance is a failed
calibration and marks the sensor degraded until a passing one;
past readings keep the value they were ingested with.

```bash
linenloop --actor sam smart-plant calibration-record --sensor TEMP-1 \
  --on 2027-03-02 --reference-milli 60000 --observed-milli 61500 \
  --tolerance-milli 2000 --interval-days 180
linenloop smart-plant calibration-list --sensor TEMP-1
linenloop smart-plant calibration-due --as-of 2027-06-01
```

Here the drift is +1500 milli-degC, the offset moves to -1500, and
calibration falls due again on 2027-08-29. Sensors with no due date
recorded are reported separately from overdue ones: an unknown
calibration state is not a current one.

## Telemetry ingestion

Gateways export files. CSV carries a header row
`sensor_code,observed_at,value_milli` with an optional `quality`
column (`good` or `suspect`); JSON is a list of objects with the
same keys, or an object wrapping them under `readings`. Each import
is one coded batch in one transaction: good rows commit, bad rows
are recorded as typed failures with row number and raw text —
`unknown_sensor`, `bad_timestamp`, `bad_value`, `out_of_range`,
`duplicate_conflict`, `sensor_retired`, `bad_quality`,
`missing_field`, `bad_row` — and the batch counters mirror the
outcome exactly. A partial import exits 1 while still printing
what landed.

Dedupe is by (sensor, timestamp): re-importing the same file is a
counted no-op, while the same timestamp with a different raw value
is a conflict failure for a human to resolve, never
last-write-wins. Rows older than the sensor's latest reading are
accepted and flagged late, because gateways buffer and flush out
of order; rollups rebuild on demand, so late data lands in its
bucket. Readings snapshot the calibrated value at ingest alongside
the raw value. Suspect readings are stored and counted but excluded
from aggregates, alerts and trends — visibly, never silently.

```bash
linenloop --actor sam smart-plant import-file --code IMP-1 \
  --path gateway-2027-03-01.csv
linenloop smart-plant import-show IMP-1
linenloop smart-plant import-failures IMP-1
linenloop --actor sam smart-plant reading-add --sensor TEMP-1 \
  --observed-at 2027-03-01T09:00:00 --value-milli 72500
linenloop smart-plant reading-list --sensor TEMP-1
```

## Rollups and series statistics

Hour and day buckets store sample count, sum, min, max and mean of
the good readings in the bucket, plus the suspect count. Building
a range deletes and recomputes its buckets, so rebuilding is
idempotent and late readings are absorbed. Window statistics are
exact: median and nearest-rank p95 on the sorted values, population
standard deviation from the exact integer variance, and a gap
analysis against the sensor's nominal interval (missed samples and
completeness in basis points). Gaps exit 1.

```bash
linenloop --actor sam smart-plant rollup-build --sensor TEMP-1 \
  --bucket-kind day --starts-at 2027-03-01T00:00:00 \
  --ends-at 2027-03-02T00:00:00
linenloop smart-plant rollup-list --sensor TEMP-1 --bucket-kind day
linenloop smart-plant series-stats --sensor TEMP-1 \
  --starts-at 2027-03-01T00:00:00 --ends-at 2027-03-01T04:00:00
```

Hourly readings of 60/62/64/66 degC roll up to count 4, sum 252000,
mean and median 63000, standard deviation 2236 milli-degC.

## Alerts

A rule watches one sensor: when the stated number of consecutive
good readings breach the comparator against the threshold, an alert
is raised at the sustaining reading. A gap longer than twice the
nominal interval breaks the run — three breaches spread over a
silent weekend are not a sustained condition. Evaluation is
idempotent (alerts are unique by rule and trigger instant), so it
can run on a schedule; late readings that complete a run in the
past raise their alert with the historical trigger time. Nothing
auto-resolves: acknowledgement and resolution are named acts.

```bash
linenloop --actor sam smart-plant rule-add --code TEMP-HI \
  --sensor TEMP-1 --name "Bath too hot" --comparator above \
  --threshold-milli 90000 --sustain-samples 2 --severity critical
linenloop --actor sam smart-plant alert-evaluate
linenloop smart-plant alert-list --status open
linenloop --actor sam smart-plant alert-status AL1-20270301020000 \
  --status acknowledged --at 2027-03-01T03:00:00
```

## Predictive maintenance and work orders

Three model kinds, each stating its inputs. `threshold` compares
the latest good reading with a limit, with a watch band inside the
last tenth of the plausible span. `trend` fits an exact
least-squares slope over the last window of good readings and
projects it to the threshold, estimating remaining hours and the
crossing moment. `run_hours` measures a run-hours counter against
a service interval since the last recorded service, optionally also
against a rated life. Bands are `ok`, `watch`, `due`, `overdue`;
a model with no good readings refuses assessment rather than
guessing.

```bash
linenloop --actor sam smart-plant model-add --code VIB-TREND \
  --machine D-1 --name "Bearing wear trend" --kind trend \
  --sensor VIB-1 --threshold-milli 8000 --window-samples 5 \
  --warn-remaining-hours 168 --estimated-cost 450.00
linenloop smart-plant remaining-life VIB-TREND
linenloop --actor sam smart-plant assess --code ASM-1 \
  --model VIB-TREND --assessed-at 2027-03-05T12:00:00
```

Daily vibration readings of 4000, 4500, 5000, 5500, 6000
milli-mm/s give a slope of exactly 500 per day; against an 8000
threshold the model estimates 96 remaining hours, crossing
2027-03-09, band `due`.

Work orders generate from a model's live evaluation and are refused
while the band is `ok` — the plant does not need a ticket saying
nothing is wrong. Priority follows the band (overdue critical, due
high, watch normal), the estimate comes from the model, and one
open work order per model is the limit. Completing a run-hours
work order resets the model's service baseline to the counter's
latest reading, so the next interval runs from the service
actually performed.

```bash
linenloop --actor sam smart-plant work-order-generate --code WO-1 \
  --model VIB-TREND --due-on 2027-03-08
linenloop smart-plant work-order-list --status open
linenloop --actor sam smart-plant work-order-status WO-1 \
  --status completed --on 2027-03-07 --actual-cost 430.00
```

## Digital twin

The twin is a linear flow per plant — intake, sort, wash, extract,
dry, iron, fold, pack, dispatch — each node stating a rate in
pieces per hour per machine, how many machines run it, and its
buffer. Sequence orders the flow and is unique per plant. Links
record transfer minutes and the share of flow taking that edge; a
link must run forward in sequence (cycles are unrepresentable) and
shares out of a node may not exceed the whole flow. Offline nodes
leave the chain; retired nodes leave the twin.

Capacity arithmetic is deliberately small enough to audit: a node's
capacity is rate times machines, effective plant capacity is the
minimum along the chain (the bottleneck), throughput is demand
capped at that minimum, utilisation is demand over capacity in
basis points, queue wait is queued pieces over capacity ceilinged
to minutes, and lead time is total wait plus transfer minutes. A
snapshot freezes one evaluation with observed queues; bottleneck
analysis ranks stages at a stated demand with headroom; what-if
applies machine-count and rate changes in memory only and reports
before/after.

```bash
linenloop --actor sam smart-plant twin-node-add --code IRON \
  --plant NORTH --name Iron --stage iron --sequence 4 \
  --rate-pieces-per-hour 400 --machines-count 2 --buffer-pieces 500
linenloop --actor sam smart-plant twin-link-add --from-node DRY \
  --to-node IRON --transfer-minutes 15
linenloop smart-plant twin-node-list --plant NORTH
linenloop smart-plant twin-bottleneck --plant NORTH \
  --demand-pieces-per-hour 900
linenloop smart-plant twin-what-if --plant NORTH \
  --demand-pieces-per-hour 900 --add-machines IRON=1
linenloop --actor sam smart-plant twin-snapshot --code SNAP-1 \
  --plant NORTH --taken-at 2027-03-01T08:00:00 \
  --demand-pieces-per-hour 900 --queues WASH=240,IRON=400
linenloop smart-plant twin-snapshot-show SNAP-1
```

With SORT 2000, WASH 1200, DRY 1000, IRON 800 and PACK 1500 pieces
per hour, demand of 900 bottlenecks at IRON with a shortfall of
100 and utilisation 11250 bps; one more ironer moves the
bottleneck to DRY at 1000 and clears the shortfall. Queues of 240
at WASH and 400 at IRON wait 12 and 30 minutes; with 35 minutes of
transfers the snapshot lead time is 77 minutes at 640 pieces of
work in progress.

## Overview

One digest answers "is anything wrong": sensors by status,
calibration overdue and unknown, open alerts by severity, models by
live risk band (no-data models counted as unknown, never assumed
ok), work orders open and overdue, and the latest import batch.

```bash
linenloop smart-plant overview --as-of 2027-03-10T00:00:00
```

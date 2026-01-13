# SPC: control charts, capability, measurement systems, supplier quality

Quality I inspected lots and recorded defects. This round asks the
prior questions: is the process stable, is it capable, can the gauge
be trusted, and are suppliers improving? Everything is exact:
measurements are integer milli-units (12500 is 12.500 of the chart's
unit), money integer USD cents, ratios basis points, capability
indices milli-index units (1330 is 1.330). Means and variances are
exact fractions; every stored square root — a sigma, an index, a
gauge R&R percentage — is rounded once by integer comparison of
squares, never through a float, so the same readings always produce
the same stored result. Dates decisions depend on are explicit;
nothing reads the clock. Process, supplier and operator references
are coded strings, so these records stand independent of the
operational data they summarise.

## Gauges and calibration certificates

A gauge records its resolution and the tolerance it must
discriminate; the 10:1 rule is enforced at registration (resolution
at most a tenth of tolerance). Each calibration certificate records
as-found and as-left error, expanded uncertainty, laboratory, due
date, cost, and the gauge R&R study that qualified the gauge — the
linkage that makes the record auditable, checked to name the same
gauge. A passing certificate whose as-left error exceeds tolerance
is refused. A failed certificate quarantines the gauge; a later pass
or adjustment returns it to service. `spc cal-due --as-of DATE`
lists active gauges overdue or due within a window, worst first,
counting a gauge with no certificate at all as overdue (exit 1).

## Control charts and Nelson run rules

A chart watches one characteristic of one process, optionally
through a named gauge and against specification limits. Variables
charts take fixed-size subgroups (size one is an individuals chart);
p-charts take defect counts over inspected quantities. Subgroups
first accumulate as a Phase I baseline (`chart-status CODE
baseline`). Freezing is a second-person act — limits set by the
person judged by them are not limits — and needs at least five
baseline subgroups and an active gauge. Centre and sigma come from
the baseline exactly: pooled within-subgroup variance, or overall
variance for individuals; limits are centre ± 3 sigma of the mean,
stored as integers. For a p-chart the baseline defect fraction is
stored exactly and limits vary with sample size.

Monitoring subgroups are judged by the eight Nelson rules: beyond
3 sigma; run of nine on one side; trend of six; alternating
fourteen; two of three in zone A; four of five in zone B or beyond;
fifteen in zone C; eight beyond zone C on both sides. Zone
membership compares the exact subgroup mean (sum over count) with
centre ± whole multiples of the frozen sigma of the mean; boundaries
belong to the inner zone and a point on the centre line breaks a
run. P-charts apply the beyond-limits test (compared by squares, so
no float decides) and the run-of-nine test. Every firing rule is a
stored signal row; `subgroup-add` exits 1 when any rule fires, and
`chart-show` nests subgroups and signals.

## Capability studies

A study records Cp/Cpk (within-subgroup sigma: what the process
could do) beside Pp/Ppk (overall sigma: what it did), so long-term
drift is the visible gap. Readings come directly as subgrouped
milli-units (`--readings "1,2,3;4,5,6"`, subgroups split by `;`) or
are lifted from a chart's subgroups in a period, taking the
specification from the chart. The readings travel with the study, so
indices can be recomputed and audited. Observed ppm beyond
specification is exact. Verdict: Cpk ≥ 1.330 capable, ≥ 1.000
marginal, below that not capable; `capability-add` exits 1 unless
capable. Approval is second-person.

## Measurement system analysis

Gauge R&R is the crossed design — parts × operators × trials,
balanced, at least 2×2×2 — analysed by ANOVA variance components
kept as exact fractions: repeatability (equipment), reproducibility
(operator plus interaction), part-to-part and total. Negative
components floor at zero. Stored results are the component sigmas,
gauge R&R as basis points of study variation and of tolerance (6
sigma over tolerance), and the number of distinct categories,
`floor(1.41 × sigma_part / sigma_grr)`, capped at 99. AIAG verdict
bands: under 10% acceptable, 10–30% marginal, over 30%
unacceptable, the worse of the study and tolerance shares deciding.
`msa-analyse` exits 1 unless acceptable; approval is second-person.

Bias and linearity measure reference standards spanning the range.
Bias per level is mean reading minus reference; linearity is the
slope of bias against reference (stored slope is basis points of
unity) times the reference span. Least squares is exact. Verdict
bands mirror R&R — bias and linearity each within 10% of tolerance
acceptable, 30% marginal — or `unrated` when no tolerance is stated,
so the numbers stand without a band to hide behind.

## Supplier audits and scorecards

An audit scores sections earned-over-possible; the score is basis
points graded A (≥90%) to D (<70%), but critical findings cap the
grade: one means no better than C, three or more mean D. Closing is
second-person and requires a corrective action when findings or
grade demand it. A scorecard is the periodic counterpart: lots,
units, defects as exact ppm, deliveries on time, and optionally the
period's closed audit for that supplier. Quality blends lot
acceptance and unit defect-free rates; the composite weights quality
50%, delivery 30%, audit 20%, renormalising over quality and
delivery alone when no audit closed — an absent audit is not a zero.
One scorecard per supplier per period; finalising is second-person;
grade D exits 1.

## Nonconformances and trending

An NCR records source (incoming, process, customer, audit),
supplier and/or process, defect category, severity, quantity
affected and cost. It moves open → containment → corrective →
closed; closing needs a root cause and a second person. The Pareto
report ranks categories in a period by count with shares apportioned
by largest remainder to sum to exactly 10000 basis points, plus
quantity and cost per category. The monthly trend shows counts,
quantity, cost and closures per month and flags recurrence: a
category/supplier pair appearing three or more times is systemic,
not bad luck.

## Overview and health

`spc overview --as-of DATE` digests active and baseline charts,
recent signals, quarantined and out-of-calibration gauges, failed
measurement studies, not-capable processes, open audits, draft
scorecards and open or overdue NCRs with their cost. It is ready
(exit 0) exactly when no gauge in service is out of calibration, no
NCR is past due and no scorecard sits in draft — process signals are
information, not unreadiness. Doctor checks mirror the write-time
invariants: frozen-limit identity and second-person freezing,
subgroup sums/means/ranges against readings, signal counts, index
ordering and verdict bands, AIAG bands, audit-score and
scorecard-composite reconciliation, and second-person closures
throughout.

# People II: apprenticeships, wellbeing, shift patterns, fair overtime

People I registered staff, training courses and roster shifts, and
the workforce round assessed skills against requirements and priced
the cheapest overtime cover. This round is the development layer
above them: apprenticeship programmes with mentors, milestones and
graded assessments; wellbeing programmes with participation,
exactly scored surveys and absence linkage; shift-pattern templates
judged by fatigue and rest rules and optimised for coverage and
fairness; and overtime allocated to equalise worker totals rather
than to minimise cost. Everything is exact: money integer USD
cents, ratios basis points, durations whole minutes, variances
milli-units. Worker references are coded strings (the staff code
where one exists), so these records stand independent of the
operational register they summarise. Dates decisions depend on are
explicit; nothing reads the clock.

## Apprenticeship programmes, cohorts and mentors

A programme states the standard: trade, level, duration, the
off-the-job training share, how many apprentices one mentor may
carry, and the pass mark. Milestones are its weighted steps;
weights must sum to exactly 10000 basis points before activation,
and milestones are fixed once the programme leaves draft. A cohort
is one intake with capacity and dates; enrolment derives the
expected end date from the programme duration. A mentor is a
qualified worker with a mentee cap; assignment checks trade match,
the mentor's cap and the programme ratio, and nobody mentors
themselves.

## Assessments, progress and completion

An assessment scores one apprentice against one milestone; the
outcome follows the programme pass mark, and the assessor is never
the apprentice's own mentor. Resits are new attempts and the
latest recorded attempt counts; voiding is a second-person act.
Progress is exact: passed milestone weight, the weighted score
over attempted milestones, and the off-the-job ratio from logged
minutes. Completion is guarded by all three -- every milestone
passed, the off-the-job target met, a mentor of record -- and
stamps the grade band (distinction, merit, pass) the weighted
score earns. `apprentice-progress` exits 1 while an apprentice is
not yet completion-eligible, and a failed assessment exits 1.

## Wellbeing programmes, initiatives and participation

A wellbeing programme is a budgeted, dated commitment; an
initiative is one scheduled session inside its dates and budget;
participation records who attended and for how long, against
capacity. The summary reports unique participants against target,
spend against budget, and cost per participant -- the denominator
every later claim is judged against.

## Surveys with exact dimension scoring

A survey is weighted questions on a fixed scale, grouped into
dimensions, some reverse-scored so agreement is not always the
healthy answer. Each answer normalises exactly --
`(value - 1) / (scale - 1)`, mirrored for reverse items -- and a
respondent's total is the weighted mean in basis points, rounded
once from the exact fraction. One response per worker. Closing is
second-person and freezes the respondent count, the mean and one
summary row per dimension; `survey-close` exits 1 when the mean is
below half scale.

## Absence linkage

Absence analytics already reports Bradford factors from the
operational record. This round answers the evaluation question:
did workers who actually participated absence less than those who
did not, over the same period? The input is a frozen period
snapshot per worker (scheduled days, absence days, spells); the
report splits it by attended participation and gives each group's
absence rate, spells per worker, the difference and the relative
reduction, with both group sizes travelling with every rate. It
reports association, not causation, and exits 1 when either group
is empty or participants absented more.

## Shift-pattern templates, fatigue and rotation rules

A pattern is a repeating cycle of early, late, night and rest
slots (`E,E,L,L,N,N,R,R`, each work slot optionally
`kind:start:duration` in minutes) plus its rules: longest run of
work days, shortest rest between shifts (eleven hours by default),
longest run of nights, average weekly minutes. Derived quantities
are computed over the cycle treated as circular: work and rest
days, nights, weekend work against the anchor weekday, longest
runs, minimum rest, and a transparent fatigue score -- nights,
early starts, late finishes, long shifts, long runs and quick
returns each contribute stated points. A pattern with violations
cannot activate; `pattern-evaluate` names them and exits 1.

## Pattern optimisation

A run asks which active pattern, staffed by a team spread over
its rotation offsets, best covers stated daily early, late and
night demand over a horizon. Offset distributions are searched
exactly by enumerating every composition of the team when that
space is small, otherwise by deterministic local search from the
even distribution. The objective is stated: coverage shortfall
dominates, then surplus, then the variance of nights and weekend
work across the team (fairness), then fatigue points. Feasible
means zero shortfall, no rule violations and fatigue within the
run's cap; adopting the winner is second-person, and an infeasible
run exits 1. This chooses the template; rostering still assigns
named staff to shifts.

## Fair overtime allocation

A round allocates a fixed pool of overtime minutes to equalise
resulting totals: each worker carries a rolling prior total, a cap
and an hourly rate, and the pool is water-filled minute by minute
to whoever's total is currently lowest, ties by worker code -- the
lexicographically fairest distribution caps allow, computed
exactly. Ineligible workers (entries prefixed `!`) receive
nothing, and a pool that cannot fit under the caps is refused.
The round reports spread, variance and the Gini coefficient over
resulting totals beside exact cost; `overtime-fairness` aggregates
allocated rounds over a period per worker.

## Overview and health

`people2 overview --as-of DATE` digests apprentices in training,
completion-eligible and past expected end, mentors at cap,
wellbeing programmes and open surveys, active and violating
patterns, unadopted or infeasible optimisation runs, and allocated
overtime with its cost. It is ready (exit 0) exactly when no
apprentice is past expected end still in training, no survey is
open past its close date, and no optimisation run found no
feasible pattern. Doctor checks mirror the write-time invariants:
milestone weights, assessment outcomes and mentor segregation,
budget and capacity, survey closure reconciliation, pattern
metrics against slots, optimisation best-candidate identity, and
overtime sums, caps and eligibility.

## Worked example

```bash
linenloop --db plant.db init
linenloop --db plant.db --actor sam people2 programme-add --code PRG-1 --name "Laundry operative" --trade laundry --duration-weeks 52
linenloop --db plant.db --actor sam people2 milestone-add --code MS-1 --programme PRG-1 --name "Wash hall basics" --sequence 1 --due-week 13 --weight-bps 4000
linenloop --db plant.db --actor sam people2 milestone-add --code MS-2 --programme PRG-1 --name "Endpoint assessment" --sequence 2 --due-week 52 --weight-bps 6000 --kind endpoint
linenloop --db plant.db --actor sam people2 programme-status PRG-1 --status active
linenloop --db plant.db --actor sam people2 cohort-add --code COH-1 --programme PRG-1 --name "2027 intake" --starts-on 2027-01-04 --ends-on 2028-01-03 --capacity 10
linenloop --db plant.db --actor sam people2 cohort-status COH-1 --status recruiting
linenloop --db plant.db --actor sam people2 mentor-add --code MEN-1 --worker SUP-1 --name "Sue Supervisor" --trade laundry --qualified-on 2026-06-01 --max-mentees 2
linenloop --db plant.db --actor sam people2 apprentice-enrol --code APP-1 --cohort COH-1 --worker W-1 --started-on 2027-01-04 --mentor MEN-1
linenloop --db plant.db --actor sam people2 apprentice-hours APP-1 --off-job-minutes 1200 --on-job-minutes 4800
linenloop --db plant.db --actor sam people2 assessment-add --code ASM-1 --apprentice APP-1 --milestone MS-1 --assessed-on 2027-04-01 --assessor EXT-1 --score-bps 8000
linenloop --db plant.db --actor sam people2 assessment-add --code ASM-2 --apprentice APP-1 --milestone MS-2 --assessed-on 2027-12-01 --assessor EXT-1 --score-bps 9000
linenloop --db plant.db people2 apprentice-progress APP-1
linenloop --db plant.db --actor sam people2 apprentice-status APP-1 --status completed --on 2027-12-15
linenloop --db plant.db --actor sam people2 wellbeing-add --code WB-1 --name "Sleep well" --kind sleep --starts-on 2027-01-01 --ends-on 2027-06-30 --budget-cents 100000 --target-participants 4
linenloop --db plant.db --actor sam people2 wellbeing-status WB-1 --status active
linenloop --db plant.db --actor sam people2 initiative-add --code INI-1 --programme WB-1 --name "Sleep workshop" --kind workshop --scheduled-on 2027-02-01 --capacity 10 --cost-cents 20000
linenloop --db plant.db --actor sam people2 participation-add --initiative INI-1 --worker W-1 --minutes 60
linenloop --db plant.db --actor sam people2 participation-add --initiative INI-1 --worker W-2 --minutes 60
linenloop --db plant.db people2 wellbeing-summary WB-1
linenloop --db plant.db --actor sam people2 survey-add --code SUR-1 --name "Energy survey" --opens-on 2027-03-01 --closes-on 2027-03-31 --programme WB-1
linenloop --db plant.db --actor sam people2 survey-question-add --survey SUR-1 --sequence 1 --dimension energy --prompt "I feel rested"
linenloop --db plant.db --actor sam people2 survey-question-add --survey SUR-1 --sequence 2 --dimension energy --prompt "I feel exhausted" --reverse
linenloop --db plant.db --actor sam people2 survey-question-add --survey SUR-1 --sequence 3 --dimension sleep --prompt "I sleep well" --weight 2
linenloop --db plant.db --actor sam people2 survey-open SUR-1
linenloop --db plant.db --actor sam people2 survey-response-add --survey SUR-1 --worker W-1 --submitted-on 2027-03-10 --answers 5,1,4
linenloop --db plant.db --actor sam people2 survey-response-add --survey SUR-1 --worker W-2 --submitted-on 2027-03-11 --answers 3,3,3
linenloop --db plant.db --actor jo people2 survey-close SUR-1 --on 2027-04-01
linenloop --db plant.db --actor sam people2 absence-add --code ABS-1 --worker W-1 --period-start 2027-01-01 --period-end 2027-06-30 --scheduled-days 100 --absence-days 2 --absence-spells 1
linenloop --db plant.db --actor sam people2 absence-add --code ABS-2 --worker W-2 --period-start 2027-01-01 --period-end 2027-06-30 --scheduled-days 100 --absence-days 4 --absence-spells 2
linenloop --db plant.db --actor sam people2 absence-add --code ABS-3 --worker W-3 --period-start 2027-01-01 --period-end 2027-06-30 --scheduled-days 100 --absence-days 10 --absence-spells 3
linenloop --db plant.db people2 absence-linkage --programme WB-1 --period-start 2027-01-01 --period-end 2027-06-30
linenloop --db plant.db --actor sam people2 pattern-add --code PAT-1 --name "Rotating eights" --slots E,E,L,L,N,N,R,R
linenloop --db plant.db --actor sam people2 pattern-status PAT-1 --status active
linenloop --db plant.db people2 pattern-evaluate PAT-1
linenloop --db plant.db --actor sam people2 optimisation-run --code OPT-1 --name "Cover one of each" --horizon-days 8 --team-size 4 --demand-early 1 --demand-late 1 --demand-night 1
linenloop --db plant.db --actor jo people2 optimisation-adopt OPT-1 --on 2027-02-01
linenloop --db plant.db --actor sam people2 overtime-add --code OT-1 --name "January overtime" --period-start 2027-01-01 --period-end 2027-01-31 --total-minutes 600 --entries "W-1:600:0:1200;W-2:600:300:1200;W-3:300:600:1800"
linenloop --db plant.db --actor sam people2 overtime-allocate OT-1
linenloop --db plant.db people2 overtime-fairness --period-start 2027-01-01 --period-end 2027-01-31
linenloop --db plant.db people2 overview --as-of 2027-04-15
```

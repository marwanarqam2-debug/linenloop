# Factory: automotive and manufacturing workwear

Earlier rounds dressed hotel, healthcare and cleanroom staff. A
vehicle plant is a different problem: paint-shop garments must be
lint-free to a contamination class or they ruin a finish, ESD
garments for electronics lines must hold a measured resistance
window or they protect nothing, and every coverall is issued to a
coded worker on a named line and shift so the plant is charged
exactly where the work happens. Money is integer USD cents,
ratios basis points, ESD resistance exact integer ohms and
particle counts exact integers; no float is ever stored. Workers
are coded references only — role, size, line, shift — so the
round holds no personal data. Dates decisions depend on are
explicit; nothing reads the clock.

## Plants, lines, shifts and programmes

A plant is the billing and compliance boundary; lines and shifts
are where its people work. A paint line names the contamination
class of its zone (`factory line-add --kind paint --zone-class
class_1`), and only a paint line may carry one. Shifts may run
past midnight; a shift starting and ending at the same minute is
refused. A workwear programme is the contract for one role at
one plant: sets per worker, changes per week, the weekly rate in
cents, and the technical regime — a paint class, or an ESD
resistance window in ohms with a retest interval, never both,
because the booth and the electronics line impose opposite
fabric regimes. Only one active programme covers a role at a
plant, and programme items itemise a set (coverall, cap, gloves)
with per-item rates beside the charged weekly rate.

## Workers, lockers and garments

Enrolling a worker (`factory worker-add --code W-1 --plant PL-1
--role painter --size M --line LN-PAINT --shift SH-A`) requires
an active programme for the role, and line and shift must belong
to that plant. A locker is assigned to one worker at a time;
every assignment, release and garment swap is a changeover row
(`factory locker-changeover --locker LK-1 --worker W-1 --kind
swap --on DATE --garments 2`), so the locker room's history is
reconstructible. A garment belongs to one programme and must
match it exactly — its contamination class, its ESD rating, its
kind — because a lint-free or dissipative label the programme
never required is how the wrong fabric reaches a booth. Wash
life is counted: each return through the laundry increments the
count, and reaching the rated maximum retires the garment.

## Issue, return and loss

Issue is where the programme meets the person: the garment must
be in stock, dressed for the worker's role at the worker's
plant, and the worker's size, and a worker may hold at most the
programme's sets-per-worker at once. Return routes by condition
— damaged to repair, everything else through the laundry with
its wash counted. Loss (`factory issue-lost CODE --on DATE`)
charges the garment's replacement cost to the issue record
exactly. `factory issue-overdue --as-of DATE` lists open issues
past their due-back date, worst first, and exits 1 when any
exist. A worker who leaves must first hand back issued garments
and release the locker.

## Paint-shop wash validation

Paint-shop garments are washed as a validated batch, not with
the general laundry. Each batch names its plant and paint line,
inherits the line's contamination class, and carries particle
readings taken after the wash (`factory paint-add --code PB-1
--plant PL-1 --line LN-PAINT --garments 40 --particles 40,60,100
--washed-on DATE`). The verdict is exact and unforgiving: the
worst reading must sit at or under the class ceiling — class 1,
the final-coat booth, allows 100 particles; class 2, 500; class
3, 2000 — so a good mean never rescues one lint-heavy garment,
and `paint-add` exits 1 when the batch fails. Validation is
second-person: whoever washed the batch does not certify it. A
rejected batch is rewashed as a new batch; the failed record
stands.

## ESD resistance testing

An ESD garment protects electronics only while its fabric stays
dissipative: too conductive and it discharges, too resistive and
charge accumulates. Each test records one garment's measured
resistance in integer ohms against the programme window in force
(`factory esd-test-add --code ESD-1 --garment G-E1 --tested-on
DATE --resistance-ohms 5000000`), so the verdict can be
recomputed forever; a failure exits 1 and quarantines the garment
at once, issued or not, and a later pass returns a quarantined
garment to stock. `factory esd-due --as-of DATE` lists garments
overdue or due a retest by the programme interval, counting a
garment never tested as overdue — untested is not a neutral
state for ESD — and exits 1 when any are overdue.

## Repair or replace

The rule is stated, not improvised per garment: repair when the
repair cost is at or under a threshold share of replacement cost
(60% by default, `--threshold-bps`), replace above it. The
replacement cost and threshold are snapshotted onto the record,
approval is second-person, completing a repair returns the
garment to the laundry and completing a replacement retires it.
A garment with an open repair cannot collect a second one.

## Charge runs by line and shift

A charge run covers whole weeks at one plant (`factory
charge-add --code CHG-1 --plant PL-1 --period-start DATE
--period-end DATE --pool-cents 1000`). Direct cost is exact:
every active worker is charged their role programme's weekly
rate for each week. The shared service pool is apportioned
across (line, shift) groups by headcount with largest-remainder
apportionment, so the lines sum to the pool to the cent and the
run total is direct plus pool with nothing created or lost;
workers with no line or shift form their own group rather than
vanishing. One run per plant per period; finalising is
second-person, and a finalised run is the invoice record.

## Compliance audits, report and overview

An audit scores sections earned-over-possible for one regime —
paint, ESD, workwear or locker — graded A to D in basis points,
but critical findings cap the grade: one means no better than C,
three or more mean D. Closing is second-person and demands a
corrective action when findings or grade require one. `factory
compliance --plant PL-1 --as-of DATE` is the standing
counterpart: overdue issues, ESD garments past retest, paint
pass rate, open repairs and locker occupancy, exiting 1 when the
plant is not compliant. `factory overview --as-of DATE` digests
all plants and is ready (exit 0) exactly when no issue is
overdue, no ESD garment is past retest and no charge run sits in
draft — a rejected paint batch is the system working, not
unreadiness. Doctor checks mirror the write-time invariants:
zone classes, programme regimes, garment-to-programme matching,
issue charges, paint verdicts against their readings, ESD
verdicts against the ohm window, repair decisions against the
threshold, charge lines summing to the run, and second-person
validation, approval, finalising and closure throughout.

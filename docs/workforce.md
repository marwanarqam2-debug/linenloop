# Workforce depth

The people records say who staff are, what training they hold and
where they are rostered. The `workforce` group adds what they can
do, how unfilled work is won, how extra demand is covered at least
cost, what a pay period owes before tax, and what unplanned absence
costs. Money is integer USD cents throughout; premiums are basis
points over the hourly rate (5000 = time-and-a-half).

## Skills matrix

A skill (`skill-add`) is assessed per person on a five-point scale
(1 supervised, 2 independent, 3 proficient, 4 coach, 5 assessor)
with an optional expiry (`assess`). The latest assessment on or
before a date governs; an expired assessment holds nothing, however
senior it was. A requirement (`requirement-add`) states the minimum
level and how many holders a role needs, optionally at one plant,
effective from a date.

`gaps --as-of DATE` reports required-versus-held per requirement:
eligible people, holders, and how the rest split between expired,
below level and missing, with the holder shortfall. It exits 1 when
any requirement is unmet. `person-gaps` names each person below a
requirement with their deficit and state; `matrix --staff CODE`
shows one person's held level against the strictest requirement for
their role and plant; `expiring-skills` lists latest assessments
lapsing inside a window (already-expired ones stay in, so the most
overdue credential is never hidden). `readiness` rolls gaps up by
role; `matrix-summary` is the headline count.

## Shift bidding

An open shift (`shift-post`) is work nobody is rostered for yet: a
sickness cover, a peak day, an extra route, optionally linked to an
absence case and gated by a skill level. Staff `bid` with a
preference rank (1 is most wanted); bidding is ungated, because a
certificate may renew before the award. `award-preview` shows the
ranking without writing; `award` decides.

Only bidders who pass every rostering gate can win: active, current
training for the role, licence and medical for drivers, no approved
leave, and the rest/hours rules against surrounding shifts, plus
the skill gate. Cross-role bidding is allowed only through a skill
gate; without one, the shift's role is the qualification. Eligible
bidders rank under the shift's policy:

- `fairness` (default): fewest awards in the last 90 days, then
  preference, then seniority;
- `seniority`: longest service first, then fewest recent awards,
  then preference;
- `preference`: the bidder's own ranking first, then fairness,
  then seniority.

Every policy ends in the staff code, so ties are deterministic and
never settled by row order. Awarding writes real roster shifts
through the assignment gate, re-checking each winner as shifts land,
records the ranking reason on each bid, and marks ineligible bids
with their gate failures. A shift that cannot fill its headcount
closes unfilled and `award` exits 1. `fairness` and
`fairness-summary` report bid outcomes, award shares and a Gini
coefficient over award counts for a period.

## Overtime optimisation

A plan (`plan-create`) states how many paid minutes a role needs in
a period, optionally at a plant, skill-gated, with a premium rate
and a per-person overtime cap. `plan-gap` measures demand against
the roster. `plan-optimise` buys the shortfall cheapest-first:
each eligible person offers straight-time minutes up to their
contract remainder and premium minutes beyond it, and the priced
tiers are taken in cost order, so a cheap person's overtime can
beat a dearer person's straight time when the arithmetic says so.
Eligibility is conservative for a period plan: active, right role
and plant, training current, skill held, no approved leave inside
the period, and never beyond a 48-hour week pro-rated over the
period. Excluded people are named with reasons. What capacity
cannot cover is reported unfilled (exit 1), never bought by
breaching a ceiling. `plan-summary` shows cover, premium share and
allocation spread; approved plans are frozen, reopening a plan
discards its allocations.

## Payroll export preparation

`payroll-preview` computes per-person lines from confirmed and
completed roster shifts: paid minutes, contract minutes pro-rated
exactly as the hours report does, overtime minutes and premium,
night shifts (touching 23:00-05:00) and weekend shifts with their
allowances, and gross cents. `payroll-prepare` persists a draft
run and its lines; two live runs may not overlap a period.
`payroll-finalise` freezes the figures. `payroll-export` renders a
deterministic CSV or text file (sorted lines, totals, no
timestamps) and stores its SHA-256; re-exporting is byte-identical
and `payroll-verify` re-renders and compares the hash.

This is gross pay preparation only. Tax, pension and statutory
deductions belong to the payroll provider and the jurisdiction and
are deliberately not computed here.

## Absence analytics

An absence case (`absence-report`) is an operational event needing
cover, distinct from the leave entitlement record it may link to.
Scheduled minutes default to a contract day per weekday lost.
`absence-cover` records who covered how many minutes, gating the
cover person (never the absent person, never someone on approved
leave); cases can be marked uncovered, closed or cancelled.

`bradford` reports the Bradford factor (spells squared times days,
clipped to the period) per person with trigger bands (50 medium,
125 high, 400 very high; exit 1 on high bands). Bands prompt a
conversation, never an automatic sanction. `patterns` shows starts
by weekday, kind and month with the Monday/Friday share.
`absence-costs` values scheduled minutes at the absent person's
rate plus covered minutes at the cover rate with premium, by plant
and role. `cover-success` reports covered share by case and by
minute over resolved cases. `dashboard` joins skills, bidding,
overtime, payroll and absence into one screen with a warning count
(skill gaps, unfilled shifts, unfilled overtime, high Bradford)
and exits 1 when warnings exist.

`gap-plan` turns a gap into a named shortlist: exactly as many
people as the holder shortfall, expired holders first (a refresher,
not a course), then smallest level deficit, each with its next
action. `succession` lists requirements one resignation from a gap
(critical at one holder, fragile at exactly the minimum), and
`risks` gathers succession, absence triggers and at-risk open
shifts into one decision list. `bid-demand` shows eligible bidders
per open shift, because five bids with nobody eligible is not
cover. `plan-scenarios` reprices an overtime shortfall at other
premium rates, since the cheapest cover itself changes when a
premium crosses a colleague's straight-time rate.
`payroll-compare` explains gross movement between two runs person
by person, joiners and leavers included. `absence-rate` puts lost
minutes against contracted minutes so plants and months compare,
and `triggers` names everyone crossing a review threshold.

## A workforce week, end to end

```bash
linenloop --actor sam workforce skill-add --code WASH --name Washing --category machine
linenloop --actor sam workforce assess --staff WSH-1 --skill WASH --level 4 --on 2027-03-01
linenloop --actor sam workforce requirement-add --code REQ-1 --skill WASH \
  --role washer_operator --min-level 3 --min-holders 2 \
  --effective-from 2027-03-01 --plant NORTH
linenloop workforce gaps --as-of 2027-03-01
linenloop workforce gap-plan --as-of 2027-03-01
linenloop --actor sam workforce shift-post --code OPEN-1 --role washer_operator \
  --starts 2027-03-08T06:00 --ends 2027-03-08T14:00 --plant NORTH \
  --skill WASH --min-level 3
linenloop --actor sam workforce bid --shift OPEN-1 --staff WSH-1
linenloop workforce award-preview OPEN-1
linenloop --actor sam workforce award OPEN-1
linenloop --actor sam workforce plan-create --code OT-1 --role washer_operator \
  --period-start 2027-03-08 --period-end 2027-03-14 \
  --demand-minutes 3000 --plant NORTH
linenloop --actor sam workforce plan-optimise OT-1
linenloop workforce payroll-preview --period-start 2027-03-08 --period-end 2027-03-14
linenloop --actor sam workforce payroll-prepare --code PAY-1 \
  --period-start 2027-03-08 --period-end 2027-03-14 \
  --night-allowance 5.00 --weekend-allowance 10.00
linenloop --actor sam workforce payroll-finalise PAY-1
linenloop --actor sam workforce payroll-export PAY-1
linenloop workforce payroll-verify PAY-1
linenloop workforce bradford --period-start 2027-03-01 --period-end 2027-03-31
linenloop workforce dashboard --as-of 2027-03-31 \
  --period-start 2027-03-01 --period-end 2027-03-31
```

Read the exit codes as the workflow: `gaps`, `gap-plan`, `award`,
`plan-optimise`, `bradford` and `dashboard` exit 1 exactly when
they have found the thing a manager must act on, so a scheduler can
alert on them without parsing output.

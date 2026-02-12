# Leisure & sport: stadiums, gyms, spa and wellness towel programmes

Stadiums, gyms and spas do not consume linen like hotels: demand
arrives as a fixture crowd, a membership base and a treatment
diary, and it leaves as matchday kits on a turnaround clock,
towels exchanged at a point and counted for loss, and robes and
sheets per spa session. Everything is exact: money is integer
USD cents, ratios and rates are basis points, moments are stored
to the minute, and every derived number — a towel demand, a loss
rate, a late penalty, a charge split — is integer arithmetic
recomputed identically from the rows beneath it. Dates and
moments decisions depend on are explicit flags; nothing reads
the clock. Member and holder references are coded strings, so no
personal data is held and these records stand independent of the
operational data they summarise.

## Venues, zones and the fixture calendar

A venue is a stadium, arena, gym, spa or leisure centre with a
capacity everything else is checked against: hospitality is a
subset of it, and zones (`leisure zone-add --venue STAD-1 --name
"North Stand" --capacity 8000`) apportion it without exceeding
it. A fixture names its venue, its window and the crowd
expected; towel demand is the crowd times the
towels-per-attendee rate in basis points, rounded up exactly,
because half a towel is a towel someone waits for (`leisure
fixture-add --code FIX-1 --venue STAD-1 --name "Northgate v
Rovers" --starts-at 2027-03-06T15:00 --ends-at 2027-03-06T17:00
--expected-attendance 16000 --towels-per-attendee-bps 2500`
needs 4000 towels). Expected and actual attendance may not pass
venue capacity, two live fixtures may not overlap at one venue,
and a venue with open fixtures cannot close or enter
refurbishment. Completing a fixture (`leisure fixture-complete
FIX-1 --actual-attendance 15000`) restates demand from the real
crowd; `leisure fixture-demand --period-start 2027-03-01
--period-end 2027-03-31` aggregates crowds and demand per venue,
cancelled fixtures excluded.

## Gym chains, sites, tiers and memberships

A chain owns sites and membership tiers; a site carries the
member capacity its changing rooms and towel points can serve. A
tier prices the towel allowance it includes (`leisure tier-add
--code TIER-PRO --chain FIT-1 --name Pro --monthly-fee-cents
5000 --towel-allowance 20`), and a membership joins one member
reference to one site on one tier of that site's chain — a tier
from another chain is refused, because its allowance was never
sold there. The fee is snapshotted onto the membership, active
and frozen memberships together may not pass site capacity, and
one member reference holds at most one live membership per site.
Freezing pauses a membership without freeing the place it will
return to. `leisure site-list --chain FIT-1` counts live members
and monthly fees from the membership rows, never from a typed
total, so utilisation always reconciles to who actually holds a
membership.

## Towel programmes, exchange points and loss

A programme is one item kind — bath towel, hand towel, robe, kit
towel, pool towel, sheet — at exactly one owner, a venue or a
gym site, with a par level, an exchange fee, a loss fee and the
loss rate it tolerates (`leisure programme-add --code TOW-GYM
--name "Gym bath towels" --par-level 500 --gym-site GYM-1
--exchange-fee-cents 50 --loss-fee-cents 800 --max-loss-bps
500`). Exchange points apportion the par without exceeding it.
A count reconciles a day exactly: issued towels came back, were
damaged (a subset of returned), or are lost, and the charges
follow the programme's fees to the cent (`leisure count-add
--code CNT-1 --programme TOW-GYM --counted-on 2027-03-01
--issued 400 --returned 380 --damaged 5` loses 20 towels, exactly
the 500 bps limit, and charges 36000 cents). A count over its
loss limit is flagged and exits 1, not hidden; `leisure
loss-report --period-start 2027-03-01 --period-end 2027-03-31`
ranks programmes by loss rate, worst first, exiting 1 when any
programme is over its limit, so shrinkage has an address.

## Spa and wellness treatment linen

A treatment is a recipe: so many towels, robes and sheets per
session, a duration, a price and a linen fee, offered only at a
venue that runs treatments — a spa, leisure centre or gym, not a
stadium bowl (`leisure treatment-add --code TRT-1 --venue SPA-1
--name "Deep tissue" --price-cents 12000 --linen-fee-cents 900
--towels-per-session 2 --robes-per-session 1 --sheets-per-session
2`). Recording a day's sessions (`leisure session-add --code
SES-1 --treatment TRT-1 --session-on 2027-03-02 --session-count
10`) multiplies the recipe exactly — 20 towels, 10 robes, 20
sheets, 9000 cents — so usage and charge reconcile to the diary
without anyone estimating from the laundry bag. `leisure
spa-report` aggregates usage per venue and treatment.

## Matchday turnaround

A turnaround job collects soiled kit and towels from a venue,
usually against the fixture that dirtied them — never before
that fixture ended and never at a different venue — and promises
them back by a due moment (`leisure job-add --code JOB-1 --venue
STAD-1 --fixture FIX-1 --collected-at 2027-03-06T18:00 --due-at
2027-03-07T18:00 --pieces 800 --value-cents 100000
--penalty-bps-per-hour 250`). It moves collected to washing to
ready to delivered; delivery stamps the turnaround in whole
minutes, the lateness past the promise, and a penalty of so many
basis points of job value per late hour or part hour, capped at
the whole value. A late delivery exits 1. `leisure
turnaround-report` is the service level per venue: jobs, on-time
share, average turnaround and penalties owed.

## Charge runs

Plant overhead, a delivery round or a loss pool is rarely one
venue's alone. A charge run names a period, a pool of cents and
the driver that apportions it — towels issued, fixture
attendance or spa sessions in that period — and splits the pool
across the venues and gym sites that drove it by largest
remainder, so lines sum to the pool to the cent and shares to
exactly 10000 basis points (`leisure charge-add --code CHG-1
--period-start 2027-03-01 --period-end 2027-03-31 --driver
towel_issued --pool-cents 14001`). A period with no driver
activity is refused rather than split by invention. Finalising
is a second person's act (`leisure charge-finalise CHG-1 --on
2027-04-01`); a finalised run is the record and does not move.

## Season passes

A pass belongs to one venue and one holder reference for a
season window and includes a fixed number of fixtures (`leisure
pass-add --code PASS-1 --venue STAD-1 --holder-ref HOLDER-001
--season-label 2027-spring --starts-on 2027-03-01 --ends-on
2027-05-31 --included-fixtures 2 --price-cents 20000`).
Redemption (`leisure pass-redeem PASS-1 --fixture FIX-1
--admitted-on 2027-03-06`) checks the whole chain: the pass is
active, the fixture is at the pass's venue, is not cancelled,
falls inside the season window, has not already admitted this
pass, and the included fixtures are not exhausted. The used
count is the admissions beneath it, kept in step on every
redemption, and `leisure pass-list` shows remaining fixtures and
the price per fixture.

## Peak demand plans

A peak plan starts from a venue's baseline daily towels, applies
a peak multiplier and a safety buffer in basis points, and
derives required stock by exact ceiling arithmetic — the plan
either covers the peak or states its shortfall, never a rounded
shrug (`leisure peak-add --code PEAK-1 --venue STAD-1 --name
"March peak" --period-start 2027-03-01 --period-end 2027-03-31
--baseline-daily-towels 1000 --planned-stock 1700
--peak-multiplier-bps 15000 --buffer-bps 1000` requires exactly
1650 towels; a short plan exits 1). Named peak days detail the
visitors behind the multiplier, each day's towels the exact
ceiling of visitors times rate. Approval is a second person's
act and is refused while planned stock falls short of required,
or below a detailed peak day: an approved plan that cannot cover
its own peak is worse than no plan.

## Overview and health

`leisure overview --as-of 2027-03-06` digests live venues,
fixtures and towel demand in the coming week, gym members
against capacity, loss-limit breaches and towels lost in the
last thirty days, overdue and late turnaround jobs with
penalties owed, draft charge runs, passes nearing exhaustion and
short peak plans. It is ready (exit 0) exactly when no
turnaround job is overdue, no recent count breached its loss
limit and no draft peak plan covering the coming week is short
of stock — a full stadium is the business working, not
unreadiness. Doctor checks mirror the write-time invariants:
capacity containment, fixture overlap and demand ceilings,
membership chain and capacity, count reconciliation, spa recipe
multiplication, turnaround timing and penalties, charge splits
summing to pool and 10000 basis points, pass admissions inside
their season, peak arithmetic, and second-person finalisation
and approval throughout.

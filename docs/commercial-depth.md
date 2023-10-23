# Commercial depth: tenders, pricing guardrails, variations, ABC

Five connected capabilities share one arithmetic core
(`tenders_common`): money is integer USD cents, decision percentages
are integer basis points, margins floor (never flattered by rounding),
prices built to a target margin round up to the cent, and allocations
use largest-remainder apportionment so cents always reconcile exactly.

## Tenders (`tender`)

A tender opportunity belongs to an existing customer or a named
prospect, with sector, estimated annual value and pieces, term and a
deadline. Lifecycle: `identified -> qualifying -> preparing ->
submitted -> shortlisted -> won/lost`, with `no_bid`, `withdrawn` and
`expired` as exits. Won/lost cannot be set directly; recording the
outcome is what closes a tender, so win/loss analysis always has its
evidence.

Bid/no-bid is a weighted score over named criteria (`strategic_fit`,
`margin_potential`, `capacity`, `incumbency`, `relationship`,
`delivery_risk`, `payment_risk`, `competition`). Weights must sum to
exactly 10000 bps before a decision; at or above 6000 bps the
recommendation is to bid. A human may override — the decision, score
and override flag are recorded together.

The document checklist gates submission: every required document must
be `submitted` or `waived`. `tender doc-standard` seeds the usual six
(form, pricing, method, insurance, references, financials) without
resetting work already done. `tender pipeline` lists open tenders by
deadline and exits 1 when any deadline has passed.

Competitor intel is an observation with confidence and source, never
a fact. `tender position` compares our price with the latest intel per
competitor only. Outcomes record our price, the winning price, the
margin we bid at, reasons and lessons; a loss needs the winning
competitor or recorded reasons. `tender win-loss` reports win rate,
won/lost value, average loss gap, average win margin, breakdowns by
sector and winning competitor, and names any tender closed without an
outcome (exit 1).

## Tender pricing build-up (`tender buildup-*`)

A build-up is a coded, versioned calculation. Annual cost lines by
driver (labour, chemicals, energy, transport, linen capital,
maintenance, overhead, other) sum to annual cost; contingency is added
on cost; price is rounded up to reach the target margin; discount
comes off that price; margin is recomputed on the discounted price.
The order is fixed so two people pricing the same tender agree, and so
the margin a discount erodes is visible (`discount_erodes_margin_bps`
in the summary, with driver shares and price per piece).
`buildup-sensitivity` shows price and margin at candidate discounts
without mutating the draft. Finalising freezes a build-up and
supersedes the tender's previous final.

Worked example (the test fixture): cost 6,600,000c, contingency 5% =
330,000c, target margin 20% gives 8,662,500c, a 10% discount leaves
7,796,250c at 1111 bps margin.

## Margin guardrails (`margin`)

Margin bands say which role must approve a quote at a given margin;
active bands may not overlap, and `margin band-gaps` names margin
ranges no band covers. The discount authority matrix says, per role
(`rep < manager < director < finance`), the maximum discount, maximum
value (0 = unlimited) and minimum margin.

`margin evaluate` is the pure check: band, required role, and every
exception reason (discount beyond authority, margin below floor, value
beyond limit, band discount cap, band requiring a second approver, no
band, no authority row). A quote request snapshots that verdict.
Standard quotes need one approver who is not the requester and holds
at least the band's role. Exceptions need two distinct approvers,
neither the requester. `margin queue` lists pending quotes, exceptions
first, exiting 1 while exceptions wait.

## Price experiments (`price-experiment`)

Price tests build on the generic A/B framework (`experiments`):
deterministic hash assignment of contracts, observations that derive
their variant, and Welch-t decision statistics. The price layer adds
only what pricing needs:

- a control and a treatment rate card, both active and distinct;
- a unit cost and a margin floor every treatment price must clear
  before the test may be created or started;
- a cap on the discount the treatment card implies against control,
  tier by tier;
- money observations (revenue, cost, pieces per contract) that also
  feed the underlying experiment as margin-bps values;
- a breach limit: observed margin below the floor counts as a breach,
  and reaching the limit stops the test automatically.

`price-experiment results` reports per-arm money totals, margin,
revenue per piece and drop against control, the statistical analysis,
and a verdict (`guardrail_stop`, `insufficient_data`,
`reject_below_floor`, `reject_revenue_drop`, `adopt_supported`,
`inconclusive`), exiting 1 unless adoption is supported. Adopting is
refused on a guardrail verdict or below the minimum observations per
arm; rejecting or extending is always available. This differs from a
generic experiment precisely in the guardrails: a generic test may
measure anything, a price test may never sell below its floor.

## Contract variations (`variation`)

A variation order is the controlled way a live contract changes: par
levels, line prices, minimum charge, end date, monthly and one-off
value deltas. Lines snapshot old and new par and price, so
`variation preview` shows the knock-on before approval — par delta,
rental value delta per delivery cycle, minimum-charge movement, first
year value. Drafts are editable; submission requires an actual
change; approval and rejection are second-person decisions; applying
is allowed only on or after the effective date, writes through to
`contract_lines` and `contracts` under the usual rules (par zero
removes the line, ended contracts refuse), and happens exactly once.
`variation due` lists approved orders whose date has arrived (exit 1
when any), and `variation history` totals a contract's applied
changes.

## Activity-based costing (`abc`)

Simple profitability (`profitability`) reports contribution after
directly attributable costs and leaves plant overhead unallocated. ABC
completes the picture. A cost pool states period, driver kind
(`pieces`, `deliveries`, `kilograms`, `wash_cycles`, `contracts`,
`manual`) and total. Driver quantities are recorded per customer or
per contract, or derived from operations data where a source exists
(pieces and deliveries per contract from delivered lines, contract
counts per customer; kilograms and wash cycles refuse derivation
rather than invent a source). Allocation is largest-remainder
apportionment: allocated cents sum to the pool total exactly, for
credit pools too. Changing drivers reopens an allocated pool and
clears its allocations; closing freezes them.

`abc profitability` puts simple contribution and ABC profit side by
side per customer (contract allocations roll up to the contract's
customer), with both margins, overhead share of revenue, and rank
movement between the two views. Customers carrying allocated cost but
no invoiced revenue still appear. `abc reconciliation` shows every
pool in the window footing to the cent, and `abc summary` names
ABC loss-makers, including those simple margin called profitable.

## Health, export, exits

Doctor checks (`health_tenders`) restate the write-time invariants as
counts: submitted tenders with documents outstanding, closed tenders
without outcomes, build-up arithmetic that does not foot, overlapping
bands, single-approved exceptions, self-approved quotes, variations
applied without approval or before effect, breach flags disagreeing
with the floor, and ABC pools that do not reconcile. Past-deadline
open tenders and quotes awaiting a second approver are warnings.

All eighteen tables export (parents before children). Negative
answers exit 1 as noted per command; unusable input exits 2 with a
typed error code, as everywhere else.

## Command catalogue

Money arguments are decimal strings (`120000.00`); percentages are
integer basis points (`--discount-bps 1000` = 10%). Mutations need
`--actor` (or `LINENLOOP_ACTOR`) and are audited.

- `tender`: `add`, `show`, `list`, `status`, `score`, `assessment`,
  `decide`, `pipeline`, `expiring`, `doc-add`, `doc-status`, `docs`,
  `doc-standard`, `checklist`, `competitor-add`, `competitors`,
  `competitor-status`, `competitor-record`, `intel`, `intel-list`,
  `intel-summary`, `position`, `outcome`, `outcome-show`, `win-loss`,
  `buildup-add`, `buildup-show`, `buildups`, `buildup-line`,
  `buildup-line-remove`, `buildup-lines`, `buildup-terms`,
  `buildup-finalise`, `buildup-summary`, `buildup-compare`,
  `buildup-sensitivity`.
- `price-experiment`: `add`, `show`, `list`, `guardrails`, `start`,
  `stop`, `assign`, `observe`, `results`, `observations`, `decide`.
- `margin`: `band-add`, `bands`, `band-retire`, `band-gaps`,
  `authority-set`, `authorities`, `evaluate`, `quote-request`,
  `quote-show`, `quotes`, `quote-approve`, `quote-reject`, `queue`,
  `stale`, `summary`.
- `variation`: `add`, `show`, `list`, `line`, `line-remove`, `lines`,
  `preview`, `submit`, `approve`, `reject`, `cancel`, `apply`, `due`,
  `summary`, `history`.
- `abc`: `pool-add`, `pool-show`, `pools`, `driver-set`, `drivers`,
  `drivers-copy`, `derive`, `allocate`, `allocations`, `pool-close`,
  `reconcile`, `profitability`, `reconciliation`, `summary`,
  `contracts`.

## Worked month-end

1. Create the month's pools (`abc pool-add`) for wash overhead,
   delivery overhead and account administration, with driver kinds
   matching the activity that causes each cost.
2. Derive pieces/deliveries drivers from operations (`abc derive`),
   copy last month's manual quantities where nothing changed
   (`abc drivers-copy`), and record wash-cycle or kilogram quantities
   from plant meters (`abc driver-set`).
3. Allocate each pool (`abc allocate`) and check `abc reconciliation`
   foots to zero difference before closing pools (`abc pool-close`).
4. Read `abc profitability` beside the simple contribution report:
   customers whose rank falls sharply are consuming activity the
   simple margin never charged them for; `abc summary` names any who
   are profitable simply but loss-making after ABC.
5. Review the commercial pipeline in the same sitting: `tender
   pipeline` and `tender expiring` for deadlines, `margin queue` and
   `margin stale` for approvals, `variation due` for orders to apply,
   and `price-experiment results` for tests nearing a decision.

## Worked tender, end to end

1. `tender add` the opportunity with deadline, estimated value and
   pieces; `tender doc-standard` seeds the checklist.
2. Score the bid/no-bid criteria with weights summing to 10000 bps;
   `tender assessment` shows the weighted score and recommendation,
   `tender decide` records the decision (overrides included).
3. Price it: `tender buildup-add`, cost-driver lines, then
   `buildup-summary` for driver shares and margin after discount;
   `buildup-sensitivity` for the negotiation table. Finalise the
   build-up that will be submitted.
4. Clear the guardrails: `margin evaluate` with the build-up revenue,
   cost and discount; if it is an exception, `margin quote-request`
   and two approvers clear it before submission.
5. Record competitor intel as it arrives; `tender position` shows the
   gap to the latest rival estimate with its confidence.
6. Complete the checklist (`tender doc-status` … `submitted`), then
   `tender status --status submitted`. The gate refuses while any
   required document is outstanding.
7. On award, `tender outcome` with prices, margin, reasons and
   lessons; `tender win-loss` folds it into the quarterly analysis.
8. If won, contract changes after signature go through `variation`
   orders, and the customer's true profitability is read monthly from
   `abc profitability` — closing the loop from bid price to realised
   margin.

# Bid desk: tender library, bid/no-bid scoring, win/loss analysis

Tenders price a bid and civic lots award one; the bid desk decides
whether to bid at all, keeps the reusable answers current, and
learns from the result. Money is entered as decimal amounts and
stored as integer USD cents, ratios and probabilities are basis
points, and every date a decision depends on is an explicit flag —
nothing reads the clock. Exit 1 is the negative answer: expiring
blocks, a scorecard recommending `no_bid`, a lost review, deadline
risks, an overview that is not ready. Exit 2 is unusable input.

## The tender library

A block is one reusable answer — `capability`, `quality`,
`compliance`, `sustainability`, `pricing`, `service`, `staffing`
or `transition` — owned by a team and scoped to a sector or `all`.
The words live in versions. Drafting the next version never
disturbs the approved one a live bid is using; approval is a
second-person act (the author never approves their own claims),
supersedes the previous approved version, and refuses text whose
expiry date has passed. Each version carries a review date before
its expiry date. `block-expiring` lists approved blocks whose
review or expiry falls inside a window, already-expired ones
included with negative days left. Retiring a block refuses while
an open checklist still points at one of its versions, and
reinstating lands in `draft` — the old approval does not
resurrect.

```bash
linenloop --actor sam bid-desk block-add --code BLK-QUAL \
  --title "Quality management" --category quality \
  --owner BID-TEAM --sector healthcare
linenloop --actor sam bid-desk version-add --code BLK-QUAL-V1 \
  --block BLK-QUAL \
  --body "We audit every wash load and publish the results monthly." \
  --review-on 2027-06-01 --expires-on 2027-12-01
linenloop --actor jo bid-desk version-approve BLK-QUAL-V1 --on 2027-01-10
linenloop bid-desk block-expiring --as-of 2027-11-15 --within-days 60
```

Usage rows are the provenance trail: which approved version went
into which opportunity's section, and when. Recording usage
refuses unapproved or expired text and text scoped to another
sector. Submission writes usage automatically for checklist
library items, so provenance is recorded by the act itself.

## Opportunities and bid/no-bid scorecards

An opportunity is one tender the desk might chase: buyer, sector,
estimated value, contract months, deadline, owner, incumbent and
an explicit win probability in basis points. Stages run `spotted`,
`qualifying`, `scoring`, `writing`, `review`, `submitted`, then
`won` or `lost`; `no_bid` and `withdrawn` are the honest exits.
Writing demands a decided bid scorecard. `submitted` is reached
only through a checklist and `won`/`lost` only through a review,
so the pipeline never claims an outcome nobody analysed.

A scorecard weights criteria from a closed vocabulary —
`strategic_fit`, `capability`, `capacity`, `margin`, `competition`,
`relationship`, `delivery_risk`, `compliance` — each scored in
basis points with written evidence. Scoring refuses unless at
least four criteria are present, `capability` and `margin` are
among them, and the weights sum to exactly 10000. The total is
exact weighted arithmetic rounded once. Against the threshold it
recommends `bid`, `conditional` (within 1000 bps below) or
`no_bid`. The decision is a second-person sign-off and cannot
flatly contradict the recommendation: bidding against a `no_bid`
needs a fresh card, not an override, and a conditional decision
must state its conditions. Deciding moves the opportunity —
`bid`/`conditional` to `writing`, `no_bid` to the exit.

```bash
linenloop --actor sam bid-desk opp-add --code OPP-1 \
  --title "Regional hospital linen" --buyer BUYER-HOSP \
  --sector healthcare --estimated-value 120000.00 \
  --contract-months 36 --deadline-on 2027-03-01 \
  --discovered-on 2027-01-05 --owner BID-TEAM \
  --win-probability-bps 4000 --incumbent RIV-1
linenloop --actor sam bid-desk opp-move OPP-1 --stage qualifying
linenloop --actor sam bid-desk scorecard-add --code SC-1 \
  --opportunity OPP-1 --threshold-bps 6000
linenloop --actor sam bid-desk criterion-add --scorecard SC-1 \
  --criterion capability --weight-bps 3000 --score-bps 8000 \
  --evidence "Two plants within range"
linenloop --actor sam bid-desk scorecard-score SC-1
linenloop --actor jo bid-desk scorecard-decide SC-1 \
  --decision bid --on 2027-01-20 --rationale "Strong fit"
```

## Competitor intelligence

A competitor record is the standing picture of a rival — sector
focus, typical discount, strengths, weaknesses — and intelligence
observations are the dated evidence under it: `pricing`,
`capability`, `relationship`, `capacity` or `incumbency`, each
with a source and a confidence in basis points so a guess never
masquerades as a fact. Pricing intel must carry an estimated
price; other kinds must not. Bound to an opportunity, the observed
price is read against the estimate as an exact basis-point gap.
`competitor-show` joins the other direction: intel counts, average
confidence, how often this rival actually beat us in reviewed
losses, and the average price gap when they did.

```bash
linenloop --actor sam bid-desk competitor-add --code RIV-1 \
  --name "Rival Laundry Group" --sector healthcare \
  --typical-discount-bps 800
linenloop --actor sam bid-desk intel-add --competitor RIV-1 \
  --observed-on 2027-01-15 --kind pricing --confidence-bps 7000 \
  --source "framework award" --opportunity OPP-1 \
  --estimated-price 108000.00
linenloop bid-desk competitor-show RIV-1
```

## Submission checklists

A checklist breaks one submission into owned, dated items —
`document`, `pricing`, `compliance`, `signature`, `portal` and
`library`. A library item must name a version approved and
unexpired at the deadline, and completing it re-checks expiry on
the completion date, so text that goes stale mid-write cannot
slip through. Required items cannot be waived, only done, with a
date and evidence. `ready` is a second-person approval: the
preparer never approves their own submission, every required item
is done, nothing is blocked, and required pricing and signature
items exist. Submission is its own act before the deadline with a
portal reference and the submitted price; it moves the opportunity
to `submitted` and records library usage in the same transaction.
A checklist whose deadline passes unsubmitted is marked `failed`,
not deleted.

```bash
linenloop --actor sam bid-desk checklist-add --code CHK-1 \
  --opportunity OPP-1 --deadline-on 2027-02-25
linenloop --actor sam bid-desk item-add --checklist CHK-1 \
  --title "Quality answer" --kind library --owner BID-TEAM \
  --due-on 2027-02-20 --version BLK-QUAL-V1
linenloop --actor sam bid-desk checklist-move CHK-1 --status in_progress
linenloop --actor sam bid-desk item-move --checklist CHK-1 \
  --title "Quality answer" --status done --on 2027-02-18 \
  --evidence filed
linenloop --actor jo bid-desk checklist-move CHK-1 \
  --status ready --on 2027-02-21
linenloop --actor sam bid-desk checklist-submit CHK-1 \
  --on 2027-02-22 --portal-ref PORTAL-9 --our-price 115000.00
```

## Win/loss reviews and lessons

Every submitted bid ends with a review. The primary reason is
coded — `price`, `quality`, `incumbency`, `capacity`,
`compliance`, `relationship`, `timing`, `scope`, `other` — the
buyer's quality and price scores are basis points, and the price
gap is exact: our price minus the winning price in cents, and
that gap as basis points of the winning price. A win reconciles
(the winning price is our price, no competitor won); a loss names
the winning competitor whenever the winning price is known. Our
price must agree with the submitted price. `reason-analysis`
reads across reviews by coded reason with average gaps, so "we
lose on price" becomes a number with a denominator.

Lessons are the actions a review demands. Library lessons are
bound to the library: `update_block` names its block, and
completing it demands the resulting version — approved, belonging
to that block, and approved no earlier than the review, so last
year's text cannot be passed off as this loss's lesson.
`new_block` completes against a first approved version postdating
the review. Overdue open lessons surface in the overview.

```bash
linenloop --actor sam bid-desk review-add --code REV-1 \
  --opportunity OPP-1 --outcome lost --reviewed-on 2027-03-15 \
  --reason price --our-price 115000.00 --quality-score-bps 8200 \
  --price-score-bps 5400 --winning-price 100000.00 \
  --winning-competitor RIV-1
linenloop bid-desk reason-analysis --outcome lost
linenloop --actor sam bid-desk lesson-add --code LES-1 \
  --review REV-1 --title "Sharpen quality evidence" \
  --action-kind update_block --owner BID-TEAM \
  --due-on 2027-04-15 --block BLK-QUAL
```

## Reports and overview

`report-pipeline` groups open opportunities by sector or value
band (`small` under 50,000.00, `medium` under 250,000.00, `large`
under 1,000,000.00, `major` above) with estimated and
probability-weighted totals in exact cents. `report-win-rate`
reads only decided outcomes, rate in basis points with its
denominator beside it. `report-deadlines` lists open bids due
inside a window whose checklist is missing, unfinished or
unapproved. `overview` is the readiness digest: it is not ready
exactly when an approved block is past expiry, a deadline risk is
inside the window, a checklist has failed, or a lesson is
overdue. Drafts and unscored cards are merely unfinished.

```bash
linenloop bid-desk report-pipeline --group-by sector
linenloop bid-desk report-win-rate --group-by band
linenloop bid-desk report-deadlines --as-of 2027-02-15
linenloop bid-desk overview --as-of 2027-02-15
```

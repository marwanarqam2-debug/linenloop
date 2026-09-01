# Attire: fashion rental, costume hire and fitting

Retail II is the hire counter, not the laundrette. Garments are
individual pieces on a rail, ensembles are costume sets that hire
as one, members carry tier discounts and rental credits, and
wearers book fitting appointments for workwear retail. Money is
entered as decimal amounts and stored as integer USD cents,
discounts, deposit shares and peak uplift are basis points, and
every date a decision depends on is an explicit flag — nothing
reads the clock. Exit 1 is the negative answer: a cleaning queue
with work in it, a settlement leaving extra due, an overview that
is not ready. Exit 2 is unusable input.

## The catalogue and ensembles

A garment is one physical piece — `dress`, `suit`, `costume`,
`workwear`, `formal` or `accessory` — with a size label, colour,
condition grade (`pristine` to `poor`), daily rental value,
replacement value, a deposit share in basis points and a cleaning
buffer in days. A daily rate dearer than replacement refuses, as
does a buffer over seven days. `poor` condition takes a piece off
the hire rail without retiring it; `hired` and `cleaning` are
entered only by dispatch and return, never by hand, so the rail
state always has a cause. Retiring refuses while open bookings
promise the piece.

An ensemble binds garments under roles (`coat`, `hat`, `boots`),
marks which pieces are required, and is priced as a set while its
replacement value is always the sum of its pieces. Activation
demands at least two required pieces. Completeness is rechecked at
dispatch: every required piece must be on the rail in hireable
condition, and the blocking pieces are named.

```bash
linenloop --actor sam attire garment-add --code DRESS-1 \
  --name "Scarlet evening dress" --category dress --size-label 10 \
  --daily-rate 80.00 --replacement 400.00 --acquired-on 2026-11-01 \
  --colour scarlet --buffer-days 2
linenloop --actor sam attire ensemble-add --code PIRATE \
  --name "Pirate captain" --category costume --daily-rate 75.00
linenloop attire ensemble-show PIRATE
linenloop attire garment-list --category dress --size-label 10
```

## Members, seasons and the quote

Members join at a tier — `standard`, `silver`, `gold`, `platinum`
— which fixes their discount (0, 500, 1000, 1500 bps) and grants
opening credits (0, 25.00, 75.00, 200.00). The row snapshots both,
so policy changes never reprice an existing member. Credits are a
balance with a proof: granted minus spent always equals the
balance, spending happens only inside a booking, cancellation
refunds exactly what was taken, and top-ups need a stated reason.
Upgrading grants the difference in opening credits; downgrading
never claws credits back.

Peak seasons name a category (or `all`), an inclusive window and
an uplift guarded at 5000 bps — half again the daily rate, never
more. Active seasons in one category may not overlap, and a
category season beats an `all` season on the same day. The hire's
start date decides its season, so a booking straddling the
boundary is priced once, at the rate the customer saw.

`quote` prices a hire exactly as booking it would and writes
nothing. The order is the contract: base rate times inclusive
days, peak uplift on the base, member discount on the uplifted
gross, then credits against what remains — never more than the
balance, never more than the bill. Asking to spend more credits
than the balance refuses rather than silently trimming.

```bash
linenloop --actor sam attire member-add --code MEM-1 \
  --name "Mina Member" --tier gold --joined-on 2027-01-01 \
  --expires-on 2028-01-01
linenloop --actor sam attire season-add --code PROM \
  --name "Prom season" --starts-on 2027-05-01 --ends-on 2027-05-31 \
  --uplift-bps 2500 --category dress
linenloop attire quote --starts-on 2027-05-10 --ends-on 2027-05-12 \
  --garment DRESS-1 --member MEM-1 --credits 50.00
```

That quote is exact: base 240.00, uplift 60.00, gross 300.00,
discount 30.00, credits 50.00, net 220.00, deposit 200.00.

## Bookings and the cleaning buffer

A booking reserves one garment or one whole ensemble for an
inclusive range at the quoted price, snapshotted so later rate,
tier or season changes never reprice a promised hire. Conflict
detection includes the cleaning buffer after each hire and every
piece of an ensemble: booking the pirate coat alone collides with
booking the pirate, and a dress returned on the 12th with a
two-day buffer cannot honestly start again until the 15th.

Confirmation demands the deposit actually held (below). Dispatch
must fall inside the hire dates, with every piece on the rail and
an ensemble complete. Return stamps lateness — a tenth of
replacement value per late day, capped at replacement value
itself — and queues cleaning piece by piece. Cancellation before
dispatch refunds credits and any held deposit whole.

```bash
linenloop --actor sam attire booking-add --code BK-1 \
  --customer CUST-1 --starts-on 2027-05-10 --ends-on 2027-05-12 \
  --garment DRESS-1 --member MEM-1 --credits 50.00
linenloop --actor sam attire deposit-hold --booking BK-1 \
  --amount 200.00 --on 2027-05-01
linenloop --actor sam attire booking-confirm BK-1 --on 2027-05-01
linenloop --actor sam attire booking-dispatch BK-1 --on 2027-05-10
linenloop --actor sam attire booking-return BK-1 --on 2027-05-14
```

## The deposit ledger and damage

A deposit is a ledger, not a balance somebody edits: `held`,
`applied`, `refunded`, `forfeited`, each kind at most once per
booking, the balance always derived and never negative. Holding
is exact — the full deposit due, once — so confirmation means the
money is really there. At settlement, late fees plus approved
damage charges are applied against the held deposit first, the
remainder refunds, and any shortfall is stamped as extra due
rather than a negative refund; settlement with extra due exits 1.
A no-show forfeits a stated amount and refunds the rest, and
member credits stay spent: the rail was kept empty.

Damage is graded `minor`, `moderate`, `major` or `write_off` and
charged as fixed basis points of the garment's replacement value
(500, 1500, 4000, 10000). The grade is the judgement; the
arithmetic is not negotiable. Above 250.00 the approver must be a
second person. Approved damage downgrades the garment's condition
immediately and a write-off retires it. Settlement refuses while
any assessment is undecided.

```bash
linenloop --actor sam attire damage-add --code DMG-1 \
  --booking BK-1 --garment DRESS-1 --grade minor \
  --assessed-on 2027-05-14 --note "hem tear"
linenloop --actor sam attire damage-approve DMG-1 --on 2027-05-14
linenloop --actor sam attire deposit-settle BK-1 --on 2027-05-15
linenloop attire deposit-ledger --booking BK-1
```

Two late days (80.00) plus minor damage (20.00) apply 100.00 of
the deposit and refund 100.00; the ledger closes at zero.

## Wearers, fittings and alterations

A wearer is a coded person with a size profile in exact
centimetres — shoe size in tenths, so no float touches a
measurement — and an employer reference. A fitting books one
fitter for one slot (`morning`, `midday`, `afternoon`, `evening`)
on one day, which makes capacity a fact of the vocabulary: four
slots, four wearers, and the same slot twice is a conflict. A
wearer cannot be double-booked on a day either. Completion records
the outcome and may refresh supplied measurements without erasing
the rest of the profile.

Alterations bind a wearer, an optional garment, a kind of work
(`hem`, `taper`, `waist`, `sleeve`, `repair`, `other`), a tailor
and an exact charge, walking `requested` to `in_progress` to
`ready` to `collected` with dated stamps. Ready after the due
date is recorded, not hidden.

```bash
linenloop --actor sam attire wearer-add --code W-1 \
  --name "Wren Worker" --employer EMP-1 --chest-cm 100 \
  --waist-cm 86 --inseam-cm 79
linenloop --actor sam attire fitting-add --code FIT-1 \
  --wearer W-1 --fitter FITTER-1 --kind workwear \
  --on-date 2027-02-01 --slot morning
linenloop --actor sam attire fitting-move FIT-1 \
  --status completed --on 2027-02-01 \
  --outcome "jacket L, trousers 86" --waist-cm 84 --shoe-size-x10 435
linenloop --actor sam attire alteration-add --code ALT-1 \
  --wearer W-1 --kind hem --charge 18.00 --tailor TAILOR-1 \
  --requested-on 2027-02-01 --due-on 2027-02-05
```

## Cleaning, reports and readiness

Every return queues cleaning, due by the end of the buffer
window. The queue report is the morning list, overdue first with
days overdue stated; it exits 1 while work remains. Finishing
records the exact cost and returns the piece to the rail; a
failed clean sends it to repair instead of quietly back out.

Utilisation reports per garment or category over an explicit
period: hire days clipped to the period, revenue from bookings
that started in it, and utilisation in basis points with the
denominator beside it. Ensemble hires credit each piece with its
days but credit revenue once, so category revenue reconciles to
booking revenue exactly. Late and damage charges report
separately from hire revenue — compensation, not sales.

The overview counts the rail, the book, the money, the fitting
diary and the cleaning queue. It is not ready — exit 1 — exactly
when a return is late and still out, cleaning or tailoring is
overdue, a confirmed ensemble hire starting in the window is
incomplete, or damage awaits a decision.

```bash
linenloop attire cleaning-queue --as-of 2027-05-15
linenloop --actor sam attire cleaning-move CLN-BK-1-DRESS-1 \
  --status done --on 2027-05-15 --cost 12.00
linenloop attire report-utilisation \
  --period-start 2027-05-01 --period-end 2027-05-31
linenloop attire report-revenue \
  --period-start 2027-05-01 --period-end 2027-05-31
linenloop attire overview --as-of 2027-05-15
```

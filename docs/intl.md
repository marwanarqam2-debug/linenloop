# International operations

The `intl` command group runs one operator across several
countries: a registry of regions and countries, effective-dated
plant assignments carrying each plant's timezone, commodity codes
and tariff tables, cross-border stock transfers with customs
declarations, language packs for documents, plant-local delivery
windows converted to UTC exactly across DST, and compliance
reports that reconcile to the transfers they summarise.

Nothing country-specific is hardcoded. ISO codes, currencies,
languages, timezones, commodity codes and duty rates are all
operator-entered data, validated for shape only. Money stays USD
cents everywhere: declared values, specific duty and minimum duty
are integer cents, ad-valorem duty is basis points of the declared
value, and the line duty is the greater of ad-valorem plus specific
and the tariff's stated minimum. Rounding is half away from zero,
once, at the final division.

## Countries, regions and plant assignments

```bash
linenloop --actor sam intl region-add --code EMEA \
  --name "Europe, Middle East and Africa"
linenloop --actor sam intl country-add --code UK \
  --name "United Kingdom" --region EMEA --iso2 GB --currency GBP \
  --default-language en --timezone Europe/London
linenloop --actor sam intl country-add --code EG --name Egypt \
  --region EMEA --iso2 EG --currency EGP --default-language ar \
  --timezone Africa/Cairo
linenloop --actor sam intl assignment-add --code ASG-NORTH \
  --plant NORTH --country UK --role primary \
  --timezone Europe/London --effective-from 2027-01-01
linenloop --actor sam intl assignment-add --code ASG-DELTA \
  --plant DELTA --country EG --role primary \
  --timezone Africa/Cairo --effective-from 2027-01-01
linenloop intl country-list --region EMEA
linenloop intl assignment-list --plant NORTH
```

An assignment places one plant in one country in a role
(`primary` or `overflow`) from an effective date, optionally to an
effective end date. Assignments for the same plant and role may
not overlap, so which country and timezone a plant was in on a
given date always has at most one answer per role. Ending an
assignment stamps its last effective day:

```bash
linenloop --actor sam intl assignment-end ASG-NORTH \
  --on 2027-12-31 --reason "plant relocates"
```

## Commodity codes, tariffs and duty quotes

A commodity code is operator-entered (4-10 digits in dotted pairs,
HS-style) with the unit duty is charged per. A tariff rate prices
one lane -- origin country, destination country, commodity -- from
an effective date. Rates for one lane may not overlap in time; the
rate in force on a date is unique or absent, and absent is never
reported as zero duty.

```bash
linenloop --actor sam intl commodity-add --code 6302.21 \
  --description "Cotton bed linen" --unit piece
linenloop --actor sam intl tariff-add --code T-UK-EG-SHEET \
  --origin-country UK --dest-country EG --commodity 6302.21 \
  --rate-bps 1200 --specific 0.30 --minimum 5.00 \
  --effective-from 2027-01-01 \
  --source "operator tariff table 2027"
linenloop intl duty-quote --origin-country UK --dest-country EG \
  --commodity 6302.21 --quantity 100 --unit-value 12.50 \
  --on 2027-02-01
```

100 sheets at $12.50 declare $1,250.00; duty is 12% ad-valorem
($150.00) plus $0.30 per piece ($30.00) = $180.00, above the
$5.00 minimum. `duty-quote` exits 1 when no rate is in force for
the lane on that date -- unpriced is a negative answer, not
duty-free. A stated 0 bps rate with no specific or minimum duty
is genuinely duty-free and quotes zero.

## Cross-border transfers and customs declarations

A transfer names origin and destination plants and countries and a
ship date. Both plants must hold an assignment placing them in
the stated countries on that date, and the countries must differ:
a same-country move is domestic stock movement, not a customs
event. Lines name an item, a commodity code, a quantity and a
declared unit value. Declaring prices every line against the
tariff in force on the ship date and snapshots the rate behind
each duty figure; a line with no rate in force refuses the whole
declaration. After declaration the lines are frozen.

```bash
linenloop --actor sam intl transfer-create --code TR-1 \
  --origin-plant NORTH --dest-plant DELTA --origin-country UK \
  --dest-country EG --ship-on 2027-02-01 --expected-on 2027-02-10
linenloop --actor sam intl transfer-line-add TR-1 --item SHT-Q \
  --commodity 6302.21 --quantity 100 --unit-value 12.50
linenloop --actor sam intl transfer-declare TR-1 --on 2027-01-28
linenloop --actor sam intl declaration-create --code DEC-1 \
  --transfer TR-1
linenloop --actor sam intl declaration-decide DEC-1 \
  --outcome filed --on 2027-01-29 --broker-ref BRK-9
linenloop --actor rue intl declaration-decide DEC-1 \
  --outcome accepted --on 2027-01-30
linenloop --actor sam intl transfer-advance TR-1 \
  --to in_transit --on 2027-02-01
linenloop --actor sam intl transfer-advance TR-1 \
  --to cleared --on 2027-02-05
linenloop --actor sam intl transfer-advance TR-1 \
  --to received --on 2027-02-09
linenloop intl transfer-show TR-1
```

The transfer state machine is draft -> declared -> in_transit ->
cleared -> received, with customs_hold off in_transit (back to
cleared, or rejected) and cancellation only before dispatch, with
a stated reason. Dispatch needs a filed customs declaration;
clearance needs it accepted or released. A declaration snapshots
its transfer's declared value, duty and line count, moves draft
-> filed -> accepted/held/rejected, and held or accepted ->
released. Accepting and releasing are segregated from filing: the
filer cannot clear their own declaration. Holding and rejecting
need a reason. A rejected declaration stays on record and a fresh
one may be created; at most one live declaration exists per
transfer.

## Language packs for documents

A document template owns English source strings with
`{placeholder}` slots. Translations are data rows per language and
must carry exactly the source string's placeholder set, so a
rendered document can never silently drop a customer name or an
amount. Setting a translation restarts it as draft -- editing an
approved string withdraws its approval -- and approval is
segregated from translation. Completeness counts approved strings
only.

```bash
linenloop --actor sam intl language-add --code fr --name French \
  --native-name Francais
linenloop --actor sam intl template-add --code DN \
  --name "Delivery note" --document-kind delivery_note
linenloop --actor sam intl template-string-add --template DN \
  --key greeting \
  --text "Hello {customer}, your linen arrives on {date}."
linenloop --actor fay intl translation-set --template DN \
  --language fr --key greeting \
  --text "Bonjour {customer}, votre linge arrive le {date}."
linenloop --actor rue intl translation-approve --template DN \
  --language fr --key greeting --on 2027-01-20
linenloop intl completeness --template DN --language fr
linenloop intl template-render --template DN --language fr \
  --values '{"customer": "Harbour Hotel", "date": "2027-02-10"}'
```

`completeness` exits 1 while any string is missing or unapproved,
naming the keys. Rendering falls back to the English source for
missing or unapproved strings and names every fallback key,
exiting 1; render values must match the template's placeholder
set exactly.

## Delivery windows and DST

A delivery window is stated in plant-local wall time on named
weekdays, in the timezone of the plant's assignment to that
country -- a window in a timezone the plant does not hold is
refused. Windows for one plant in one timezone may not overlap on
a shared weekday. Date exceptions close a window for a day or
override its local times.

```bash
linenloop --actor sam intl window-add --code WIN-NORTH \
  --plant NORTH --country UK --weekdays mon,tue,wed,thu,fri \
  --local-start 06:00 --local-end 09:00 --timezone Europe/London
linenloop intl window-convert WIN-NORTH --on 2027-07-05
linenloop --actor sam intl exception-add --code EXC-1 \
  --window WIN-NORTH --on 2027-01-04 --kind closed \
  --reason "public holiday"
linenloop intl window-conflicts --plant NORTH --on 2027-01-04
```

Conversion goes through `zoneinfo` and states its DST handling:
a normal local time converts with its true offset; an ambiguous
local time (the repeated hour when clocks go back) opens at its
first occurrence and closes at its second, so the window covers
both; a nonexistent local time (the skipped hour when clocks go
forward) maps to the transition instant itself, so a window wholly
inside the gap is empty and reported empty -- never silently
shifted by an hour. `window-convert` exits 1 when the window is
not scheduled that day or is empty after DST adjustment, and
reports `dst_flags` naming any ambiguous or nonexistent endpoint.
`window-conflicts` compares one plant's windows in UTC on a stated
date, which is where cross-timezone overlaps actually appear, and
exits 1 on any overlap.

## Compliance reports

```bash
linenloop intl overview --period-start 2027-02-01 \
  --period-end 2027-02-28 --country ALL
linenloop --actor sam intl report-generate --code RPT-2027-02 \
  --period-start 2027-02-01 --period-end 2027-02-28 --country ALL
linenloop intl report-show RPT-2027-02
linenloop --actor rue intl report-finalise RPT-2027-02 \
  --on 2027-03-05
```

The overview and the snapshot report share one computation:
transfers shipped in the period (optionally one destination
country, or explicitly `ALL`) by destination country, declared
value and duty in USD cents, transfers held or rejected at
customs, declared transfers still missing a live customs
declaration, and the count of template/language pairs whose
approved coverage is incomplete. Draft and cancelled transfers
are excluded from the money totals and counted separately, so the
exclusion is visible. Per-country lines sum to the report totals
exactly; a report that does not reconcile cannot finalise, and
finalisation is segregated from generation. Both exit 1 while
gaps remain.

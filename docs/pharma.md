# Pharma and cleanroom garment services

The `pharma` command group records the evidence chain a cleanroom
laundry sells alongside the garments: which grade a set was prepared
for, who was qualified to gown into it, what dose a sterilisation
batch actually received, which bioburden/endotoxin results it
passed, and who — a second person — released it. Validation
protocols (IQ/OQ/PQ), deviations and CAPA actions close the loop
when something departs from procedure.

Quantities are integers everywhere: particle and microbial limits
are whole counts, dose is deci-kGy (250 is 25.0 kGy), test results
are whole scaled values against a whole limit, and money is integer
USD cents. Flags are named so (`--min-dose-deci-kgy`,
`--price-per-set-cents`) and every record is reproducible from the
command line. People appear only as synthetic operator, assessor,
lab and owner codes. Nothing here charges a customer: a released
batch's total is what the programme price obliges, for invoicing
elsewhere.

## Cleanroom grades

A grade is one class in one system (`eu_gmp` or `iso14644`) with
the limits that define it. The 5.0µm particle limit may not exceed
the 0.5µm limit — larger particles are a subset — and two live
grades may not claim the same system and class label. Retiring a
grade with live programmes is refused.

```bash
linenloop --actor sam pharma grade-add --code GR-B --name "Grade B" \
  --system eu_gmp --class-label B --particle-05-limit 352000 \
  --particle-5-limit 2930 --microbial-limit-cfu 10 \
  --air-changes-per-hour 40
linenloop --actor sam pharma grade-status GR-B --status active
linenloop pharma grade-list --status active
```

## Garment programmes

A programme binds a customer, plant and grade to a garment set
(item lines with a role and quantity per set), a change-frequency
rule (`per_entry`, `per_shift`, `daily`, `weekly`) with a wear-minute
cap, whether sets must arrive sterile, and a price per set.
Activation requires an active grade and at least one garment line.

```bash
linenloop --actor sam pharma programme-add --code PRG-B \
  --name "Grade B sterile sets" --customer PHM-01 --plant NORTH \
  --grade GR-B --change-frequency per_entry --max-wear-minutes 240 \
  --changes-per-shift 2 --price-per-set-cents 4500 \
  --effective-from 2027-01-01 --sterile-required
linenloop --actor sam pharma garment-add --programme PRG-B \
  --item COV-01 --role coverall --quantity-per-set 1
linenloop --actor sam pharma programme-status PRG-B --status active
linenloop pharma programme-show PRG-B
```

## Gowning qualification

Qualification is earned by consecutive passing attempts (three by
default), each assessed by someone other than the operator. A
failure resets the streak; the attempts stay on record. Qualification
expires after its validity period, and `gowning-check` exits 1 when
the operator may not gown on the stated date.

```bash
linenloop --actor sam pharma gowning-add --code QUAL-1 \
  --operator OP-01 --programme PRG-B
linenloop --actor sam pharma gowning-attempt QUAL-1 \
  --on 2027-01-05 --result pass --assessor ASR-01
linenloop pharma gowning-check --operator OP-01 --programme PRG-B \
  --on 2027-02-01
```

## Sterilisation batches and the release gate

A batch plans a quantity of sets from an active programme at the
programme's price, snapshotted. Processing stamps the processor;
dosimeter readings are the dose evidence; submission freezes the
batch into quarantine once enough dosimeters sit inside the target
dose window.

```bash
linenloop --actor sam pharma batch-plan --code BAT-1 \
  --programme PRG-B --method gamma --quantity-sets 100 \
  --min-dose-deci-kgy 250 --max-dose-deci-kgy 400 \
  --planned-on 2027-02-01
linenloop --actor processor pharma batch-process BAT-1 --on 2027-02-02
linenloop --actor processor pharma dose-record --batch BAT-1 \
  --dosimeter DOS-1 --position front --dose-deci-kgy 260
linenloop --actor submitter pharma batch-submit BAT-1 --on 2027-02-04
```

Release is a second person's decision — the releaser may be neither
the processor nor the submitter — and re-checks every gate at
decision time: dose count and window, the required results passing
(bioburden, plus endotoxin for sterile programmes) with no failing
result on record, no open out-of-spec investigation, no open major
or critical deviation, programme still active. Blockers are named.
Release stamps the sterile expiry (processed date plus shelf life).
Rejection likewise needs a second person and a reason.

```bash
linenloop --actor releaser pharma batch-release BAT-1 --on 2027-02-05
linenloop pharma batch-audit BAT-1
```

## Test results and out-of-spec investigations

A result passes at or below its limit; a passing result above the
alert share of the limit (80% by default) is flagged for trending.
A failing result opens an investigation; only that investigation,
closed by a second person for a laboratory error, can invalidate
the result. A confirmed failure stays on record blocking release,
and retests are new samples, never edits.

```bash
linenloop --actor sam pharma test-record --code T-BIO --batch BAT-1 \
  --kind bioburden --sample SMP-01 --result-value 40 \
  --limit-value 100 --tested-on 2027-02-03 --lab LAB-01
linenloop --actor sam pharma oos-open --code OOS-1 --test T-BIO \
  --on 2027-02-04
linenloop --actor qa-lead pharma oos-close OOS-1 --on 2027-02-05 \
  --outcome closed_invalidated --root-cause lab_error \
  --disposition "Incubator fault; result invalid"
```

## Validation, deviations and CAPA

A protocol is drafted, approved by a second person (never its
author, and never empty), executed step by step, and completed only
when every step passes; a failed step means marking the protocol
failed and raising a deviation. Major or critical deviations may
not close without a linked CAPA action, and a CAPA action is
verified by a second person, never its completer.

```bash
linenloop --actor sam pharma protocol-add --code PQ-1 \
  --name "Steriliser PQ" --kind pq --plant NORTH \
  --equipment IRR-01 --programme PRG-B
linenloop --actor sam pharma protocol-step-add --protocol PQ-1 \
  --sequence 1 --description "Dose mapping" \
  --expected "250..400 deci-kGy"
linenloop --actor qa-lead pharma protocol-status PQ-1 \
  --status approved --on 2027-01-10
linenloop --actor sam pharma deviation-open --code DEV-1 \
  --source batch --severity major \
  --description "Load pattern changed" --on 2027-02-04 --batch BAT-1
linenloop --actor sam pharma capa-add --code CAPA-1 \
  --title "Re-map load" --owner OWN-01 --due 2027-03-01
```

## Reports

`overview` is the readiness digest as of a stated date — open
investigations, major deviations, overdue CAPA, expiring
qualifications and sterile batches — exiting 1 on blockers.
`billing-report` summarises released batches in a period by
programme and customer at their snapshotted totals, exact to the
cent. `batch-audit` reads one batch's whole evidence chain from
the audit log in order.

```bash
linenloop pharma overview --as-of 2027-02-10
linenloop pharma billing-report --period-start 2027-02-01 \
  --period-end 2027-02-28
```

Exit codes follow the house contract: 0 answered, 1 negative answer
(an operator who may not gown, an overview with blockers), 2
unusable input — including a segregation-of-duties refusal.

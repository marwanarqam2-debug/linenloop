# Operations runbook

## Daily

1. `linenloop --db plant.db report par-shortages` — sites below par need a
   delivery planned. Exit code 1 means shortages exist (script-friendly).
2. Plan, pick, dispatch and complete deliveries with actual quantities:
   `delivery complete D-1 --delivered SHT-Q=118 --collected SHT-Q=110`.
   Variances are recorded, not smoothed over.
3. Wash collected stock: `wash create`, `wash line`, then `wash advance`
   through washing, drying, finishing. A failed batch goes to repair with
   `wash fail`, never back to the shelf.
4. `linenloop --db plant.db doctor` — integrity check and record counts.

## Weekly / monthly

- `invoice generate` per customer for the period, review `invoice lines`,
  then `invoice issue`. Issuing refuses to breach a credit limit.
- `invoice mark-overdue --as-of YYYY-MM-DD`, then
  `report customer-balances` for collections calls.
- `report delivery-variance` and `report stock-value` for loss review.

## Backup and restore

```bash
linenloop --db plant.db data backup backups/plant-2027-01-31.db
linenloop --db plant.db data export exports/plant-2027-01-31.json
linenloop --db restored.db data restore backups/plant-2027-01-31.db
```

Backups and exports are created `0600` and refuse to overwrite existing
files. Restore verifies integrity before copying anything. Keep backups
off the plant machine; the database file is the business.

## When something looks wrong

- `audit list --entity invoice` shows who did what, in order.
- `stock movements --item SHT-Q` explains any balance from the ledger.
- Errors carry stable codes (`error[conflict]: ...`); nothing is silently
  corrected, clamped, or skipped. Fix the input or the state, then retry.

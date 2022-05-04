# LLX1 fixed-format interchange

Hotel groups and hospital trusts still move delivery notes and invoices
as fixed-width batch files. LLX1 is Linenloop's format for that traffic:
one record per line, a three-letter segment tag, then fixed-width
fields. Text is left-justified and space-padded, numbers are
right-justified and zero-padded, dates are `YYYYMMDD` (`00000000` for
none), and money is integer cents.

## File structure

| Segment | Meaning |
|---|---|
| `HDR` | Header: sender (16), receiver (16), created date (8), control number (9) |
| `DEL` | Delivery: code (20), contract (20), customer (20), scheduled date (8), status (12) |
| `DLN` | Delivery line: item (20), kind (8), planned quantity (9), actual quantity (9) |
| `INV` | Invoice: code (20), customer (20), period start (8), period end (8), subtotal cents (12), tax cents (12), total cents (12), due date (8) |
| `ILN` | Invoice line: description (40), quantity (9), unit cents (12), amount cents (12) |
| `TRL` | Trailer: segment count (9), control total (15), CRC-32 checksum (8 hex) |

A file is one `HDR`, one or more documents (`DEL` with its `DLN` lines,
or `INV` with its `ILN` lines), and one `TRL`. The control total is the
sum of invoice totals in cents plus planned delivery quantities. The
checksum is the CRC-32 of every line before the trailer, each terminated
by a newline.

## Rules

- Values that do not fit their field are refused by the writer, never
  truncated. Negative numbers cannot be represented and are refused.
- The parser verifies record widths, segment order, segment count,
  control total, and checksum. Any mismatch refuses the whole file with
  the line number and the reason.
- `linenloop edi export` writes deliveries and invoices by code;
  `linenloop edi parse` verifies a received file and summarises it.

## Example

```text
HDRLINENLOOP       HTL-01          20270201000000001
DEL...
TRL...
```

The exact bytes are produced by `edi export`; the example above is
abbreviated because fixed-width records do not survive prose wrapping.

"""LLX1: the Linenloop fixed-format interchange file.

Hotel groups and hospital trusts still move delivery notes and invoices
as fixed-width batch files. LLX1 is that format, documented in
``docs/edi.md``: every record is one line, a three-letter segment tag
followed by fixed-width fields, text left-justified and space-padded,
numbers right-justified and zero-padded, dates as ``YYYYMMDD``.

A file is ``HDR``, one or more documents (``DEL`` + ``DLN`` lines, or
``INV`` + ``ILN`` lines), then ``TRL`` carrying the segment count, the
control total in cents, and a CRC-32 checksum of everything before it.
The parser verifies all three; the writer refuses values that do not
fit their field instead of truncating them silently.
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from linenloop.errors import ValidationError

# (field name, width, kind) per segment; kind: text | int | cents | date
SEGMENTS: dict[str, tuple[tuple[str, int, str], ...]] = {
    "HDR": (
        ("sender", 16, "text"),
        ("receiver", 16, "text"),
        ("created_on", 8, "date"),
        ("control", 9, "int"),
    ),
    "DEL": (
        ("code", 20, "text"),
        ("contract_code", 20, "text"),
        ("customer_code", 20, "text"),
        ("scheduled_on", 8, "date"),
        ("status", 12, "text"),
    ),
    "DLN": (
        ("item_code", 20, "text"),
        ("kind", 8, "text"),
        ("quantity_planned", 9, "int"),
        ("quantity_actual", 9, "int"),
    ),
    "INV": (
        ("code", 20, "text"),
        ("customer_code", 20, "text"),
        ("period_start", 8, "date"),
        ("period_end", 8, "date"),
        ("subtotal_cents", 12, "cents"),
        ("tax_cents", 12, "cents"),
        ("total_cents", 12, "cents"),
        ("due_on", 8, "date"),
    ),
    "ILN": (
        ("description", 40, "text"),
        ("quantity", 9, "int"),
        ("unit_cents", 12, "cents"),
        ("amount_cents", 12, "cents"),
    ),
    "TRL": (
        ("segment_count", 9, "int"),
        ("control_total_cents", 15, "cents"),
        ("checksum", 8, "text"),
    ),
}


@dataclass
class Document:
    kind: str  # delivery | invoice
    header: dict[str, Any]
    lines: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Interchange:
    sender: str
    receiver: str
    created_on: str
    control: int
    documents: list[Document] = field(default_factory=list)

    @property
    def control_total_cents(self) -> int:
        total = 0
        for document in self.documents:
            if document.kind == "invoice":
                total += int(document.header["total_cents"])
            else:
                total += sum(int(line["quantity_planned"]) for line in document.lines)
        return total


def _encode_field(segment: str, name: str, width: int, kind: str, value: Any) -> str:
    if kind == "text":
        text = "" if value is None else str(value)
        if "\n" in text or "\r" in text:
            raise ValidationError(f"{segment}.{name} contains a line break")
        if len(text) > width:
            raise ValidationError(
                f"{segment}.{name} is {len(text)} characters; the field holds {width}: {text!r}"
            )
        return text.ljust(width)
    if kind == "date":
        if value in (None, ""):
            return "00000000"
        try:
            parsed = date.fromisoformat(str(value))
        except ValueError:
            raise ValidationError(f"{segment}.{name} is not an ISO date: {value!r}") from None
        return parsed.strftime("%Y%m%d")
    number = 0 if value is None else int(value)
    if number < 0:
        raise ValidationError(f"{segment}.{name} cannot be negative in LLX1: {number}")
    digits = str(number)
    if len(digits) > width:
        raise ValidationError(f"{segment}.{name} value {number} exceeds the {width}-digit field")
    return digits.rjust(width, "0")


def _decode_field(segment: str, name: str, width: int, kind: str, raw: str) -> Any:
    if kind == "text":
        return raw.rstrip()
    if kind == "date":
        if raw == "00000000":
            return None
        try:
            return date(int(raw[0:4]), int(raw[4:6]), int(raw[6:8])).isoformat()
        except ValueError:
            raise ValidationError(f"{segment}.{name} is not a valid date: {raw!r}") from None
    if not raw.isdigit():
        raise ValidationError(f"{segment}.{name} must be zero-padded digits: {raw!r}")
    return int(raw)


def _render_segment(tag: str, values: dict[str, Any]) -> str:
    parts = [tag]
    for name, width, kind in SEGMENTS[tag]:
        if name not in values:
            raise ValidationError(f"{tag} segment is missing field {name}")
        parts.append(_encode_field(tag, name, width, kind, values[name]))
    return "".join(parts)


def _parse_segment(line: str, number: int) -> tuple[str, dict[str, Any]]:
    tag = line[:3]
    spec = SEGMENTS.get(tag)
    if spec is None:
        raise ValidationError(f"line {number}: unknown segment tag {tag!r}")
    expected = 3 + sum(width for _name, width, _kind in spec)
    if len(line) != expected:
        raise ValidationError(
            f"line {number}: {tag} record is {len(line)} characters, expected {expected}"
        )
    values: dict[str, Any] = {}
    offset = 3
    for name, width, kind in spec:
        values[name] = _decode_field(tag, name, width, kind, line[offset : offset + width])
        offset += width
    return tag, values


def render_interchange(interchange: Interchange) -> str:
    """Render an interchange to LLX1 text with control totals."""
    if not interchange.documents:
        raise ValidationError("an LLX1 file needs at least one document")
    lines = [
        _render_segment(
            "HDR",
            {
                "sender": interchange.sender,
                "receiver": interchange.receiver,
                "created_on": interchange.created_on,
                "control": interchange.control,
            },
        )
    ]
    for document in interchange.documents:
        if document.kind == "delivery":
            lines.append(_render_segment("DEL", document.header))
            lines.extend(_render_segment("DLN", line) for line in document.lines)
        elif document.kind == "invoice":
            lines.append(_render_segment("INV", document.header))
            lines.extend(_render_segment("ILN", line) for line in document.lines)
        else:
            raise ValidationError(f"unknown document kind {document.kind!r}")
    body = "\n".join(lines) + "\n"
    checksum = f"{zlib.crc32(body.encode('utf-8')) & 0xFFFFFFFF:08x}"
    trailer = _render_segment(
        "TRL",
        {
            "segment_count": len(lines) + 1,
            "control_total_cents": interchange.control_total_cents,
            "checksum": checksum,
        },
    )
    return body + trailer + "\n"


def parse_interchange(text: str) -> Interchange:
    """Parse LLX1 text, verifying segment order and control totals."""
    lines = [line for line in text.splitlines() if line != ""]
    if len(lines) < 3:
        raise ValidationError("LLX1 file needs HDR, at least one document, and TRL")
    tag, header = _parse_segment(lines[0], 1)
    if tag != "HDR":
        raise ValidationError(f"line 1: file must start with HDR, found {tag}")
    tag, trailer = _parse_segment(lines[-1], len(lines))
    if tag != "TRL":
        raise ValidationError(f"line {len(lines)}: file must end with TRL, found {tag}")
    body = "\n".join(lines[:-1]) + "\n"
    checksum = f"{zlib.crc32(body.encode('utf-8')) & 0xFFFFFFFF:08x}"
    if trailer["checksum"] != checksum:
        raise ValidationError(
            f"checksum mismatch: trailer says {trailer['checksum']}, computed {checksum}"
        )
    if trailer["segment_count"] != len(lines):
        raise ValidationError(
            f"segment count mismatch: trailer says {trailer['segment_count']},"
            f" file has {len(lines)}"
        )
    interchange = Interchange(
        sender=header["sender"],
        receiver=header["receiver"],
        created_on=header["created_on"] or "",
        control=header["control"],
    )
    current: Document | None = None
    for number, line in enumerate(lines[1:-1], start=2):
        tag, values = _parse_segment(line, number)
        if tag in ("DEL", "INV"):
            current = Document("delivery" if tag == "DEL" else "invoice", values)
            interchange.documents.append(current)
        elif tag in ("DLN", "ILN"):
            expected = "delivery" if tag == "DLN" else "invoice"
            if current is None or current.kind != expected:
                raise ValidationError(f"line {number}: {tag} without a preceding document")
            current.lines.append(values)
        else:
            raise ValidationError(f"line {number}: unexpected {tag} segment")
    if not interchange.documents:
        raise ValidationError("LLX1 file contains no documents")
    if trailer["control_total_cents"] != interchange.control_total_cents:
        raise ValidationError(
            f"control total mismatch: trailer says {trailer['control_total_cents']},"
            f" documents sum to {interchange.control_total_cents}"
        )
    return interchange

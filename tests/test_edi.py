from __future__ import annotations

import pytest

from linenloop import edi
from linenloop.errors import ValidationError


def sample() -> edi.Interchange:
    return edi.Interchange(
        sender="LINENLOOP",
        receiver="HTL-01",
        created_on="2027-02-01",
        control=42,
        documents=[
            edi.Document(
                "delivery",
                {
                    "code": "D-1",
                    "contract_code": "C-1",
                    "customer_code": "HTL-01",
                    "scheduled_on": "2027-02-02",
                    "status": "delivered",
                },
                [
                    {
                        "item_code": "SHT-Q",
                        "kind": "deliver",
                        "quantity_planned": 40,
                        "quantity_actual": 40,
                    },
                    {
                        "item_code": "SHT-Q",
                        "kind": "collect",
                        "quantity_planned": 38,
                        "quantity_actual": 37,
                    },
                ],
            ),
            edi.Document(
                "invoice",
                {
                    "code": "INV-1",
                    "customer_code": "HTL-01",
                    "period_start": "2027-01-01",
                    "period_end": "2027-01-31",
                    "subtotal_cents": 7400,
                    "tax_cents": 1480,
                    "total_cents": 8880,
                    "due_on": "2027-03-02",
                },
                [
                    {
                        "description": "Queen sheet rental",
                        "quantity": 40,
                        "unit_cents": 185,
                        "amount_cents": 7400,
                    },
                ],
            ),
        ],
    )


def test_round_trip_preserves_documents() -> None:
    text = edi.render_interchange(sample())
    parsed = edi.parse_interchange(text)
    assert parsed.sender == "LINENLOOP"
    assert parsed.control == 42
    assert [doc.kind for doc in parsed.documents] == ["delivery", "invoice"]
    assert parsed.documents[0].lines[1]["quantity_actual"] == 37
    assert parsed.documents[1].header["total_cents"] == 8880
    assert parsed.documents[1].header["due_on"] == "2027-03-02"
    assert edi.render_interchange(parsed) == text


def test_tampering_is_caught() -> None:
    text = edi.render_interchange(sample())
    tampered = text.replace("000000040", "000000041", 1)
    with pytest.raises(ValidationError, match="checksum mismatch"):
        edi.parse_interchange(tampered)
    with pytest.raises(ValidationError, match="must end with TRL"):
        edi.parse_interchange(text.rsplit("TRL", 1)[0])
    with pytest.raises(ValidationError, match="checksum mismatch"):
        edi.parse_interchange(text.replace("DLN", "XXX", 1))


def test_writer_refuses_overflow() -> None:
    bad = sample()
    bad.documents[0].header["code"] = "X" * 21
    with pytest.raises(ValidationError, match="field holds 20"):
        edi.render_interchange(bad)
    bad = sample()
    bad.documents[1].lines[0]["amount_cents"] = -5
    with pytest.raises(ValidationError, match="cannot be negative"):
        edi.render_interchange(bad)

"""CLI leaf factories: call_handler argument forwarding and exit codes."""

from __future__ import annotations

import argparse

import pytest

from linenloop.cli import common as c
from linenloop.db import Database
from linenloop.errors import ValidationError


def _args(**kwargs: object) -> argparse.Namespace:
    return argparse.Namespace(actor="ops", **kwargs)


def test_call_handler_forwards_actor_and_money(db: Database) -> None:
    seen: list[object] = []

    def fn(db_: Database, actor: str, code: str, amount_cents: int) -> dict[str, object]:
        seen.extend([db_ is db, actor, code, amount_cents])
        return {"code": code}

    handler = c.call_handler(fn, "code", "amount", actor=True, money=("amount",))
    result, status = handler(db, _args(code="HTL-01", amount="12.34"))
    assert (result, status) == ({"code": "HTL-01"}, 0)
    assert seen == [True, "ops", "HTL-01", 1234]


def test_call_handler_without_actor_and_bad_money(db: Database) -> None:
    handler = c.call_handler(lambda db_, limit: [limit], "limit")
    assert handler(db, _args(limit=5)) == ([5], 0)
    money = c.call_handler(lambda db_, amount: amount, "amount", money=("amount",))
    with pytest.raises(ValidationError):
        money(db, _args(amount="1.234"))


def test_call_handler_negative_conventions(db: Database) -> None:
    flagged = c.call_handler(lambda db_: {"below": True}, negative_key="below")
    assert flagged(db, _args())[1] == 1
    clear = c.call_handler(lambda db_: {"below": False}, negative_key="below")
    assert clear(db, _args())[1] == 0
    rows = c.call_handler(lambda db_: [{"code": "X"}], negative_rows=True)
    assert rows(db, _args())[1] == 1
    empty = c.call_handler(lambda db_: [], negative_rows=True)
    assert empty(db, _args())[1] == 0


def test_call_handler_keyword_forwards(db: Database) -> None:
    def fn(db_: Database, actor: str, code: str, *, site_code: str, fee_cents: int) -> tuple:
        return actor, code, site_code, fee_cents

    handler = c.call_handler(
        fn,
        "code",
        actor=True,
        kw={"site_code": "site"},
        money_kw={"fee_cents": ("fee", "fee")},
    )
    assert handler(db, _args(code="P-1", site="S-1", fee="2.50")) == (
        ("ops", "P-1", "S-1", 250),
        0,
    )


def test_call_handler_negative_unless_key(db: Database) -> None:
    ok = c.call_handler(lambda db_: {"compliant": True}, negative_unless_key="compliant")
    assert ok(db, _args())[1] == 0
    bad = c.call_handler(lambda db_: {"compliant": False}, negative_unless_key="compliant")
    assert bad(db, _args())[1] == 1


def test_parser_is_cached_per_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    from linenloop.cli import build_parser

    first = build_parser()
    assert build_parser() is first
    monkeypatch.setenv("LINENLOOP_DB", "other.db")
    other = build_parser()
    assert other is not first
    args = other.parse_args(["doctor"])
    assert args.db == "other.db"
    monkeypatch.delenv("LINENLOOP_DB")
    assert build_parser() is first


def test_call_handler_nested_negative_key(db: Database) -> None:
    handler = c.call_handler(
        lambda db, code: {"exchange": {"missing_sets": 2}},
        "code",
        negative_key=("exchange", "missing_sets"),
    )
    _, status = handler(db, _args(code="X"))
    assert status == 1
    handler = c.call_handler(
        lambda db, code: {"exchange": {"missing_sets": 0}},
        "code",
        negative_key=("exchange", "missing_sets"),
    )
    _, status = handler(db, _args(code="X"))
    assert status == 0


def test_spec_parses_every_token_shape() -> None:
    assert c.spec("=code name! status qty:int! cap:int seed:int=42") == (
        "code",
        ("--name", {"required": True}),
        "--status",
        ("--qty", {"type": int, "required": True}),
        ("--cap", {"type": int}),
        ("--seed", {"type": int, "default": 42}),
    )
    assert c.spec("rate:float! spread:float active:flag kind:default=energy") == (
        ("--rate", {"type": float, "required": True}),
        ("--spread", {"type": float}),
        ("--active", {"action": "store_true"}),
        ("--kind", {"default": "energy"}),
    )
    assert c.spec("@period @limit") == (*c.PERIOD_ARGS, c.LIMIT_ARG)
    assert c.spec("") == ()


def test_spec_rejects_bad_tokens_loudly() -> None:
    for bad in ("qty:intx", "rate:float=1", "when:date", "--code"):
        with pytest.raises(ValueError, match="spec word"):
            c.spec(bad)


def test_spec_joins_multiple_parts() -> None:
    assert c.spec("code!", "name! @limit") == c.spec("code! name! @limit")

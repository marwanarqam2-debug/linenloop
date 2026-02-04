"""Framework agreements: a public ceiling call-offs draw against.

A framework is the council's promise in numbers: an authority, a
term, and a ceiling in cents that the sum of live call-offs may
never exceed. Committed is not typed in -- it is recomputed from
the call-offs in ``active`` or ``completed`` whenever one moves, so
the headroom a buyer sees is the headroom there is. Frameworks move
``draft -> active <-> suspended -> expired/cancelled``; a framework
with money committed against it cannot be cancelled out from under
its call-offs.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.civic_common import (
    authority_code,
    ratio_bps,
    require_cents,
    stamp,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_active_row,
    sum_query,
)

AUTHORITY_KINDS = (
    "council",
    "municipal",
    "housing_association",
    "education",
    "health_board",
    "central_government",
)
FRAMEWORK_STATUSES = ("draft", "active", "suspended", "expired", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("suspended", "expired", "cancelled"),
    "suspended": ("active", "expired", "cancelled"),
    "expired": (),
    "cancelled": (),
}

_SELECT = "SELECT x.* FROM civic_frameworks x"


def _with_headroom(row: Row) -> Row:
    ceiling = int(row["ceiling_cents"])
    committed = int(row["committed_cents"])
    row["headroom_cents"] = ceiling - committed
    row["utilisation_bps"] = ratio_bps(committed, ceiling)
    return row


@mutation
def add_framework(
    db: Database,
    actor: str,
    code: str,
    name: str,
    authority: str,
    authority_kind: str,
    starts_on: str,
    ends_on: str,
    ceiling_cents: int,
) -> Row:
    code = v.require_code(code, "framework code")
    start, end = v.parse_period(starts_on, ends_on)
    create_coded(
        db,
        actor,
        "civic_frameworks",
        "civic_framework",
        "framework agreement",
        {
            "code": code,
            "name": v.require_text(name, "framework name"),
            "authority_code": authority_code(authority),
            "authority_kind": v.require_choice(authority_kind, AUTHORITY_KINDS, "authority kind"),
            "starts_on": start.isoformat(),
            "ends_on": end.isoformat(),
            "ceiling_cents": require_cents(ceiling_cents, "ceiling cents", 1),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_framework(db, code)


def get_framework(db: Database, code: str) -> Row:
    return _with_headroom(fetch_coded_row(db, _SELECT, code, "framework agreement"))


def list_frameworks(
    db: Database,
    status: str | None = None,
    authority: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, FRAMEWORK_STATUSES)
    rows = list_select(
        db,
        _SELECT,
        "x.authority_code, x.code",
        limit,
        ("x.status", cleaned),
        ("x.authority_code", authority or None),
    )
    return [_with_headroom(row) for row in rows]


@mutation
def set_framework_status(db: Database, actor: str, code: str, status: str) -> Row:
    framework = get_framework(db, code)
    if status.strip().lower() == "cancelled" and int(framework["committed_cents"]) > 0:
        raise ConflictError(
            f"framework {code} has {framework['committed_cents']} cents committed"
            " against it; cancel its call-offs first"
        )
    move_status(
        db,
        actor,
        "civic_frameworks",
        "civic_framework",
        "framework agreement",
        framework,
        status,
        _TRANSITIONS,
    )
    return get_framework(db, code)


def recompute_committed(db: Database, framework_id: int) -> int:
    """Committed is the live call-off sum, never a typed-in total."""
    committed = sum_query(
        db,
        "SELECT COALESCE(SUM(value_cents), 0) AS total FROM civic_calloffs"
        " WHERE framework_id = ? AND status IN ('active', 'completed')",
        (framework_id,),
    )
    db.execute(
        "UPDATE civic_frameworks SET committed_cents = ? WHERE id = ?",
        (committed, framework_id),
    )
    return committed


def require_framework(db: Database, code: str, *, active: bool = False) -> Row:
    """Fetch a framework for a dependent record, guarding its state."""
    framework = get_framework(db, code)
    if active:
        require_active_row(framework, "framework agreement", code)
    elif framework["status"] in ("expired", "cancelled"):
        raise StateError(f"framework {code} is {framework['status']}; no new records attach to it")
    return framework


def optional_framework_id(db: Database, code: str | None) -> int | None:
    """The framework a record names, or ``None`` when it names none."""
    if not code:
        return None
    return int(require_framework(db, code)["id"])


def require_within_term(framework: Row, starts_on: str, ends_on: str, what: str) -> None:
    """A dependent period must sit inside the framework term."""
    if starts_on < str(framework["starts_on"]) or ends_on > str(framework["ends_on"]):
        raise ValidationError(
            f"{what} {starts_on}..{ends_on} sits outside framework"
            f" {framework['code']} term {framework['starts_on']}..{framework['ends_on']}"
        )

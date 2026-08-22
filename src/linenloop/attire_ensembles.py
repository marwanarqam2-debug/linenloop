"""Costume ensembles: multi-piece sets that hire as one.

A pirate captain is a coat, a hat, a sash and boots; hiring the
coat alone is a different product. An ensemble names its pieces
with roles, marks which are required, and carries its own daily
rate and deposit share -- the set is priced as a set, while its
replacement value is always the sum of its pieces, recomputed from
the piece rows so it can never drift from the catalogue. A draft
ensemble can gain pieces; activation demands at least two required
pieces, because a one-piece "set" is a garment wearing a hat.
Completeness is checked again at dispatch: every required piece
must be on the rail in hireable condition, and the report names
the pieces that are not, so the counter knows what to chase.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.attire_common import CHILD_TABLES, category, require_bps, require_cents
from linenloop.attire_garments import get_garment, require_hireable
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import (
    audit_row,
    child_inserter,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    stamp,
)

ENSEMBLE_STATUSES = ("draft", "active", "retired")
_ENSEMBLE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("retired",),
    "retired": ("draft",),
}
_SELECT = "SELECT x.* FROM attire_ensembles x"
_insert_piece = child_inserter(CHILD_TABLES)


@mutation
def add_ensemble(
    db: Database,
    actor: str,
    code: str,
    name: str,
    category_name: str,
    daily_rate_cents: int,
    *,
    deposit_bps: int = 5000,
) -> Row:
    """Open a draft ensemble; pieces and activation follow."""
    code = v.require_code(code, "ensemble code")
    create_coded(
        db,
        actor,
        "attire_ensembles",
        "attire_ensemble",
        "ensemble",
        {
            "code": code,
            "name": v.require_text(name, "ensemble name"),
            "category": category(category_name),
            "daily_rate_cents": require_cents(daily_rate_cents, "daily rate", 1),
            "deposit_bps": require_bps(deposit_bps, "deposit basis points"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_ensemble(db, code)


def get_ensemble(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "ensemble")


def list_ensembles(
    db: Database,
    status: str | None = None,
    category_name: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, ENSEMBLE_STATUSES)
    cat = category(category_name) if category_name else None
    return list_select(db, _SELECT, "x.code", limit, ("x.status", cleaned), ("x.category", cat))


def ensemble_pieces(db: Database, ensemble_id: int) -> list[Row]:
    """Piece rows joined to their garments, required pieces first."""
    return db.query(
        "SELECT p.id, p.role, p.required, g.id AS garment_id, g.code AS garment_code,"
        " g.name AS garment_name, g.size_label, g.condition_grade, g.status AS garment_status,"
        " g.replacement_cents, g.cleaning_buffer_days"
        " FROM attire_ensemble_pieces p JOIN attire_garments g ON g.id = p.garment_id"
        " WHERE p.ensemble_id = ? ORDER BY p.required DESC, p.role",
        (ensemble_id,),
    )


def ensemble_replacement_cents(db: Database, ensemble_id: int) -> int:
    """Replacement value of the set: the sum of every piece, always."""
    row = db.query_one(
        "SELECT COALESCE(SUM(g.replacement_cents), 0) AS total"
        " FROM attire_ensemble_pieces p JOIN attire_garments g ON g.id = p.garment_id"
        " WHERE p.ensemble_id = ?",
        (ensemble_id,),
    )
    return int(row["total"]) if row else 0


def ensemble_buffer_days(db: Database, ensemble_id: int) -> int:
    """The set's cleaning buffer is its slowest piece's buffer."""
    row = db.query_one(
        "SELECT COALESCE(MAX(g.cleaning_buffer_days), 0) AS days"
        " FROM attire_ensemble_pieces p JOIN attire_garments g ON g.id = p.garment_id"
        " WHERE p.ensemble_id = ?",
        (ensemble_id,),
    )
    return int(row["days"]) if row else 0


def completeness(db: Database, code: str) -> Row:
    """Whether the set could honestly leave the counter today.

    A required piece blocks dispatch when it is retired, in repair,
    in poor condition, or physically out (hired or in cleaning).
    Optional pieces are reported but never block: the set is still
    itself without the feather in the hat.
    """
    ensemble = get_ensemble(db, code)
    pieces = ensemble_pieces(db, int(ensemble["id"]))
    blocking: list[str] = []
    for piece in pieces:
        unfit = piece["garment_status"] != "available" or piece["condition_grade"] == "poor"
        piece["fit"] = not unfit
        if unfit and int(piece["required"]) == 1:
            blocking.append(str(piece["garment_code"]))
    return {
        "code": code,
        "status": ensemble["status"],
        "pieces": pieces,
        "required_pieces": sum(1 for p in pieces if int(p["required"]) == 1),
        "blocking_pieces": blocking,
        "replacement_cents": ensemble_replacement_cents(db, int(ensemble["id"])),
        "complete": ensemble["status"] == "active" and not blocking and bool(pieces),
    }


def ensemble_detail(db: Database, code: str) -> Row:
    ensemble = get_ensemble(db, code)
    report = completeness(db, code)
    ensemble["pieces"] = report["pieces"]
    ensemble["required_pieces"] = report["required_pieces"]
    ensemble["blocking_pieces"] = report["blocking_pieces"]
    ensemble["replacement_cents"] = report["replacement_cents"]
    ensemble["complete"] = report["complete"]
    return ensemble


@mutation
def add_piece(
    db: Database,
    actor: str,
    ensemble_code: str,
    garment_code: str,
    role: str,
    *,
    required: bool = True,
) -> Row:
    """Bind one garment into a draft ensemble under a unique role."""
    ensemble = get_ensemble(db, ensemble_code)
    if ensemble["status"] != "draft":
        raise StateError(
            f"ensemble {ensemble_code} is {ensemble['status']}; pieces change only in draft"
        )
    garment = get_garment(db, garment_code)
    require_hireable(garment)
    cleaned_role = v.require_text(role, "piece role", 60).lower()
    clash = db.query_one(
        "SELECT id FROM attire_ensemble_pieces WHERE ensemble_id = ?"
        " AND (garment_id = ? OR role = ?)",
        (ensemble["id"], garment["id"], cleaned_role),
    )
    if clash:
        raise ConflictError(
            f"ensemble {ensemble_code} already has garment {garment_code} or role {cleaned_role}"
        )
    _insert_piece(
        db,
        "attire_ensemble_pieces",
        {
            "ensemble_id": ensemble["id"],
            "garment_id": garment["id"],
            "role": cleaned_role,
            "required": 1 if required else 0,
        },
    )
    audit_row(
        db,
        actor,
        "attire_ensemble.piece_add",
        "attire_ensemble",
        int(ensemble["id"]),
        {
            "code": ensemble_code,
            "garment": garment_code,
            "role": cleaned_role,
            "required": bool(required),
        },
    )
    return ensemble_detail(db, ensemble_code)


@mutation
def set_ensemble_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Activate a complete draft, retire a set, or reopen to draft."""
    ensemble = get_ensemble(db, code)
    target = v.require_choice(status, ENSEMBLE_STATUSES, "status")
    if target == "active":
        report = completeness(db, code)
        if int(report["required_pieces"]) < 2:
            raise StateError(f"ensemble {code} needs at least two required pieces to activate")
        if report["blocking_pieces"]:
            raise StateError(
                f"ensemble {code} has unfit required pieces: {', '.join(report['blocking_pieces'])}"
            )
    if target == "retired":
        open_hires = db.query_one(
            "SELECT COUNT(*) AS n FROM attire_bookings WHERE ensemble_id = ?"
            " AND status IN ('reserved', 'confirmed', 'dispatched')",
            (ensemble["id"],),
        )
        if open_hires and int(open_hires["n"]) > 0:
            raise StateError(f"ensemble {code} has open bookings; settle or cancel them first")
    move_status(
        db,
        actor,
        "attire_ensembles",
        "attire_ensemble",
        "ensemble",
        ensemble,
        target,
        _ENSEMBLE_TRANSITIONS,
    )
    return ensemble_detail(db, code)

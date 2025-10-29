"""Asset disposal and register summary reporting."""

from __future__ import annotations

from typing import Any

from linenloop import gl, periods
from linenloop import validation as v
from linenloop.assets import get_asset, list_assets
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError

ASSET_KINDS = ("machine", "vehicle", "plant_equipment", "it", "other")
METHODS = ("straight_line", "declining_balance")
ASSET_STATUSES = ("active", "disposed", "written_off")


@mutation
@mutation
def dispose_asset(
    db: Database, actor: str, code: str, disposed_on: str, proceeds_cents: int
) -> Row:
    asset = get_asset(db, code)
    if asset["status"] != "active":
        raise StateError(f"asset {code} is {asset['status']}")
    disposed = v.parse_date(disposed_on, "disposal date")
    if disposed < v.parse_date(str(asset["acquired_on"]), "acquired date"):
        raise ValidationError("disposal cannot precede acquisition")
    v.require_int(proceeds_cents, "proceeds", minimum=0)
    periods.require_open_for_date(db, disposed.isoformat(), "dispose an asset")
    book = int(asset["book_value_cents"])
    gain = proceeds_cents - book
    lines: list[gl.Line] = []
    if proceeds_cents:
        lines.append((gl.mapped_account(db, "cash"), proceeds_cents, 0, "", ""))
    if int(asset["accumulated_cents"]):
        lines.append(
            (
                gl.mapped_account(db, "accumulated_depreciation"),
                int(asset["accumulated_cents"]),
                0,
                "",
                "",
            )
        )
    if gain < 0:
        lines.append(
            (
                gl.mapped_account(db, "asset_disposal"),
                -gain,
                0,
                str(asset["cost_centre_code"]),
                str(asset["plant_code"] or ""),
            )
        )
    lines.append((gl.mapped_account(db, "fixed_assets"), 0, int(asset["cost_cents"]), "", ""))
    if gain > 0:
        lines.append(
            (
                gl.mapped_account(db, "asset_disposal"),
                0,
                gain,
                str(asset["cost_centre_code"]),
                str(asset["plant_code"] or ""),
            )
        )
    entry = gl.create_entry(
        db,
        actor,
        f"JE-DISP-{code}",
        disposed.isoformat(),
        lines,
        memo=f"disposal of {code}",
        source_kind="asset_disposal",
        source_code=code,
    )
    gl.post_entry(db, actor, str(entry["code"]))
    db.execute(
        "UPDATE fixed_assets SET status = 'disposed', disposed_on = ?,"
        " disposal_cents = ? WHERE id = ?",
        (disposed.isoformat(), proceeds_cents, asset["id"]),
    )
    db.audit(
        actor,
        "asset.dispose",
        "fixed_asset",
        int(asset["id"]),
        {"code": code, "proceeds_cents": proceeds_cents, "gain_cents": gain},
    )
    result = get_asset(db, code)
    result["gain_cents"] = gain
    return result


def asset_register_summary(db: Database, as_of: str) -> dict[str, Any]:
    day = v.parse_date(as_of, "as of")
    rows = list_assets(db)
    by_kind: dict[str, dict[str, int]] = {}
    for row in rows:
        entry = by_kind.setdefault(
            str(row["kind"]), {"assets": 0, "cost_cents": 0, "book_value_cents": 0}
        )
        entry["assets"] += 1
        entry["cost_cents"] += int(row["cost_cents"])
        if row["status"] == "active":
            entry["book_value_cents"] += int(row["book_value_cents"])
    fully = [
        str(row["code"])
        for row in rows
        if row["status"] == "active" and int(row["book_value_cents"]) <= int(row["residual_cents"])
    ]
    return {
        "as_of": day.isoformat(),
        "by_kind": by_kind,
        "total_cost_cents": sum(int(r["cost_cents"]) for r in rows),
        "total_book_value_cents": sum(
            int(r["book_value_cents"]) for r in rows if r["status"] == "active"
        ),
        "fully_depreciated": fully,
    }

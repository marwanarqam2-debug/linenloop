"""Fixed-asset register and depreciation.

Machines and vehicles already exist operationally; the register adds
the financial view: acquisition cost, residual value, useful life and
method. Depreciation runs monthly by period, straight-line or
declining-balance, never below residual value, and each run posts a
balanced journal (debit depreciation expense, credit accumulated
depreciation) tagged with the asset's cost centre and plant so budget
actuals pick it up. Disposal writes the remaining book value against
proceeds through the disposal role.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from linenloop import gl, periods
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.machines import get_machine
from linenloop.plants import get_plant
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.validation import (
    check_listing,
    parse_date,
    require_choice,
    require_code,
    require_int,
    require_text,
)
from linenloop.vehicles import get_vehicle

ASSET_KINDS = ("machine", "vehicle", "plant_equipment", "it", "other")
METHODS = ("straight_line", "declining_balance")
ASSET_STATUSES = ("active", "disposed", "written_off")


@mutation
def register_asset(
    db: Database,
    actor: str,
    code: str,
    name: str,
    kind: str,
    acquired_on: str,
    cost_cents: int,
    life_months: int,
    residual_cents: int = 0,
    method: str = "straight_line",
    machine_code: str | None = None,
    vehicle_code: str | None = None,
    plant_code: str | None = None,
    cost_centre_code: str = "",
) -> Row:
    code = require_code(code)
    kind = require_choice(kind, ASSET_KINDS, "asset kind")
    method = require_choice(method, METHODS, "depreciation method")
    acquired = parse_date(acquired_on, "acquired date")
    require_int(cost_cents, "cost", minimum=1)
    require_int(residual_cents, "residual value", minimum=0)
    require_int(life_months, "life months", minimum=1, maximum=600)
    if residual_cents >= cost_cents:
        raise ValidationError("residual value must be below cost")
    ensure_new_code(db, "fixed_assets", code, "fixed asset")
    check_asset_link_unique(db, machine_code, vehicle_code)
    machine_id = vehicle_id = plant_id = None
    if machine_code:
        machine = get_machine(db, machine_code)
        machine_id = int(machine["id"])
        plant_id = int(machine["plant_id"])
    if vehicle_code:
        vehicle_id = int(get_vehicle(db, vehicle_code)["id"])
    if plant_code:
        plant_id = int(get_plant(db, plant_code)["id"])
    if cost_centre_code:
        gl.get_cost_centre(db, cost_centre_code)
    if kind == "machine" and machine_id is None:
        raise ValidationError("a machine asset must name its machine")
    if kind == "vehicle" and vehicle_id is None:
        raise ValidationError("a vehicle asset must name its vehicle")
    cursor = db.execute(
        "INSERT INTO fixed_assets (code, name, kind, machine_id, vehicle_id, plant_id,"
        " cost_centre_code, acquired_on, cost_cents, residual_cents, life_months,"
        " method, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            require_text(name, "name"),
            kind,
            machine_id,
            vehicle_id,
            plant_id,
            cost_centre_code,
            acquired.isoformat(),
            cost_cents,
            residual_cents,
            life_months,
            method,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "asset.register",
        "fixed_asset",
        int(cursor.lastrowid or 0),
        {"code": code, "kind": kind, "cost_cents": cost_cents},
    )
    return get_asset(db, code)


_SELECT = (
    "SELECT fa.*, m.code AS machine_code, v.code AS vehicle_code, p.code AS plant_code,"
    " COALESCE((SELECT SUM(amount_cents) FROM depreciation_lines dl"
    "   WHERE dl.asset_id = fa.id), 0) AS accumulated_cents"
    " FROM fixed_assets fa"
    " LEFT JOIN machines m ON m.id = fa.machine_id"
    " LEFT JOIN vehicles v ON v.id = fa.vehicle_id"
    " LEFT JOIN plants p ON p.id = fa.plant_id"
)


def _with_book_value(row: Row) -> Row:
    row["book_value_cents"] = int(row["cost_cents"]) - int(row["accumulated_cents"])
    return row


def get_asset(db: Database, code: str) -> Row:
    return _with_book_value(fetch_by_code(db, _SELECT + " WHERE fa.code = ?", code, "fixed asset"))


def list_assets(
    db: Database,
    kind: str | None = None,
    status: str | None = None,
    plant_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    check_listing(limit)
    rows = [
        _with_book_value(row) for row in db.query(_SELECT + " ORDER BY fa.code LIMIT ?", (limit,))
    ]
    if kind is not None:
        rows = [row for row in rows if row["kind"] == kind]
    if status is not None:
        rows = [row for row in rows if row["status"] == status]
    if plant_code is not None:
        rows = [row for row in rows if row["plant_code"] == plant_code]
    return rows


def monthly_charge(asset: Row, accumulated_cents: int, months_elapsed: int) -> int:
    """One month's depreciation, capped so book value stays >= residual."""
    cost, residual = int(asset["cost_cents"]), int(asset["residual_cents"])
    life = int(asset["life_months"])
    book = cost - accumulated_cents
    if book <= residual or months_elapsed >= life:
        return 0
    if asset["method"] == "straight_line":
        charge = (cost - residual) // life
        if months_elapsed == life - 1:
            charge = book - residual  # final month absorbs rounding
    else:
        # Double-declining on book value, floored at the straight-line
        # remainder so the asset still reaches residual by end of life.
        declining = book * 2 // life
        straight = (book - residual) // max(1, life - months_elapsed)
        charge = max(declining, straight)
    return min(charge, book - residual)


def _months_between(acquired: date, period_end: date) -> int:
    months = (period_end.year - acquired.year) * 12 + period_end.month - acquired.month
    return months + (1 if period_end.day >= acquired.day else 0)


def depreciation_schedule(db: Database, code: str) -> list[Row]:
    asset = get_asset(db, code)
    return db.query(
        "SELECT period_code, period_end, amount_cents, accumulated_cents,"
        " book_value_cents, journal_code FROM depreciation_lines"
        " WHERE asset_id = ? ORDER BY period_code",
        (asset["id"],),
    )


@mutation
def run_depreciation(db: Database, actor: str, period_code: str) -> dict[str, Any]:
    """Depreciate every active asset for one period and journal it."""
    starts, ends = periods.period_bounds(period_code)
    periods.require_open_for_date(db, ends.isoformat(), "post depreciation")
    expense_account = gl.mapped_account(db, "depreciation_expense")
    accumulated_account = gl.mapped_account(db, "accumulated_depreciation")
    lines: list[gl.Line] = []
    charged: list[dict[str, Any]] = []
    for asset in list_assets(db, status="active"):
        acquired = parse_date(str(asset["acquired_on"]), "acquired date")
        if acquired > ends:
            continue
        done = db.query_one(
            "SELECT id FROM depreciation_lines WHERE asset_id = ? AND period_code = ?",
            (asset["id"], period_code),
        )
        if done:
            continue
        months_done = db.query_one(
            "SELECT COUNT(*) AS n FROM depreciation_lines WHERE asset_id = ?",
            (asset["id"],),
        )
        elapsed = int(months_done["n"]) if months_done else 0
        charge = monthly_charge(asset, int(asset["accumulated_cents"]), elapsed)
        if charge <= 0:
            continue
        accumulated = int(asset["accumulated_cents"]) + charge
        db.execute(
            "INSERT INTO depreciation_lines (asset_id, period_code, period_end,"
            " amount_cents, accumulated_cents, book_value_cents, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                asset["id"],
                period_code,
                ends.isoformat(),
                charge,
                accumulated,
                int(asset["cost_cents"]) - accumulated,
                utc_now(),
            ),
        )
        lines.append(
            (
                expense_account,
                charge,
                0,
                str(asset["cost_centre_code"]),
                str(asset["plant_code"] or ""),
            )
        )
        charged.append(
            {
                "asset_code": asset["code"],
                "amount_cents": charge,
                "book_value_cents": int(asset["cost_cents"]) - accumulated,
            }
        )
    journal_code = ""
    if lines:
        total = sum(line[1] for line in lines)
        lines.append((accumulated_account, 0, total, "", ""))
        entry = gl.create_entry(
            db,
            actor,
            f"JE-DEP-{period_code}",
            ends.isoformat(),
            lines,
            memo=f"depreciation {period_code}",
            source_kind="depreciation",
            source_code=period_code,
        )
        journal_code = str(entry["code"])
        gl.post_entry(db, actor, journal_code)
        db.execute(
            "UPDATE depreciation_lines SET journal_code = ? WHERE period_code = ?",
            (journal_code, period_code),
        )
    db.audit(
        actor,
        "asset.depreciation",
        "fixed_asset",
        0,
        {
            "period": period_code,
            "assets": len(charged),
            "total_cents": sum(int(c["amount_cents"]) for c in charged),
        },
    )
    _ = starts
    return {
        "period_code": period_code,
        "journal_code": journal_code,
        "charged": charged,
        "total_cents": sum(int(c["amount_cents"]) for c in charged),
    }


@mutation
def dispose_asset(
    db: Database, actor: str, code: str, disposed_on: str, proceeds_cents: int
) -> Row:
    asset = get_asset(db, code)
    if asset["status"] != "active":
        raise StateError(f"asset {code} is {asset['status']}")
    disposed = parse_date(disposed_on, "disposal date")
    if disposed < parse_date(str(asset["acquired_on"]), "acquired date"):
        raise ValidationError("disposal cannot precede acquisition")
    require_int(proceeds_cents, "proceeds", minimum=0)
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
    day = parse_date(as_of, "as of")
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


def check_asset_link_unique(
    db: Database, machine_code: str | None, vehicle_code: str | None
) -> None:
    """One register entry per machine/vehicle (guard for callers)."""
    if machine_code:
        machine = get_machine(db, machine_code)
        row = db.query_one("SELECT code FROM fixed_assets WHERE machine_id = ?", (machine["id"],))
        if row:
            raise ConflictError(f"machine {machine_code} already registered as {row['code']}")
    if vehicle_code:
        vehicle = get_vehicle(db, vehicle_code)
        row = db.query_one("SELECT code FROM fixed_assets WHERE vehicle_id = ?", (vehicle["id"],))
        if row:
            raise ConflictError(f"vehicle {vehicle_code} already registered as {row['code']}")

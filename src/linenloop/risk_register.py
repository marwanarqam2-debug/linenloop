"""Risk register: scored risks, their controls, reviews and appetite.

A risk is scored twice -- inherent (before controls) and residual
(after) -- each likelihood x impact on 1..5 scales, because the gap
between the two numbers is exactly what the controls are claimed to
buy. Residual may never exceed inherent: controls that make a risk
worse are a data error, not a finding. Closing a risk whose residual
score still breaches its category appetite is refused; accepting it
is a separate, explicit status so the breach stays visible.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import check_transition, ensure_new_code, fetch_by_code, optional_where
from linenloop.risk_common import band, linked_id, optional_plant_id, optional_staff_id, score

RISK_CATEGORIES = (
    "operational",
    "safety",
    "environmental",
    "financial",
    "compliance",
    "people",
    "technology",
    "supply_chain",
    "reputational",
)
RISK_TREATMENTS = ("mitigate", "accept", "transfer", "avoid")
RISK_STATUSES = ("open", "monitoring", "accepted", "closed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("monitoring", "accepted", "closed"),
    "monitoring": ("open", "accepted", "closed"),
    "accepted": ("open", "monitoring", "closed"),
    "closed": (),
}

_SELECT = (
    "SELECT r.*, s.code AS owner_code, p.code AS plant_code, i.code AS incident_code,"
    " r.inherent_likelihood * r.inherent_impact AS inherent_score,"
    " r.residual_likelihood * r.residual_impact AS residual_score,"
    " (SELECT COUNT(*) FROM risk_controls c WHERE c.risk_id = r.id"
    "   AND c.status = 'active') AS active_controls"
    " FROM risk_entries r LEFT JOIN staff s ON s.id = r.owner_staff_id"
    " LEFT JOIN plants p ON p.id = r.plant_id"
    " LEFT JOIN incidents i ON i.id = r.incident_id"
)


def _decorate(row: Row) -> Row:
    row["inherent_band"] = band(int(row["inherent_score"]))
    row["residual_band"] = band(int(row["residual_score"]))
    return row


def _check_scores(inh_l: int, inh_i: int, res_l: int, res_i: int) -> tuple[int, int]:
    inherent, residual = score(inh_l, inh_i), score(res_l, res_i)
    if residual > inherent:
        raise ConflictError(
            f"residual score {residual} exceeds inherent score {inherent};"
            " controls cannot make a risk worse on paper"
        )
    return inherent, residual


@mutation
def add_risk(
    db: Database,
    actor: str,
    code: str,
    title: str,
    category: str,
    inherent_likelihood: int,
    inherent_impact: int,
    residual_likelihood: int,
    residual_impact: int,
    identified_on: str,
    review_due_on: str,
    owner_code: str | None = None,
    plant_code: str | None = None,
    incident_code: str | None = None,
    treatment: str = "mitigate",
    description: str = "",
    cause: str = "",
    consequence: str = "",
) -> Row:
    code = v.require_code(code, "risk code")
    _check_scores(inherent_likelihood, inherent_impact, residual_likelihood, residual_impact)
    identified = v.parse_date(identified_on, "identified date")
    review_due = v.parse_date(review_due_on, "review due date")
    if review_due < identified:
        raise ConflictError("review due date cannot precede the identified date")
    ensure_new_code(db, "risk_entries", code, "risk")
    cursor = db.execute(
        "INSERT INTO risk_entries (code, title, category, description, cause, consequence,"
        " owner_staff_id, plant_id, incident_id, inherent_likelihood, inherent_impact,"
        " residual_likelihood, residual_impact, treatment, identified_on, review_due_on,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(title, "title"),
            v.require_choice(category, RISK_CATEGORIES, "category"),
            v.optional_text(description, "description", 2000),
            v.optional_text(cause, "cause", 1000),
            v.optional_text(consequence, "consequence", 1000),
            optional_staff_id(db, owner_code),
            optional_plant_id(db, plant_code),
            linked_id(db, "incidents", incident_code, "incident"),
            inherent_likelihood,
            inherent_impact,
            residual_likelihood,
            residual_impact,
            v.require_choice(treatment, RISK_TREATMENTS, "treatment"),
            identified.isoformat(),
            review_due.isoformat(),
            utc_now(),
        ),
    )
    db.audit(actor, "risk.add", "risk", int(cursor.lastrowid or 0), {"code": code})
    return get_risk(db, code)


def get_risk(db: Database, code: str) -> Row:
    return _decorate(fetch_by_code(db, f"{_SELECT} WHERE r.code = ?", code, "risk", "risk code"))


def list_risks(
    db: Database,
    status: str | None = None,
    category: str | None = None,
    owner_code: str | None = None,
    plant_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, RISK_STATUSES)
    if category is not None:
        category = v.require_choice(category, RISK_CATEGORIES, "category")
    where, params = optional_where(
        ("r.status", status),
        ("r.category", category),
        ("s.code", owner_code),
        ("p.code", plant_code),
    )
    rows = db.query(
        f"{_SELECT}{where} ORDER BY residual_score DESC, r.code LIMIT ?", (*params, limit)
    )
    return [_decorate(row) for row in rows]


@mutation
def rescore_risk(
    db: Database,
    actor: str,
    code: str,
    inherent_likelihood: int,
    inherent_impact: int,
    residual_likelihood: int,
    residual_impact: int,
) -> Row:
    risk = get_risk(db, code)
    if risk["status"] == "closed":
        raise StateError(f"risk {code} is closed; its scores are final")
    inherent, residual = _check_scores(
        inherent_likelihood, inherent_impact, residual_likelihood, residual_impact
    )
    db.execute(
        "UPDATE risk_entries SET inherent_likelihood = ?, inherent_impact = ?,"
        " residual_likelihood = ?, residual_impact = ? WHERE id = ?",
        (inherent_likelihood, inherent_impact, residual_likelihood, residual_impact, risk["id"]),
    )
    db.audit(
        actor,
        "risk.rescore",
        "risk",
        int(risk["id"]),
        {"code": code, "inherent_score": inherent, "residual_score": residual},
    )
    return get_risk(db, code)


def appetite_for(db: Database, category: str) -> int | None:
    row = db.query_one(
        "SELECT max_residual_score FROM risk_appetite WHERE category = ?",
        (v.require_choice(category, RISK_CATEGORIES, "category"),),
    )
    return int(row["max_residual_score"]) if row else None


@mutation
def set_appetite(db: Database, actor: str, category: str, max_residual_score: int) -> Row:
    category = v.require_choice(category, RISK_CATEGORIES, "category")
    v.require_int(max_residual_score, "maximum residual score", 1, 25)
    db.execute(
        "INSERT INTO risk_appetite (category, max_residual_score, actor, updated_at)"
        " VALUES (?, ?, ?, ?) ON CONFLICT(category) DO UPDATE SET"
        " max_residual_score = excluded.max_residual_score, actor = excluded.actor,"
        " updated_at = excluded.updated_at",
        (category, max_residual_score, actor, utc_now()),
    )
    db.audit(
        actor,
        "risk.appetite",
        "risk_appetite",
        None,
        {"category": category, "max_residual_score": max_residual_score},
    )
    return {"category": category, "max_residual_score": max_residual_score, "actor": actor}


def list_appetite(db: Database) -> list[Row]:
    return db.query("SELECT * FROM risk_appetite ORDER BY category")


@mutation
def set_risk_status(db: Database, actor: str, code: str, status: str, on: str | None = None) -> Row:
    status = v.require_choice(status, RISK_STATUSES, "status")
    risk = get_risk(db, code)
    check_transition(str(risk["status"]), status, _TRANSITIONS, "risk", code)
    if status == "closed":
        limit = appetite_for(db, str(risk["category"]))
        if limit is not None and int(risk["residual_score"]) > limit:
            raise ConflictError(
                f"risk {code} residual score {risk['residual_score']} breaches the"
                f" {risk['category']} appetite of {limit}; accept it explicitly or mitigate"
            )
    closed_on = v.parse_date(on, "closed date").isoformat() if status == "closed" and on else None
    if status == "closed" and closed_on is None:
        from datetime import date

        closed_on = date.today().isoformat()
    db.execute(
        "UPDATE risk_entries SET status = ?, closed_on = ? WHERE id = ?",
        (status, closed_on, risk["id"]),
    )
    db.audit(actor, "risk.status", "risk", int(risk["id"]), {"code": code, "to": status})
    return get_risk(db, code)

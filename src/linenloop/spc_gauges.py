"""Gauge registry and calibration certificates.

A measurement is only as good as the gauge that made it, so the
registry records each gauge's resolution and the tolerance it is
expected to discriminate, and every calibration certificate
against it: as-found and as-left error, expanded uncertainty,
the laboratory, the due date, and -- the linkage that makes the
record auditable -- the gauge R&R study code that qualified the
gauge for use. A certificate whose as-left error exceeds the
gauge tolerance cannot pass; a failed certificate quarantines
the gauge until a later pass returns it to service. Due reports
are as-of an explicit date: nothing reads the clock.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.records import audit_row, create_coded, fetch_coded_row, list_select, move_status
from linenloop.spc_common import (
    require_cents,
    require_milli,
    stamp,
)

GAUGE_STATUSES = ("active", "quarantined", "retired")
_GAUGE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("quarantined", "retired"),
    "quarantined": ("active", "retired"),
    "retired": (),
}
CAL_RESULTS = ("pass", "adjusted", "fail")

_GAUGE_SELECT = "SELECT x.* FROM spc_gauges x"
_CAL_SELECT = (
    "SELECT x.*, g.code AS gauge_code FROM spc_calibrations x"
    " JOIN spc_gauges g ON g.id = x.gauge_id"
)


@mutation
def add_gauge(
    db: Database,
    actor: str,
    code: str,
    name: str,
    gauge_kind: str,
    serial_no: str,
    resolution_milli: int,
    tolerance_milli: int = 0,
) -> Row:
    code = v.require_code(code, "gauge code")
    resolution = require_milli(resolution_milli, "resolution milli", 1)
    tolerance = require_milli(tolerance_milli, "tolerance milli", 0)
    if tolerance and resolution * 10 > tolerance:
        raise ValidationError(
            f"resolution {resolution} milli cannot discriminate a {tolerance} milli"
            " tolerance; the 10:1 rule needs resolution at most a tenth of tolerance"
        )
    create_coded(
        db,
        actor,
        "spc_gauges",
        "spc_gauge",
        "gauge",
        {
            "code": code,
            "name": v.require_text(name, "gauge name"),
            "gauge_kind": v.require_text(gauge_kind, "gauge kind"),
            "serial_no": v.require_text(serial_no, "serial number"),
            "resolution_milli": resolution,
            "tolerance_milli": tolerance,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_gauge(db, code)


def get_gauge(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _GAUGE_SELECT, code, "gauge")


def list_gauges(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, GAUGE_STATUSES)
    return list_select(db, _GAUGE_SELECT, "x.code", limit, ("x.status", cleaned))


@mutation
def set_gauge_status(db: Database, actor: str, code: str, status: str) -> Row:
    gauge = get_gauge(db, code)
    move_status(db, actor, "spc_gauges", "spc_gauge", "gauge", gauge, status, _GAUGE_TRANSITIONS)
    return get_gauge(db, code)


def require_usable_gauge(db: Database, code: str) -> Row:
    """The gauge a study or chart may rely on, or a loud refusal."""
    gauge = get_gauge(db, code)
    if gauge["status"] != "active":
        raise StateError(f"gauge {code} is {gauge['status']}; only an active gauge may be used")
    return gauge


@mutation
def add_calibration(
    db: Database,
    actor: str,
    code: str,
    gauge_code: str,
    cert_no: str,
    lab: str,
    calibrated_on: str,
    due_on: str,
    as_found_error_milli: int = 0,
    as_left_error_milli: int = 0,
    uncertainty_milli: int = 0,
    result: str = "pass",
    cost_cents: int = 0,
    msa_study_code: str = "",
) -> Row:
    code = v.require_code(code, "calibration code")
    calibrated = v.parse_date(calibrated_on, "calibrated on")
    due = v.parse_date(due_on, "due on")
    if due < calibrated:
        raise ValidationError("calibration due date precedes the calibration date")
    outcome = v.require_choice(result, CAL_RESULTS, "calibration result")
    as_left = require_milli(as_left_error_milli, "as-left error milli")
    gauge = get_gauge(db, gauge_code)
    if gauge["status"] == "retired":
        raise StateError(f"gauge {gauge_code} is retired; it cannot be calibrated")
    tolerance = int(gauge["tolerance_milli"])
    if outcome == "pass" and tolerance and abs(as_left) > tolerance:
        raise ValidationError(
            f"as-left error {as_left} milli exceeds gauge tolerance {tolerance} milli;"
            " the certificate cannot pass"
        )
    if msa_study_code:
        study = db.query_one(
            "SELECT gauge_id FROM spc_msa_studies WHERE code = ?", (msa_study_code,)
        )
        if study is None:
            raise ValidationError(f"no such MSA study: {msa_study_code}")
        if int(study["gauge_id"]) != int(gauge["id"]):
            raise ValidationError(
                f"MSA study {msa_study_code} qualified a different gauge than {gauge_code}"
            )
    create_coded(
        db,
        actor,
        "spc_calibrations",
        "spc_calibration",
        "calibration certificate",
        {
            "code": code,
            "gauge_id": int(gauge["id"]),
            "cert_no": v.require_text(cert_no, "certificate number"),
            "lab": v.require_text(lab, "laboratory"),
            "calibrated_on": calibrated.isoformat(),
            "due_on": due.isoformat(),
            "as_found_error_milli": require_milli(as_found_error_milli, "as-found error milli"),
            "as_left_error_milli": as_left,
            "uncertainty_milli": require_milli(uncertainty_milli, "uncertainty milli", 0),
            "result": outcome,
            "cost_cents": require_cents(cost_cents, "calibration cost cents"),
            "msa_study_code": msa_study_code.strip(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    # A failed certificate quarantines the gauge; a later pass or
    # adjustment is what returns a quarantined gauge to service.
    if outcome == "fail" and gauge["status"] == "active":
        set_gauge_status(db, actor, gauge_code, "quarantined")
    elif outcome in ("pass", "adjusted") and gauge["status"] == "quarantined":
        set_gauge_status(db, actor, gauge_code, "active")
    return get_calibration(db, code)


def get_calibration(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _CAL_SELECT, code, "calibration certificate")


def list_calibrations(db: Database, gauge_code: str | None = None, limit: int = 500) -> list[Row]:
    v.check_listing(limit)
    return list_select(db, _CAL_SELECT, "x.due_on, x.code", limit, ("g.code", gauge_code or None))


def latest_calibration(db: Database, gauge_id: int) -> Row | None:
    """The most recent recorded certificate for one gauge."""
    return db.query_one(
        "SELECT * FROM spc_calibrations WHERE gauge_id = ? AND status = 'recorded'"
        " ORDER BY calibrated_on DESC, id DESC LIMIT 1",
        (gauge_id,),
    )


def calibration_due(db: Database, as_of: str, within_days: int = 30) -> list[Row]:
    """Active gauges overdue or due within the window, worst first.

    A gauge with no certificate at all is reported overdue with
    an empty due date: uncalibrated is not a neutral state.
    """
    day = v.parse_date(as_of, "as of date")
    v.require_int(within_days, "within days", 0, 3650)
    rows: list[Row] = []
    for gauge in list_gauges(db, status="active", limit=10000):
        cert = latest_calibration(db, int(gauge["id"]))
        if cert is None:
            rows.append(
                {
                    "gauge_code": str(gauge["code"]),
                    "cert_no": "",
                    "due_on": "",
                    "days_left": -(10**6),
                    "overdue": True,
                }
            )
            continue
        due = v.parse_date(str(cert["due_on"]), "due on")
        days_left = (due - day).days
        if days_left <= within_days:
            rows.append(
                {
                    "gauge_code": str(gauge["code"]),
                    "cert_no": str(cert["cert_no"]),
                    "due_on": due.isoformat(),
                    "days_left": days_left,
                    "overdue": days_left < 0,
                }
            )
    rows.sort(key=lambda row: (int(row["days_left"]), str(row["gauge_code"])))
    return rows


@mutation
def void_calibration(db: Database, actor: str, code: str, reason: str) -> Row:
    """Void a certificate entered in error; the row stays as record."""
    cert = get_calibration(db, code)
    if cert["status"] != "recorded":
        raise StateError(f"calibration {code} is {cert['status']}; it cannot be voided")
    db.execute("UPDATE spc_calibrations SET status = 'void' WHERE id = ?", (cert["id"],))
    audit_row(
        db,
        actor,
        "spc_calibration.void",
        "spc_calibration",
        int(cert["id"]),
        {"code": code, "reason": v.require_text(reason, "void reason")},
    )
    return get_calibration(db, code)

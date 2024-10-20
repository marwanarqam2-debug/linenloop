"""Price experiment results: arm totals, verdicts, decisions.

Split from :mod:`linenloop.price_experiments` at the read/decide seam:
running a test and judging it change for different reasons.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError
from linenloop.experiment_reports import analyse_experiment
from linenloop.experiments import set_experiment_status
from linenloop.price_experiments import _TRANSITIONS, DECISIONS, breach_count, get_price_experiment
from linenloop.records import check_transition
from linenloop.tenders_common import margin_bps


def _arm_totals(db: Database, test_id: int) -> dict[str, Row]:
    arms: dict[str, Row] = {}
    for variant in ("control", "treatment"):
        row = db.query_one(
            "SELECT COUNT(*) AS n, COALESCE(SUM(revenue_cents), 0) AS revenue,"
            " COALESCE(SUM(cost_cents), 0) AS cost, COALESCE(SUM(pieces), 0) AS pieces,"
            " COALESCE(SUM(breach), 0) AS breaches FROM price_experiment_observations"
            " WHERE price_experiment_id = ? AND variant = ?",
            (test_id, variant),
        )
        row = row or {"n": 0, "revenue": 0, "cost": 0, "pieces": 0, "breaches": 0}
        revenue, cost, pieces = int(row["revenue"]), int(row["cost"]), int(row["pieces"])
        arms[variant] = {
            "observations": int(row["n"]),
            "revenue_cents": revenue,
            "cost_cents": cost,
            "pieces": pieces,
            "breaches": int(row["breaches"]),
            "margin_bps": margin_bps(revenue, cost) if revenue > 0 else None,
            "revenue_per_piece_cents": round(revenue / pieces, 2) if pieces else None,
        }
    return arms


def price_experiment_results(db: Database, code: str) -> Row:
    """Treatment vs control: money totals, statistics, guardrail verdict."""
    test = get_price_experiment(db, code)
    arms = _arm_totals(db, int(test["id"]))
    enough = all(arms[arm]["observations"] >= int(test["min_observations_per_arm"]) for arm in arms)
    analysis = None
    if all(arms[arm]["observations"] >= 2 for arm in arms):
        analysis = analyse_experiment(db, str(test["experiment_code"]))
    control_rpp = arms["control"]["revenue_per_piece_cents"]
    treatment_rpp = arms["treatment"]["revenue_per_piece_cents"]
    drop_bps = None
    if control_rpp and treatment_rpp is not None:
        drop_bps = round((control_rpp - treatment_rpp) * 10000 / control_rpp)
    breaches = breach_count(db, int(test["id"]))
    if breaches >= int(test["max_guardrail_breaches"]):
        verdict = "guardrail_stop"
    elif not enough:
        verdict = "insufficient_data"
    elif arms["treatment"]["margin_bps"] is not None and arms["treatment"]["margin_bps"] < int(
        test["margin_floor_bps"]
    ):
        verdict = "reject_below_floor"
    elif drop_bps is not None and drop_bps > int(test["max_revenue_drop_bps"]):
        verdict = "reject_revenue_drop"
    elif analysis and analysis["significant"] and float(analysis["difference"]) > 0:
        verdict = "adopt_supported"
    else:
        verdict = "inconclusive"
    return {
        "price_experiment_code": code,
        "status": test["status"],
        "margin_floor_bps": test["margin_floor_bps"],
        "breaches": breaches,
        "min_observations_per_arm": test["min_observations_per_arm"],
        "enough_observations": enough,
        "arms": arms,
        "revenue_drop_bps": drop_bps,
        "analysis": analysis,
        "verdict": verdict,
    }


@mutation
def decide_price_experiment(db: Database, actor: str, code: str, decision: str) -> Row:
    """Decide; adopting needs data, margin above floor, no breach stop."""
    decision = v.require_choice(decision, DECISIONS, "decision")
    test = get_price_experiment(db, code)
    check_transition(str(test["status"]), "decided", _TRANSITIONS, "price experiment", code)
    results = price_experiment_results(db, code)
    if decision == "adopt":
        if results["verdict"] in ("guardrail_stop", "reject_below_floor", "reject_revenue_drop"):
            raise StateError(
                f"price experiment {code} verdict is {results['verdict']}; adoption refused"
            )
        if not results["enough_observations"]:
            raise StateError(
                f"price experiment {code} needs {test['min_observations_per_arm']}"
                " observations per arm before adopting"
            )
    if test["status"] == "running":
        set_experiment_status(db, actor, str(test["experiment_code"]), "stopped")
    db.execute(
        "UPDATE price_experiments SET status = 'decided', decision = ?, ended_at = ? WHERE id = ?",
        (decision, utc_now(), test["id"]),
    )
    db.audit(
        actor,
        "price_experiment.decide",
        "price_experiment",
        int(test["id"]),
        {"code": code, "decision": decision, "verdict": results["verdict"]},
    )
    return {**get_price_experiment(db, code), "results": results}


def list_price_observations(
    db: Database, code: str, variant: str | None = None, limit: int = 500
) -> list[Row]:
    """Money observations for a price test, breaches visible."""
    test = get_price_experiment(db, code)
    v.require_int(limit, "limit", 1, 10000)
    if variant is not None:
        variant = v.require_choice(variant, ("control", "treatment"), "variant")
    return db.query(
        "SELECT c.code AS contract_code, o.variant, o.revenue_cents, o.cost_cents,"
        " o.pieces, o.margin_bps, o.breach, o.observed_on"
        " FROM price_experiment_observations o JOIN contracts c ON c.id = o.contract_id"
        " WHERE o.price_experiment_id = ? AND (? IS NULL OR o.variant = ?)"
        " ORDER BY o.observed_on, c.code LIMIT ?",
        (test["id"], variant, variant, limit),
    )

"""Production command groups: time studies, line balancing, OEE."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import labour_operations, line_balance_studies, time_studies, time_study_analysis
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.production_common import (
    parse_code_list,
    parse_int_list,
    seconds_to_milli_minutes,
)

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT = c.LIMIT_ARG
PERIOD = c.PERIOD_ARGS


# --- timestudy ------------------------------------------------------------


def _operation_add(db: Database, a: Args) -> Result:
    return labour_operations.add_operation(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        plant_code=a.plant,
        unit=a.unit,
        standard_milli_minutes=a.standard_milli_minutes,
    ), 0


def _operation_list(db: Database, a: Args) -> Result:
    return labour_operations.list_operations(db, a.plant, a.status, a.limit), 0


def _study_create(db: Database, a: Args) -> Result:
    return time_studies.create_study(
        db,
        c.actor_from(a),
        a.code,
        a.operation,
        staff_code=a.staff,
        studied_on=a.studied_on,
        rating_bps=a.rating_bps,
        allowance_bps=a.allowance_bps,
        outlier_method=a.outlier_method,
    ), 0


def _study_observe(db: Database, a: Args) -> Result:
    milli = (
        a.milli_minutes
        if a.milli_minutes
        else seconds_to_milli_minutes(a.seconds or "", "observed seconds")
    )
    return time_studies.add_observation(
        db,
        c.actor_from(a),
        a.code,
        milli,
        rating_bps=a.rating_bps or None,
        notes=a.notes or "",
    ), 0


def _study_observe_many(db: Database, a: Args) -> Result:
    values = tuple(
        seconds_to_milli_minutes(part, "observed seconds")
        for part in a.seconds.split(",")
        if part.strip()
    )
    return time_studies.add_observations(db, c.actor_from(a), a.code, values), 0


def _study_exclude(db: Database, a: Args) -> Result:
    return time_studies.set_observation_excluded(
        db, c.actor_from(a), a.code, a.sequence, not a.reinstate, a.reason or ""
    ), 0


def _study_analyse(db: Database, a: Args) -> Result:
    summary = time_study_analysis.analyse_study(db, a.code, a.confidence, a.precision_bps)
    negative = not summary["sample_sufficient"] or int(summary["excluded_count"]) > 0
    return summary, 1 if negative else 0


def _study_finalise(db: Database, a: Args) -> Result:
    return time_study_analysis.finalise_study(
        db, c.actor_from(a), a.code, a.min_observations, force=a.force
    ), 0


def _study_list(db: Database, a: Args) -> Result:
    return time_studies.list_studies(db, a.operation, a.status, a.limit), 0


def _efficiency(db: Database, a: Args) -> Result:
    report = time_study_analysis.efficiency_report(
        db, a.code, a.units, a.actual_minutes, a.hourly_rate_cents
    )
    return report, 1 if int(report["efficiency_bps"]) < 10000 else 0


def _register_timestudy(groups: SubParsers) -> None:
    g = c.add_group(groups, "timestudy", "labour operations and time studies")
    c.register_table(
        g,
        {
            "operation-add": (
                "register a labour operation",
                _operation_add,
                (
                    req("--code"),
                    req("--name"),
                    "--plant",
                    dft("--unit", "piece"),
                    int_arg("--standard-milli-minutes", 0),
                ),
            ),
            "operations": (
                "list labour operations",
                _operation_list,
                ("--plant", "--status", LIMIT),
            ),
            "operation-show": (
                "show one labour operation",
                lambda db, a: (labour_operations.get_operation(db, a.code), 0),
                ("code",),
            ),
            "operation-retire": (
                "retire a labour operation",
                lambda db, a: (
                    labour_operations.retire_operation(db, c.actor_from(a), a.code),
                    0,
                ),
                ("code",),
            ),
            "study-create": (
                "open a time study on an operation",
                _study_create,
                (
                    req("--code"),
                    req("--operation"),
                    "--staff",
                    "--studied-on",
                    int_arg("--rating-bps", 10000),
                    int_arg("--allowance-bps", 1200),
                    dft("--outlier-method", "iqr"),
                ),
            ),
            "observe": (
                "add one reading (--seconds 12.5 or --milli-minutes)",
                _study_observe,
                (
                    "code",
                    "--seconds",
                    int_arg("--milli-minutes", 0),
                    int_arg("--rating-bps", 0),
                    "--notes",
                ),
            ),
            "observe-many": (
                "add readings as comma-separated seconds",
                _study_observe_many,
                ("code", req("--seconds")),
            ),
            "exclude": (
                "exclude one reading with a reason (--reinstate undoes)",
                _study_exclude,
                ("code", int_arg("--sequence"), "--reason", flag("--reinstate")),
            ),
            "analyse": (
                "standard and sample verdict (exit 1 on exclusions/thin sample)",
                _study_analyse,
                ("code", int_arg("--confidence", 95), int_arg("--precision-bps", 500)),
            ),
            "finalise": (
                "publish the study standard onto its operation",
                _study_finalise,
                ("code", int_arg("--min-observations", 5), flag("--force")),
            ),
            "history": (
                "standard history of one operation",
                lambda db, a: (time_study_analysis.standard_history(db, a.code, a.limit), 0),
                ("code", LIMIT),
            ),
            "efficiency": (
                "earned minutes and efficiency for a shift's output (exit 1 below 100%)",
                _efficiency,
                (
                    "code",
                    int_arg("--units"),
                    int_arg("--actual-minutes"),
                    int_arg("--hourly-rate-cents", 0),
                ),
            ),
        },
    )
    c.show_leaf(g, "time study", time_studies.get_study)
    c.list_leaf(g, "list time studies", _study_list, "--operation", "--status")
    c.code_leaf(g, "cancel", "cancel a draft time study", time_study_analysis.cancel_study)


# --- linebalance ----------------------------------------------------------


def _line_create(db: Database, a: Args) -> Result:
    return line_balance_studies.create_study(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.available_minutes,
        a.demand_units,
        plant_code=a.plant,
    ), 0


def _line_task_add(db: Database, a: Args) -> Result:
    predecessors = parse_code_list(a.predecessors, "predecessors") if a.predecessors else ()
    return line_balance_studies.add_task(
        db,
        c.actor_from(a),
        a.code,
        a.task,
        a.name,
        standard_milli_minutes=a.milli_minutes,
        predecessors=predecessors,
        operation_code=a.operation,
    ), 0


def _line_balance(db: Database, a: Args) -> Result:
    result = line_balance_studies.balance_study(db, c.actor_from(a), a.code, a.method)
    negative = (
        not result["feasible"] or int(result["balance_efficiency_bps"]) < a.min_efficiency_bps
    )
    return result, 1 if negative else 0


def _line_what_if(db: Database, a: Args) -> Result:
    rows = line_balance_studies.what_if(db, a.code, parse_int_list(a.demands, "demands"))
    return rows, 1 if any(not row["feasible"] for row in rows) else 0


def _line_list(db: Database, a: Args) -> Result:
    return line_balance_studies.list_studies(db, a.plant, a.status, a.limit), 0


def _register_linebalance(groups: SubParsers) -> None:
    g = c.add_group(groups, "linebalance", "finishing-line balancing against takt")
    c.register_table(
        g,
        {
            "study-create": (
                "open a line-balance study",
                _line_create,
                (
                    req("--code"),
                    req("--name"),
                    int_arg("--available-minutes"),
                    int_arg("--demand-units"),
                    "--plant",
                ),
            ),
            "task-add": (
                "add a task (time direct or from a labour operation)",
                _line_task_add,
                (
                    "code",
                    req("--task"),
                    req("--name"),
                    int_arg("--milli-minutes", 0),
                    "--predecessors",
                    "--operation",
                ),
            ),
            "tasks": (
                "list a study's tasks",
                lambda db, a: (line_balance_studies.list_tasks(db, a.code), 0),
                ("code",),
            ),
            "balance": (
                "assign tasks to stations (exit 1 on overload or low efficiency)",
                _line_balance,
                ("code", dft("--method", "best"), int_arg("--min-efficiency-bps", 0)),
            ),
            "assignments": (
                "persisted station assignment",
                lambda db, a: (line_balance_studies.list_assignments(db, a.code), 0),
                ("code",),
            ),
            "what-if": (
                "balance quality across demand levels (exit 1 when infeasible)",
                _line_what_if,
                ("code", req("--demands")),
            ),
        },
    )
    c.show_leaf(g, "line balance study", line_balance_studies.get_study)
    c.list_leaf(g, "list line balance studies", _line_list, "--plant", "--status")
    c.register_status_verbs(
        g,
        "line balance study",
        (("finalise", "finalised"), ("cancel", "cancelled")),
        line_balance_studies.set_study_status,
    )


# --- oee ------------------------------------------------------------------


def register(groups: SubParsers) -> None:
    _register_timestudy(groups)
    _register_linebalance(groups)

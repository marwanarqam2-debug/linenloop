"""Production command group: OEE tracking with loss trees."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import oee_events, oee_loss_reports, oee_losses, oee_reports
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT = c.LIMIT_ARG
PERIOD = c.PERIOD_ARGS


def _oee_category_add(db: Database, a: Args) -> Result:
    return oee_losses.add_loss_category(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.kind,
        parent_code=a.parent,
        is_planned=a.planned,
    ), 0


def _oee_categories(db: Database, a: Args) -> Result:
    return oee_losses.list_loss_categories(db, a.kind, a.status, a.limit), 0


def _oee_event_record(db: Database, a: Args) -> Result:
    return oee_events.record_event(
        db,
        c.actor_from(a),
        a.code,
        a.machine,
        a.category,
        a.started_at,
        ended_at=a.ended_at,
        notes=a.notes or "",
    ), 0


def _oee_events(db: Database, a: Args) -> Result:
    rows = oee_events.list_events(db, a.machine, a.category, a.open, a.limit)
    return rows, 1 if a.open and rows else 0


def _oee_run_create(db: Database, a: Args) -> Result:
    return oee_reports.create_run(
        db,
        c.actor_from(a),
        a.code,
        a.machine,
        a.period_start,
        a.period_end,
        a.ideal_cycle_milli_minutes,
        total_pieces=a.total_pieces,
        good_pieces=a.good_pieces,
        rewash_pieces=a.rewash_pieces,
        reject_pieces=a.reject_pieces,
        planned_minutes=a.planned_minutes or None,
    ), 0


def _oee_compute(db: Database, a: Args) -> Result:
    result = oee_reports.compute_run(db, a.code, a.include_maintenance)
    return result, 1 if int(result["oee_bps"]) < a.target_bps else 0


def _oee_finalise(db: Database, a: Args) -> Result:
    result = oee_reports.finalise_run(db, c.actor_from(a), a.code, a.include_maintenance)
    return result, 1 if int(result["oee_bps"]) < a.target_bps else 0


def _oee_report(db: Database, a: Args) -> Result:
    report = oee_reports.period_report(
        db, a.period_start, a.period_end, a.plant, a.include_maintenance
    )
    below = any(int(m["oee_bps"]) < a.target_bps for m in report["machines"])
    return report, 1 if below else 0


def _oee_pareto(db: Database, a: Args) -> Result:
    rows = oee_reports.period_pareto(
        db,
        a.period_start,
        a.period_end,
        plant_code=a.plant,
        machine_code=a.machine,
        include_maintenance=a.include_maintenance,
    )
    top_share = int(rows[0]["share_bps"]) if rows else 0
    return rows, 1 if a.max_top_share_bps and top_share > a.max_top_share_bps else 0


def _oee_loss_tree(db: Database, a: Args) -> Result:
    return oee_loss_reports.loss_tree_report(
        db,
        a.period_start,
        a.period_end,
        machine_code=a.machine,
        plant_code=a.plant,
        include_maintenance=a.include_maintenance,
    ), 0


def _oee_runs(db: Database, a: Args) -> Result:
    return oee_reports.list_runs(db, a.machine, a.status, a.limit), 0


def _register_oee(groups: SubParsers) -> None:
    g = c.add_group(groups, "oee", "OEE tracking with loss trees")
    c.register_table(
        g,
        {
            "category-add": (
                "add a loss-tree category",
                _oee_category_add,
                (
                    req("--code"),
                    req("--name"),
                    req("--kind"),
                    "--parent",
                    flag("--planned"),
                ),
            ),
            "seed-categories": (
                "install the default loss tree",
                lambda db, a: (oee_losses.seed_loss_categories(db, c.actor_from(a)), 0),
                (),
            ),
            "categories": (
                "list loss categories",
                _oee_categories,
                ("--kind", "--status", LIMIT),
            ),
            "tree": (
                "loss tree structure with paths",
                lambda db, a: (oee_losses.category_tree(db), 0),
                (),
            ),
            "event-record": (
                "record a timed stop against a category",
                _oee_event_record,
                (
                    req("--code"),
                    req("--machine"),
                    req("--category"),
                    req("--started-at"),
                    "--ended-at",
                    "--notes",
                ),
            ),
            "event-close": (
                "close an open stop event",
                lambda db, a: (
                    oee_events.close_event(db, c.actor_from(a), a.code, a.ended_at),
                    0,
                ),
                ("code", req("--ended-at")),
            ),
            "events": (
                "list stop events (exit 1 when --open finds any)",
                _oee_events,
                ("--machine", "--category", flag("--open"), LIMIT),
            ),
            "run-create": (
                "record one machine-period's piece counts",
                _oee_run_create,
                (
                    req("--code"),
                    req("--machine"),
                    req("--period-start"),
                    req("--period-end"),
                    int_arg("--ideal-cycle-milli-minutes"),
                    int_arg("--total-pieces", 0),
                    int_arg("--good-pieces", 0),
                    int_arg("--rewash-pieces", 0),
                    int_arg("--reject-pieces", 0),
                    int_arg("--planned-minutes", 0),
                ),
            ),
            "compute": (
                "availability x performance x quality for one run (exit 1 below --target-bps)",
                _oee_compute,
                (
                    "code",
                    flag("--include-maintenance"),
                    int_arg("--target-bps", oee_reports.WORLD_CLASS_OEE_BPS),
                ),
            ),
            "finalise": (
                "freeze a run's computed OEE (exit 1 below --target-bps)",
                _oee_finalise,
                (
                    "code",
                    flag("--include-maintenance"),
                    int_arg("--target-bps", oee_reports.WORLD_CLASS_OEE_BPS),
                ),
            ),
            "report": (
                "per-machine OEE over a period (exit 1 when any is below target)",
                _oee_report,
                (
                    *PERIOD,
                    "--plant",
                    flag("--include-maintenance"),
                    int_arg("--target-bps", oee_reports.WORLD_CLASS_OEE_BPS),
                ),
            ),
            "pareto": (
                "Pareto of losses incl. speed/quality (exit 1 above --max-top-share-bps)",
                _oee_pareto,
                (
                    *PERIOD,
                    "--plant",
                    "--machine",
                    flag("--include-maintenance"),
                    int_arg("--max-top-share-bps", 0),
                ),
            ),
            "loss-tree": (
                "loss minutes rolled up the category tree",
                _oee_loss_tree,
                (*PERIOD, "--plant", "--machine", flag("--include-maintenance")),
            ),
        },
    )
    c.show_leaf(g, "OEE run", oee_reports.get_run)
    c.list_leaf(g, "list OEE runs", _oee_runs, "--machine", "--status")
    c.code_leaf(g, "cancel", "cancel a draft OEE run", oee_reports.cancel_run)


def register(groups: SubParsers) -> None:
    _register_oee(groups)

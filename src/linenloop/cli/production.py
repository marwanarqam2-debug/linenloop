"""Production command groups: tunnel washers and batch sequencing."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import changeover_rules, sequence_plans, tunnel_runs, tunnel_washers
from linenloop.batch_sequencing import SeqJob
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.production_common import parse_code_list, parse_int_list

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT = c.LIMIT_ARG


# --- tunnel ---------------------------------------------------------------


def _tunnel_add(db: Database, a: Args) -> Result:
    return tunnel_washers.add_tunnel(
        db,
        c.actor_from(a),
        a.code,
        a.machine,
        a.name,
        a.transfer_seconds,
        a.batch_capacity_grams,
    ), 0


def _tunnel_list(db: Database, a: Args) -> Result:
    return tunnel_washers.list_tunnels(db, a.plant, a.status, a.limit), 0


def _tunnel_capacity(db: Database, a: Args) -> Result:
    report = tunnel_washers.capacity(db, a.code, a.batch_grams or None, a.shift_minutes)
    return report, 0 if report["feasible"] else 1


def _tunnel_progression(db: Database, a: Args) -> Result:
    return tunnel_washers.progression_report(db, a.code, a.batches, a.batch_grams or None), 0


def _tunnel_occupancy(db: Database, a: Args) -> Result:
    return tunnel_washers.occupancy_report(db, a.code, a.ticks), 0


def _tunnel_what_if(db: Database, a: Args) -> Result:
    rows = tunnel_washers.what_if_report(
        db,
        a.code,
        parse_int_list(a.transfers, "transfers"),
        parse_int_list(a.loads, "loads"),
        a.shift_minutes,
    )
    return rows, 0 if any(row["feasible"] for row in rows) else 1


def _tunnel_required(db: Database, a: Args) -> Result:
    report = tunnel_washers.required_transfer_report(
        db, a.code, a.target_grams_per_hour, a.batch_grams or None
    )
    return report, 0 if report["feasible"] else 1


def _tunnel_compartment_add(db: Database, a: Args) -> Result:
    return tunnel_washers.add_compartment(
        db,
        c.actor_from(a),
        a.code,
        a.position,
        a.name,
        a.kind,
        a.min_dwell_seconds,
        a.capacity_grams,
    ), 0


def _tunnel_compartments(db: Database, a: Args) -> Result:
    rows = tunnel_washers.list_compartments(db, a.code)
    return rows, 1 if any(row["status"] == "blocked" for row in rows) else 0


def _tunnel_compartment_status(db: Database, a: Args) -> Result:
    return tunnel_washers.set_compartment_status(
        db, c.actor_from(a), a.code, a.position, a.status
    ), 0


def _tunnel_run_create(db: Database, a: Args) -> Result:
    batch_codes = parse_code_list(a.batch_codes, "batch codes") if a.batch_codes else ()
    return tunnel_runs.create_run(
        db,
        c.actor_from(a),
        a.code,
        a.tunnel,
        a.program,
        a.batch_grams,
        batch_codes=batch_codes,
        batch_count=a.batches,
    ), 0


def _tunnel_run_advance(db: Database, a: Args) -> Result:
    return tunnel_runs.advance_run(db, c.actor_from(a), a.code, a.steps, a.at), 0


def _tunnel_runs(db: Database, a: Args) -> Result:
    return tunnel_runs.list_runs(db, a.tunnel, a.status, a.limit), 0


def _register_tunnel(groups: SubParsers) -> None:
    g = c.add_group(groups, "tunnel", "tunnel washer model, capacity and runs")
    c.register_table(
        g,
        {
            "add": (
                "register a tunnel model on a tunnel machine",
                _tunnel_add,
                (
                    req("--code"),
                    req("--machine"),
                    req("--name"),
                    int_arg("--transfer-seconds"),
                    int_arg("--batch-capacity-grams", 0),
                ),
            ),
            "compartment-add": (
                "add a compartment at a position",
                _tunnel_compartment_add,
                (
                    "code",
                    int_arg("--position"),
                    req("--name"),
                    dft("--kind", "mainwash"),
                    int_arg("--min-dwell-seconds", 0),
                    int_arg("--capacity-grams", 0),
                ),
            ),
            "compartments": (
                "list compartments (exit 1 when one is blocked)",
                _tunnel_compartments,
                ("code",),
            ),
            "compartment-status": (
                "set a compartment active/bypassed/blocked",
                _tunnel_compartment_status,
                ("code", int_arg("--position"), req("--status")),
            ),
            "capacity": (
                "throughput and bottleneck (exit 1 when infeasible)",
                _tunnel_capacity,
                ("code", int_arg("--batch-grams", 0), int_arg("--shift-minutes", 480)),
            ),
            "progression": (
                "per-batch entry/exit offsets through the compartments",
                _tunnel_progression,
                ("code", int_arg("--batches", 10), int_arg("--batch-grams", 0)),
            ),
            "occupancy": (
                "which batch sits where at each transfer tick",
                _tunnel_occupancy,
                ("code", int_arg("--ticks", 10)),
            ),
            "what-if": (
                "throughput grid over transfer times and loads (exit 1 when no cell is feasible)",
                _tunnel_what_if,
                (
                    "code",
                    req("--transfers"),
                    req("--loads"),
                    int_arg("--shift-minutes", 480),
                ),
            ),
            "required-transfer": (
                "slowest interval hitting a throughput target (exit 1 when the dwell forbids it)",
                _tunnel_required,
                (
                    "code",
                    int_arg("--target-grams-per-hour"),
                    int_arg("--batch-grams", 0),
                ),
            ),
            "run-create": (
                "plan a run of batches through the tunnel",
                _tunnel_run_create,
                (
                    req("--code"),
                    req("--tunnel"),
                    dft("--program", "standard"),
                    int_arg("--batch-grams"),
                    "--batch-codes",
                    int_arg("--batches", 0),
                ),
            ),
            "run-advance": (
                "record transfers, advancing every batch one compartment",
                _tunnel_run_advance,
                ("code", int_arg("--steps", 1), "--at"),
            ),
            "runs": ("list tunnel runs", _tunnel_runs, ("--tunnel", "--status", LIMIT)),
        },
    )
    c.show_leaf(g, "tunnel washer", tunnel_washers.get_tunnel)
    c.list_leaf(g, "list tunnel washers", _tunnel_list, "--plant", "--status")
    c.register_status_verbs(
        g,
        "tunnel washer",
        (("activate", "active"), ("pause", "paused"), ("retire", "retired")),
        tunnel_washers.set_tunnel_status,
    )
    c.leaf(
        g,
        "run-show",
        "show one tunnel run with its batches",
        lambda db, a: (tunnel_runs.get_run(db, a.code), 0),
        "code",
    )
    c.code_leaf(g, "run-cancel", "cancel a tunnel run", tunnel_runs.cancel_run)


# --- sequence -------------------------------------------------------------


def _parse_jobs(text: str) -> tuple[SeqJob, ...]:
    """Parse ``CODE:program:soil:minutes[:due],...`` in FIFO order."""
    jobs: list[SeqJob] = []
    for part in text.split(","):
        fields = [field.strip() for field in part.split(":")]
        if len(fields) not in (4, 5) or not fields[0]:
            raise ValidationError(
                f"jobs entries look like CODE:program:soil:minutes[:due]: {part!r}"
            )
        try:
            minutes = int(fields[3])
            due = int(fields[4]) if len(fields) == 5 and fields[4] else None
        except ValueError:
            raise ValidationError(f"job minutes/due must be integers: {part!r}") from None
        jobs.append(SeqJob(fields[0], fields[1], fields[2], minutes, due))
    if not jobs:
        raise ValidationError("jobs must name at least one job")
    return tuple(jobs)


def _sequence_rule_set(db: Database, a: Args) -> Result:
    return changeover_rules.set_changeover_rule(
        db,
        c.actor_from(a),
        a.from_program,
        a.to_program,
        a.from_soil,
        a.to_soil,
        a.setup_minutes,
        plant_code=a.plant,
        rinse_required=a.rinse_required,
    ), 0


def _sequence_rules(db: Database, a: Args) -> Result:
    return changeover_rules.list_changeover_rules(db, a.plant, a.limit), 0


def _sequence_matrix(db: Database, a: Args) -> Result:
    return changeover_rules.matrix_report(db, a.plant, a.from_program), 0


def _sequence_plan(db: Database, a: Args) -> Result:
    start = (a.start_program, a.start_soil) if a.start_program else None
    plan = sequence_plans.create_plan(
        db,
        c.actor_from(a),
        a.code,
        _parse_jobs(a.jobs),
        plant_code=a.plant,
        machine_code=a.machine,
        start_state=start,
        tardiness_weight=a.tardiness_weight,
    )
    return plan, 1 if int(plan["late_jobs"]) > 0 else 0


def _sequence_plan_queue(db: Database, a: Args) -> Result:
    plan = sequence_plans.plan_from_queue(
        db,
        c.actor_from(a),
        a.code,
        plant_code=a.plant,
        machine_code=a.machine,
        soil_class=a.soil,
        tardiness_weight=a.tardiness_weight,
    )
    return plan, 1 if int(plan["late_jobs"]) > 0 else 0


def _sequence_compare(db: Database, a: Args) -> Result:
    report = sequence_plans.compare_plan(db, a.code)
    return report, 1 if int(report["late_jobs"]) > 0 else 0


def _sequence_list(db: Database, a: Args) -> Result:
    return sequence_plans.list_plans(db, a.plant, a.status, a.limit), 0


def _register_sequence(groups: SubParsers) -> None:
    g = c.add_group(groups, "sequence", "batch sequencing with changeover matrix")
    c.register_table(
        g,
        {
            "rule-set": (
                "store one changeover matrix cell",
                _sequence_rule_set,
                (
                    req("--from-program"),
                    req("--to-program"),
                    dft("--from-soil", "medium"),
                    dft("--to-soil", "medium"),
                    int_arg("--setup-minutes"),
                    "--plant",
                    flag("--rinse-required"),
                ),
            ),
            "rules": (
                "list stored changeover rules",
                _sequence_rules,
                ("--plant", LIMIT),
            ),
            "matrix": (
                "effective changeover matrix (rules over defaults)",
                _sequence_matrix,
                ("--plant", "--from-program"),
            ),
            "plan": (
                "optimise jobs CODE:program:soil:minutes[:due] (exit 1 if late)",
                _sequence_plan,
                (
                    req("--code"),
                    req("--jobs"),
                    "--plant",
                    "--machine",
                    "--start-program",
                    dft("--start-soil", "medium"),
                    int_arg("--tardiness-weight", 1),
                ),
            ),
            "plan-queue": (
                "optimise the queued wash batches (exit 1 when jobs run late)",
                _sequence_plan_queue,
                (
                    req("--code"),
                    "--plant",
                    "--machine",
                    dft("--soil", "medium"),
                    int_arg("--tardiness-weight", 1),
                ),
            ),
            "compare": (
                "optimised totals against the FIFO baseline (exit 1 when jobs run late)",
                _sequence_compare,
                ("code",),
            ),
            "lines": (
                "ordered lines of one plan",
                lambda db, a: (sequence_plans.plan_lines(db, a.code), 0),
                ("code",),
            ),
        },
    )
    c.show_leaf(g, "sequence plan", sequence_plans.get_plan)
    c.list_leaf(g, "list sequence plans", _sequence_list, "--plant", "--status")
    c.register_status_verbs(
        g,
        "sequence plan",
        (("apply", "applied"), ("cancel", "cancelled")),
        sequence_plans.set_plan_status,
    )


def register(groups: SubParsers) -> None:
    _register_tunnel(groups)
    _register_sequence(groups)

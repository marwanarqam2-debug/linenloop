"""Season, staffing and digest leaves for the hospitality group.

Exit-1 negatives: staffing gaps or over-capacity days, and a
digest with alerts. Plan moves take ``--to`` so one leaf carries
the approval state machine.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    hospitality_reports,
    season_profiles,
    staffing_derive,
    staffing_plans,
    staffing_reports,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
PERIOD = c.PERIOD_ARGS


def _plan_advance(db: Database, a: Args) -> Result:
    actor = c.actor_from(a)
    if a.to == "approved":
        return staffing_plans.approve_plan(db, actor, a.code), 0
    if a.to == "published":
        return staffing_plans.publish_plan(db, actor, a.code), 0
    if a.to == "cancelled":
        return staffing_plans.cancel_plan(db, actor, a.code), 0
    raise ValidationError(f"plan advance target must be approved/published/cancelled: {a.to!r}")


def _gaps(db: Database, a: Args) -> Result:
    result = staffing_reports.staffing_gaps(db, a.code)
    return result, 1 if result["has_gaps"] else 0


def _digest(db: Database, a: Args) -> Result:
    result = hospitality_reports.hospitality_digest(db, a.as_of, a.horizon_days, a.plant)
    return result, 1 if result["alerts"] else 0


def register_into(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "season-create": (
                "create a seasonal staffing profile",
                lambda db, a: (
                    season_profiles.create_profile(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.plant,
                        a.name,
                        a.kind,
                        a.starts_on,
                        a.ends_on,
                        a.demand_multiplier_bps,
                    ),
                    0,
                ),
                (
                    "code",
                    req("--plant"),
                    req("--name"),
                    req("--kind"),
                    req("--starts-on"),
                    req("--ends-on"),
                    int_arg("--demand-multiplier-bps"),
                ),
            ),
            "season-role": (
                "set a role labour standard on a draft profile",
                lambda db, a: (
                    season_profiles.set_role_standard(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.role,
                        a.pieces_per_hour,
                        a.share_bps,
                        a.min_staff,
                        a.max_staff,
                        a.shift_minutes,
                        parse_cents(a.hourly_cost, "hourly cost"),
                    ),
                    0,
                ),
                (
                    "code",
                    req("--role"),
                    int_arg("--pieces-per-hour"),
                    int_arg("--share-bps"),
                    int_arg("--min-staff"),
                    int_arg("--max-staff"),
                    int_arg("--shift-minutes"),
                    req("--hourly-cost"),
                ),
            ),
            "season-status": (
                "move a season profile draft/active/retired",
                lambda db, a: (
                    season_profiles.set_profile_status(db, c.actor_from(a), a.code, a.to),
                    0,
                ),
                ("code", req("--to")),
            ),
            "staffing-plan-create": (
                "create a staffing plan on an active profile",
                lambda db, a: (
                    staffing_plans.create_plan(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.profile,
                        a.period_start,
                        a.period_end,
                        a.base_pieces_per_day,
                        a.base_grams_per_day,
                    ),
                    0,
                ),
                (
                    "code",
                    req("--profile"),
                    *PERIOD,
                    int_arg("--base-pieces-per-day"),
                    int_arg("--base-grams-per-day"),
                ),
            ),
            "staffing-plan-derive": (
                "derive crew numbers from hospitality demand",
                c.code_handler(staffing_derive.derive_plan),
                ("code",),
            ),
            "staffing-plan-advance": (
                "approve, publish or cancel a staffing plan",
                _plan_advance,
                ("code", req("--to")),
            ),
            "staffing-gaps": ("crew gaps, unmet demand and capacity breaches", _gaps, ("code",)),
            "digest": (
                "hospitality operational digest",
                _digest,
                (req("--as-of"), int_arg("--horizon-days", 7), "--plant"),
            ),
        },
    )

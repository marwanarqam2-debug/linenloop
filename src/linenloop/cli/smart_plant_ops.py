"""Smart-plant operations leaves: alerts, maintenance, twin, overview.

Exit 1 is the negative answer throughout: new alerts raised, a
model needing attention, a twin shortfall at the stated demand, an
overview with issues. Money (work-order costs) enters as decimal
strings parsed to exact cents by the shared ``call_handler``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    smartplant_alerts,
    smartplant_maintenance,
    smartplant_overview,
    smartplant_predict,
    smartplant_twin,
    smartplant_twin_flow,
    smartplant_workorders,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result, call_handler
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

al, mn, pr, ov = (
    smartplant_alerts,
    smartplant_maintenance,
    smartplant_predict,
    smartplant_overview,
)
tw, tf, wo = smartplant_twin, smartplant_twin_flow, smartplant_workorders


def _snapshot(db: Database, args: Args) -> Result:
    result = tf.take_snapshot(
        db,
        c.actor_from(args),
        args.code,
        args.plant,
        args.taken_at,
        args.demand_pieces_per_hour,
        queues=c.parse_quantities(args.queues, "queues"),
    )
    return result, 1 if result["has_shortfall"] else 0


def _what_if(db: Database, args: Args) -> Result:
    result = tf.what_if(
        db,
        args.plant,
        args.demand_pieces_per_hour,
        add_machines=c.parse_quantities(args.add_machines, "add machines"),
        rate_bps=c.parse_quantities(args.rate_bps, "rate bps"),
    )
    return result, 1 if result["still_short"] else 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "rule-add": (
                "define a sustained-threshold alert rule on a sensor",
                call_handler(
                    al.add_rule,
                    "code",
                    "sensor",
                    "name",
                    "comparator",
                    "threshold_milli",
                    "sustain_samples",
                    "severity",
                    actor=True,
                ),
                c.spec(
                    "code! sensor! name! comparator! threshold-milli:int!",
                    "sustain-samples:int=1 severity:default=warning",
                ),
            ),
            "rule-list": (
                "alert rules",
                call_handler(al.list_rules, "sensor", "status", "limit"),
                c.spec("sensor status @limit"),
            ),
            "rule-status": (
                "enable or disable an alert rule",
                call_handler(al.set_rule_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "alert-evaluate": (
                "evaluate active rules (exit 1 if new alerts)",
                call_handler(
                    al.evaluate_alerts,
                    "sensor",
                    "up_to",
                    actor=True,
                    negative_key="has_new_alerts",
                ),
                c.spec("sensor:default= up-to:default="),
            ),
            "alert-list": (
                "raised alerts",
                call_handler(al.list_alerts, "status", "severity", "limit"),
                c.spec("status severity @limit"),
            ),
            "alert-status": (
                "acknowledge or resolve an alert",
                call_handler(al.set_alert_status, "code", "status", "at", "note", actor=True),
                c.spec("=code status! at:default= note:default="),
            ),
            "model-add": (
                "define a predictive-maintenance model for a machine",
                call_handler(
                    mn.add_model,
                    "code",
                    "machine",
                    "name",
                    "kind",
                    "sensor",
                    "direction",
                    "threshold_milli",
                    "window_samples",
                    "rated_life_hours",
                    "service_interval_hours",
                    "warn_remaining_hours",
                    "last_service_value_milli",
                    "estimated_cost",
                    actor=True,
                    money=(("estimated_cost", "estimated cost"),),
                ),
                c.spec(
                    "code! machine! name! kind! sensor:default=",
                    "direction:default=above threshold-milli:int=0 window-samples:int=0",
                    "rated-life-hours:int=0 service-interval-hours:int=0",
                    "warn-remaining-hours:int=0 last-service-value-milli:int=0",
                    "estimated-cost:default=0",
                ),
            ),
            "model-list": (
                "maintenance models",
                call_handler(mn.list_models, "machine", "status", "limit"),
                c.spec("machine status @limit"),
            ),
            "model-show": (
                "one maintenance model",
                call_handler(mn.get_model, "code"),
                c.spec("=code"),
            ),
            "assess": (
                "freeze a model evaluation (exit 1 if due/overdue)",
                call_handler(
                    pr.assess_model,
                    "code",
                    "model",
                    "assessed_at",
                    actor=True,
                    negative_key="needs_attention",
                ),
                c.spec("code! model! assessed-at!"),
            ),
            "remaining-life": (
                "live remaining-life estimate (exit 1 if due/overdue)",
                call_handler(pr.remaining_life, "code", negative_key="needs_attention"),
                c.spec("=code"),
            ),
            "work-order-generate": (
                "generate a work order from a model's live evaluation",
                call_handler(
                    wo.generate_work_order,
                    "code",
                    "model",
                    "due_on",
                    "title",
                    actor=True,
                ),
                c.spec("code! model! due-on! title:default="),
            ),
            "work-order-list": (
                "maintenance work orders",
                call_handler(wo.list_work_orders, "machine", "status", "limit"),
                c.spec("machine status @limit"),
            ),
            "work-order-status": (
                "start, complete or cancel a work order",
                call_handler(
                    wo.set_work_order_status,
                    "code",
                    "status",
                    "on",
                    "actual_cost",
                    "note",
                    actor=True,
                    money=(("actual_cost", "actual cost"),),
                ),
                c.spec("=code status! on:default= actual-cost:default=0 note:default="),
            ),
            "twin-node-add": (
                "add a flow stage to a plant's digital twin",
                call_handler(
                    tw.add_node,
                    "code",
                    "plant",
                    "name",
                    "stage",
                    "sequence",
                    "rate_pieces_per_hour",
                    "machines_count",
                    "buffer_pieces",
                    actor=True,
                ),
                c.spec(
                    "code! plant! name! stage! sequence:int!",
                    "rate-pieces-per-hour:int! machines-count:int=1 buffer-pieces:int=0",
                ),
            ),
            "twin-node-list": (
                "twin stages of a plant in flow order",
                call_handler(tw.list_nodes, "plant", "status", "limit"),
                c.spec("plant! status @limit"),
            ),
            "twin-node-status": (
                "take a twin stage offline, restore or retire it",
                call_handler(tw.set_node_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "twin-link-add": (
                "link two twin stages forward in sequence",
                call_handler(
                    tw.add_link,
                    "from_node",
                    "to_node",
                    "transfer_minutes",
                    "share_bps",
                    actor=True,
                ),
                c.spec("from-node! to-node! transfer-minutes:int=0 share-bps:int=10000"),
            ),
            "twin-snapshot": (
                "freeze twin state with observed queues (exit 1 on shortfall)",
                _snapshot,
                c.spec(
                    "code! plant! taken-at! demand-pieces-per-hour:int!",
                    "queues:default=",
                ),
            ),
            "twin-snapshot-show": (
                "one twin snapshot with its stage lines",
                call_handler(tf.get_snapshot, "code", negative_key="has_shortfall"),
                c.spec("=code"),
            ),
            "twin-bottleneck": (
                "rank stages by utilisation at a demand (exit 1 on shortfall)",
                call_handler(
                    tf.bottleneck_analysis,
                    "plant",
                    "demand_pieces_per_hour",
                    negative_key="has_shortfall",
                ),
                c.spec("plant! demand-pieces-per-hour:int!"),
            ),
            "twin-what-if": (
                "throughput after machine/rate changes (exit 1 if still short)",
                _what_if,
                c.spec(
                    "plant! demand-pieces-per-hour:int!",
                    "add-machines:default= rate-bps:default=",
                ),
            ),
            "overview": (
                "smart-plant digest (exit 1 if issues)",
                call_handler(ov.overview, "as_of", negative_key="has_issues"),
                c.spec("as-of!"),
            ),
        },
    )

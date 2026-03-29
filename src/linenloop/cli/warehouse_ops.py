"""Warehouse operations leaves: semantic layer, contracts, overview.

Shares the ``warehouse`` group registered in
:mod:`linenloop.cli.warehouse`. Exit 1 is the negative answer: a
compatibility check that finds breaking changes, an SLA
evaluation that breaches, an overview that is not ready.
Certification, schema publication and breach resolution are
second-person acts, so the actor flag matters on those leaves.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    warehouse_compatibility,
    warehouse_contracts,
    warehouse_dimensions,
    warehouse_metrics,
    warehouse_overview,
    warehouse_sla,
    warehouse_usage,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
dm = warehouse_dimensions
mt = warehouse_metrics
us = warehouse_usage
ct = warehouse_contracts
cp = warehouse_compatibility
sl = warehouse_sla
ov = warehouse_overview


def _contract_column_add(db: Database, a: Args) -> Result:
    result = ct.add_contract_column(
        db,
        c.actor_from(a),
        a.version,
        a.column,
        a.column_type,
        nullable=not a.not_null,
        is_key=a.key,
    )
    return result, 0


def _compatibility(db: Database, a: Args) -> Result:
    result = cp.check_compatibility(db, a.code)
    return result, 1 if result["compatibility"] == "breaking" else 0


def _evaluate_contract(db: Database, a: Args) -> Result:
    result = sl.evaluate_contract(
        db,
        c.actor_from(a),
        a.code,
        a.checked_at,
        a.last_delivery_at,
        a.rows_expected,
        a.rows_received,
    )
    return result, 0 if result["verdict"] == "pass" else 1


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "dimension-add": (
                "govern one dataset dimension column for slicing",
                call(
                    dm.add_dimension,
                    "code",
                    "name",
                    "dataset",
                    "column",
                    "owner",
                    actor=True,
                    kw={"hierarchy_level": "hierarchy_level"},
                ),
                c.spec(
                    "code! name! dataset! column! owner!",
                    "hierarchy-level:int=1",
                ),
            ),
            "dimension-list": (
                "semantic dimensions by dataset and status",
                call(dm.list_dimensions, "dataset", "status", "limit"),
                c.spec("dataset status @limit"),
            ),
            "dimension-status": (
                "retire or reinstate a dimension",
                call(dm.set_dimension_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "metric-add": (
                "define a metric formula over allowlisted measures",
                call(
                    mt.add_metric,
                    "code",
                    "name",
                    "dataset",
                    "formula",
                    "owner",
                    "description",
                    actor=True,
                    kw={
                        "measure": "measure",
                        "denominator_measure": "denominator",
                        "unit": "unit",
                    },
                ),
                c.spec(
                    "code! name! dataset! formula! owner! description!",
                    "measure:default= denominator:default= unit:default=count",
                ),
            ),
            "metric-list": (
                "metrics by dataset and status",
                call(mt.list_metrics, "dataset", "status", "limit"),
                c.spec("dataset status @limit"),
            ),
            "metric-show": (
                "one metric with linked dimensions and lifetime usage",
                call(mt.metric_detail, "code"),
                c.spec("=code"),
            ),
            "metric-status": (
                "certify (second person, dated) or deprecate a metric",
                call(
                    mt.set_metric_status,
                    "code",
                    "status",
                    actor=True,
                    kw={"on": "on"},
                ),
                c.spec("=code status! on:default="),
            ),
            "metric-evaluate": (
                "evaluate a metric, optionally sliced by a linked dimension",
                call(mt.evaluate_metric, "code", kw={"dimension_code": "dimension"}),
                c.spec("=code dimension:default="),
            ),
            "metric-link-dimension": (
                "allow a metric to be sliced by a dimension",
                call(dm.link_metric_dimension, "metric", "dimension", actor=True),
                c.spec("metric! dimension!"),
            ),
            "usage-record": (
                "record a consumer's queries against a certified metric",
                call(
                    us.record_usage,
                    "metric",
                    "consumer",
                    "used_on",
                    "queries",
                    actor=True,
                    kw={"rows_returned": "rows_returned"},
                ),
                c.spec(
                    "metric! consumer! used-on! queries:int!",
                    "rows-returned:int=0",
                ),
            ),
            "usage-top": (
                "most-queried metrics in a period",
                call(us.usage_top, "period_start", "period_end", "limit"),
                c.spec("@period @limit"),
            ),
            "contract-add": (
                "bind a producer to a consumer with freshness/completeness SLAs",
                call(
                    ct.add_contract,
                    "code",
                    "name",
                    "producer",
                    "consumer",
                    "dataset",
                    "freshness_hours",
                    "completeness_bps",
                    "owner",
                    actor=True,
                ),
                c.spec(
                    "code! name! producer! consumer! dataset!",
                    "freshness-hours:int! completeness-bps:int! owner!",
                ),
            ),
            "contract-list": (
                "data contracts by status, producer and consumer",
                call(ct.list_contracts, "status", "producer", "consumer", "limit"),
                c.spec("status producer consumer @limit"),
            ),
            "contract-show": (
                "one contract with schema versions and open breaches",
                call(ct.contract_detail, "code"),
                c.spec("=code"),
            ),
            "contract-status": (
                "activate, deprecate or retire a data contract",
                call(ct.set_contract_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "version-add": (
                "draft a schema version for a contract",
                call(
                    ct.add_contract_version,
                    "code",
                    "contract",
                    "major",
                    actor=True,
                    kw={"minor": "minor"},
                ),
                c.spec("code! contract! major:int! minor:int=0"),
            ),
            "version-column-add": (
                "add a typed column to a draft schema version",
                _contract_column_add,
                c.spec("version! column! column-type! not-null:flag key:flag"),
            ),
            "version-publish": (
                "publish a schema version (second person, compatibility-checked)",
                call(cp.publish_version, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "version-compatibility": (
                "classify a version's changes (exit 1 when breaking)",
                _compatibility,
                c.spec("=code"),
            ),
            "contract-evaluate": (
                "evaluate freshness/completeness SLAs (exit 1 on breach)",
                _evaluate_contract,
                c.spec(
                    "=code checked-at! last-delivery-at!",
                    "rows-expected:int! rows-received:int!",
                ),
            ),
            "breach-list": (
                "contract breaches by status, contract and kind",
                call(sl.list_breaches, "status", "contract", "kind", "limit"),
                c.spec("status contract kind @limit"),
            ),
            "breach-move": (
                "acknowledge a breach, or resolve it (second person)",
                call(sl.move_breach, "code", "status", actor=True, kw={"on": "on"}),
                c.spec("=code status! on:default="),
            ),
            "overview": (
                "warehouse readiness digest (exit 1 when not ready)",
                call(ov.warehouse_overview, "as_of", negative_unless_key="ready"),
                c.spec("as-of!"),
            ),
        },
    )

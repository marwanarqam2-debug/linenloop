"""Pharma operations leaves: release, tests, validation, quality.

Shares the ``pharma`` group registered in
:mod:`linenloop.cli.pharma`. Exit 1 is the negative answer: an
overview with blockers. Release, rejection, investigation closure,
protocol approval and CAPA verification are second-person decisions;
the actor is the decision-maker, so ``--actor`` must differ from
whoever processed, submitted, opened or completed the record.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    pharma_batches,
    pharma_dose,
    pharma_oos,
    pharma_quality,
    pharma_release,
    pharma_reports,
    pharma_tests,
    pharma_validation,
)
from linenloop.cli import common as c

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
ba, rl, te, va, qu, rp = (
    pharma_batches,
    pharma_release,
    pharma_tests,
    pharma_validation,
    pharma_quality,
    pharma_reports,
)


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "batch-process": (
                "mark a planned batch processed (stamps the processor)",
                call(ba.process_batch, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "dose-record": (
                "record one dosimeter reading in deci-kGy",
                call(
                    pharma_dose.record_dose,
                    "batch",
                    "dosimeter",
                    "position",
                    "dose_deci_kgy",
                    actor=True,
                ),
                c.spec("batch! dosimeter! position! dose-deci-kgy:int!"),
            ),
            "batch-submit": (
                "submit a processed batch into quarantine for release",
                call(ba.submit_batch, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "batch-release": (
                "second-person release against every gate",
                call(rl.release_batch, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "batch-reject": (
                "second-person rejection with a reason",
                call(rl.reject_batch, "code", "on", "reason", actor=True),
                c.spec("=code on! reason!"),
            ),
            "batch-audit": (
                "audit trail for one batch and its evidence chain",
                call(rp.batch_audit_trail, "code", "limit"),
                c.spec("=code @limit"),
            ),
            "test-record": (
                "record a bioburden/endotoxin result against its limit",
                call(
                    te.record_test,
                    "code",
                    "batch",
                    "kind",
                    "sample",
                    "result_value",
                    "limit_value",
                    "tested_on",
                    "lab",
                    actor=True,
                    kw={"alert_bps": "alert_bps"},
                ),
                c.spec(
                    "code! batch! kind! sample! result-value:int!",
                    "limit-value:int! tested-on! lab! alert-bps:int=8000",
                ),
            ),
            "test-list": (
                "test results by batch, outcome and status",
                call(te.list_tests, "batch", "outcome", "status", "limit"),
                c.spec("batch outcome status @limit"),
            ),
            "oos-open": (
                "open an out-of-spec investigation on a failing result",
                call(
                    pharma_oos.open_oos,
                    "code",
                    "test",
                    "on",
                    actor=True,
                    kw={"root_cause": "root_cause"},
                ),
                c.spec("code! test! on! root-cause:default=unknown"),
            ),
            "oos-close": (
                "close an investigation (second person; lab error invalidates)",
                call(
                    pharma_oos.close_oos,
                    "code",
                    "on",
                    "outcome",
                    "root_cause",
                    "disposition",
                    actor=True,
                    kw={"capa_code": "capa"},
                ),
                c.spec("=code on! outcome! root-cause! disposition! capa"),
            ),
            "protocol-add": (
                "draft an IQ/OQ/PQ validation protocol",
                call(
                    va.add_protocol,
                    "code",
                    "name",
                    "kind",
                    "plant",
                    "equipment",
                    actor=True,
                    kw={"programme_code": "programme"},
                ),
                c.spec("code! name! kind! plant! equipment! programme"),
            ),
            "protocol-step-add": (
                "add one step with its expected result",
                call(
                    va.add_step,
                    "protocol",
                    "sequence",
                    "description",
                    "expected",
                    actor=True,
                ),
                c.spec("protocol! sequence:int! description! expected!"),
            ),
            "protocol-step-execute": (
                "execute one protocol step with its actual result",
                call(
                    va.execute_step,
                    "protocol",
                    "sequence",
                    "result",
                    "actual",
                    "on",
                    actor=True,
                ),
                c.spec("protocol! sequence:int! result! actual! on!"),
            ),
            "protocol-status": (
                "approve (second person), execute, complete or fail a protocol",
                call(
                    va.set_protocol_status,
                    "code",
                    "status",
                    actor=True,
                    kw={"on_date": "on"},
                ),
                c.spec("=code status! on"),
            ),
            "deviation-open": (
                "open a deviation against a batch or protocol",
                call(
                    qu.open_deviation,
                    "code",
                    "source",
                    "severity",
                    "description",
                    "on",
                    actor=True,
                    kw={"batch_code": "batch", "protocol_code": "protocol"},
                ),
                c.spec("code! source! severity! description! on! batch protocol"),
            ),
            "deviation-close": (
                "close a deviation (second person; major needs a capa)",
                call(
                    qu.close_deviation,
                    "code",
                    "on",
                    actor=True,
                    kw={"capa_code": "capa"},
                ),
                c.spec("=code on! capa"),
            ),
            "capa-add": (
                "open a capa action with owner code and due date",
                call(qu.add_capa, "code", "title", "owner", "due", actor=True),
                c.spec("code! title! owner! due!"),
            ),
            "capa-status": (
                "start, complete or verify (second person) a capa action",
                call(
                    qu.set_capa_status,
                    "code",
                    "status",
                    actor=True,
                    kw={"on_date": "on"},
                ),
                c.spec("=code status! on"),
            ),
            "overview": (
                "pharma readiness digest (exit 1 on blockers)",
                call(rp.pharma_overview, "as_of", negative_unless_key="ready"),
                c.spec("as-of!"),
            ),
            "billing-report": (
                "released-batch billing by programme for a period",
                call(rp.billing_report, "period_start", "period_end", "customer"),
                c.spec("@period customer"),
            ),
        },
    )

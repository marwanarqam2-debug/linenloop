"""Doctor checks for notifications, documents, service and cases."""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.documents import content_hash
from linenloop.health_common import check, count_check


def customer_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if "notification_outbox" in table_set:
        count_check(
            db,
            checks,
            "outbox_attempts",
            "SELECT COUNT(*) AS n FROM notification_outbox"
            " WHERE attempts < 0 OR (status = 'sent' AND sent_at IS NULL)",
            "outbox attempts and sent stamps agree",
            "{n} outbox message(s) inconsistent",
        )
        count_check(
            db,
            checks,
            "case_sla_clocks",
            "SELECT COUNT(*) AS n FROM cases"
            " WHERE resolution_due < first_response_due"
            " OR (status = 'resolved' AND resolved_at IS NULL)",
            "case SLA clocks are ordered and stamped",
            "{n} case(s) with disordered SLA clocks",
        )
        count_check(
            db,
            checks,
            "service_credit_states",
            "SELECT COUNT(*) AS n FROM service_credits"
            " WHERE credit_cents < 0"
            " OR (status = 'applied' AND credit_note_code = '')"
            " OR (status IN ('approved', 'applied') AND approved_by = '')",
            "service credits carry their approval trail",
            "{n} service credit(s) missing approval trail",
        )
    if "generated_documents" in table_set:
        rows = db.query("SELECT content, content_hash FROM generated_documents")
        bad = sum(1 for row in rows if content_hash(str(row["content"])) != row["content_hash"])
        checks.append(
            check(
                "document_hashes",
                "ok" if bad == 0 else "fail",
                "stored documents match their hashes"
                if bad == 0
                else f"{bad} document(s) fail their content hash",
            )
        )
    return checks

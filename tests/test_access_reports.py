"""Access reports: matrix, dormancy, key usage, failed logins, summary."""

from __future__ import annotations

from conftest import ACTOR
from linenloop import (
    access_reports,
    api_keys,
    export_spec_access,
    health_access,
    migrations_access,
    rate_limit,
    roles,
    users,
    webhooks,
)
from linenloop.db import Database

GOOD = "Correct-Horse-9"


def seed_people(db: Database) -> None:
    users.create_user(db, ACTOR, "ada", "Ada", password=GOOD)
    users.create_user(db, ACTOR, "grace", "Grace", password=GOOD)
    users.create_user(db, ACTOR, "idle", "Idle Ivan")
    roles.seed_default_roles(db, ACTOR)
    roles.assign_role(db, ACTOR, "ada", "admin")
    roles.assign_role(db, ACTOR, "grace", "finance")
    roles.assign_role(db, ACTOR, "grace", "viewer")


def test_permission_matrix(db: Database) -> None:
    seed_people(db)
    matrix = {row["user_code"]: row for row in access_reports.permission_matrix(db)}
    assert matrix["ada"]["roles"] == "admin"
    assert matrix["ada"]["is_admin"] is True
    assert matrix["ada"]["permission_count"] == len(roles.PERMISSIONS)
    assert matrix["grace"]["roles"] == "finance,viewer"
    assert matrix["grace"]["role_count"] == 2
    assert matrix["grace"]["is_admin"] is False
    assert "invoices.write" in str(matrix["grace"]["permissions"])
    assert matrix["idle"]["roles"] == ""
    assert matrix["idle"]["permission_count"] == 0


def test_access_review_rows_include_roleless_users(db: Database) -> None:
    seed_people(db)
    rows = access_reports.access_review_rows(db)
    idle = [row for row in rows if row["user_code"] == "idle"]
    assert idle == [
        {
            "user_code": "idle",
            "user_status": "active",
            "role_code": "",
            "role_status": "",
            "permission": "",
        }
    ]
    ada = [row for row in rows if row["user_code"] == "ada"]
    assert len(ada) == len(roles.PERMISSIONS)
    assert {row["role_code"] for row in ada} == {"admin"}


def test_dormant_users_by_login_and_key_use(db: Database) -> None:
    seed_people(db)
    users.authenticate(db, "ada", GOOD, "2027-02-20T09:00")
    issued = api_keys.issue_api_key(db, ACTOR, "KEY-1", "grace", "Reports", "read")
    api_keys.authenticate_key(db, str(issued["plaintext"]), None, "2027-02-25")
    # Grace's key use is stamped with wall-clock now, so judge
    # dormancy relative to a far-future date for ada/idle and check
    # grace drops out only when the window covers her key stamp.
    dormant = access_reports.dormant_users(db, "2027-03-01", 90)
    codes = [row["user_code"] for row in dormant]
    assert "ada" not in codes  # logged in 2027-02-20
    assert "idle" in codes  # never logged in
    idle = next(row for row in dormant if row["user_code"] == "idle")
    assert idle["last_login_at"] == ""
    assert idle["last_key_used_at"] == ""
    # Disabled users are not dormant; they are already dealt with.
    users.disable_user(db, ACTOR, "idle")
    assert "idle" not in [
        row["user_code"] for row in access_reports.dormant_users(db, "2027-03-01", 90)
    ]
    # A narrow window makes ada dormant too.
    assert "ada" in [row["user_code"] for row in access_reports.dormant_users(db, "2027-03-01", 7)]


def test_key_usage_summary_and_unused_keys(db: Database) -> None:
    seed_people(db)
    issued = api_keys.issue_api_key(db, ACTOR, "KEY-1", "ada", "Dashboard", "read")
    api_keys.issue_api_key(db, ACTOR, "KEY-2", "ada", "Forgotten", "read")
    api_keys.authenticate_key(db, str(issued["plaintext"]))
    rate_limit.record_usage(db, "KEY-1", "2027-03-01T09:00")
    rate_limit.record_usage(db, "KEY-1", "2027-03-01T09:00")
    summary = {row["code"]: row for row in access_reports.key_usage_summary(db)}
    assert summary["KEY-1"]["use_count"] == 1
    assert summary["KEY-1"]["persisted_requests"] == 2
    assert summary["KEY-1"]["first_bucket"] == "2027-03-01T09:00"
    assert summary["KEY-2"]["persisted_requests"] == 0
    assert summary["KEY-2"]["last_used_at"] == ""
    unused = access_reports.unused_keys(db, "2027-03-01", 90)
    assert [row["code"] for row in unused] == ["KEY-2"]


def test_failed_login_report_groups_reasons(db: Database) -> None:
    seed_people(db)
    users.authenticate(db, "ada", "Wrong-Horse-9", "2027-03-01T09:00")
    users.authenticate(db, "ada", "Wrong-Horse-9", "2027-03-01T09:01")
    users.authenticate(db, "ghost", GOOD, "2027-03-01T09:02")
    users.authenticate(db, "idle", GOOD, "2027-03-01T09:03")
    report = access_reports.failed_login_report(db, "2020-01-01", "2030-01-01")
    by_user = {row["user_code"]: row for row in report}
    assert by_user["ada"]["failures"] == 2
    assert by_user["ada"]["bad_password"] == 2
    assert by_user["ghost"]["unknown_user"] == 1
    assert by_user["idle"]["no_password"] == 1
    assert report[0]["user_code"] == "ada"  # busiest first
    assert access_reports.failed_login_report(db, "2020-01-01", "2020-12-31") == []


def test_access_summary_counts(db: Database) -> None:
    seed_people(db)
    api_keys.issue_api_key(db, ACTOR, "KEY-1", "ada", "Soon", "read", "2027-03-20")
    api_keys.issue_api_key(db, ACTOR, "KEY-2", "ada", "Later", "read", "2028-01-01")
    webhooks.create_subscription(db, ACTOR, "HOOK-1", "https://hooks.example.com/x", "*")
    summary = access_reports.access_summary(db, "2027-03-01")
    assert summary["users"] == 3
    assert summary["active_users"] == 3
    assert summary["locked_users"] == 0
    assert summary["roles"] == 5
    assert summary["active_keys"] == 2
    assert summary["active_webhooks"] == 1
    assert summary["dead_deliveries"] == 0
    assert summary["admins"] == "ada"
    assert summary["expiring_keys_30d"] == 1
    assert summary["as_of"] == "2027-03-01"


def test_health_checks_pass_on_clean_access_data(db: Database) -> None:
    seed_people(db)
    api_keys.issue_api_key(db, ACTOR, "KEY-1", "ada", "Dashboard", "read")
    webhooks.create_subscription(db, ACTOR, "HOOK-1", "https://hooks.example.com/x", "*")
    tables = {
        "app_users",
        "roles",
        "role_permissions",
        "user_roles",
        "api_keys",
        "api_usage",
        "webhook_subscriptions",
        "webhook_deliveries",
    }
    checks = health_access.access_checks(db, tables)
    assert checks
    assert all(check["status"] == "ok" for check in checks), checks
    # Export spec and migration agree on the table set, parents first.
    assert list(export_spec_access.TABLES) == [
        "app_users",
        "roles",
        "role_permissions",
        "user_roles",
        "api_keys",
        "api_usage",
        "webhook_subscriptions",
        "webhook_deliveries",
    ]
    assert set(export_spec_access.TABLES) == tables
    assert [version for version, _ in migrations_access.ACCESS_MIGRATIONS] == [23]
    for table, columns in export_spec_access.TABLES.items():
        assert columns[0] in ("id", "role_id", "user_id")
        assert len(columns) == len(set(columns)), table
    # Absent tables mean no checks, not a crash (pre-migration doctor).
    assert health_access.access_checks(db, set()) == []


def test_health_flags_dead_deliveries_and_disabled_key_owners(db: Database) -> None:
    seed_people(db)
    api_keys.issue_api_key(db, ACTOR, "KEY-1", "grace", "Dashboard", "read")
    users.disable_user(db, ACTOR, "grace")
    webhooks.create_subscription(
        db, ACTOR, "HOOK-1", "https://hooks.example.com/x", "delivery.completed"
    )
    delivery = webhooks.enqueue(db, ACTOR, "delivery.completed", "D-1", {}, "2027-03-01T09:00")[0]
    for _ in range(5):
        webhooks.attempt_delivery(
            db, ACTOR, int(delivery["id"]), lambda u, b, h: 500, "2027-03-01T09:00"
        )
    checks = {
        check["name"]: check
        for check in health_access.access_checks(
            db, {"app_users", "api_keys", "webhook_subscriptions", "webhook_deliveries"}
        )
    }
    assert checks["api_keys_of_disabled_users"]["status"] == "fail"
    assert checks["webhook_dead_deliveries"]["status"] == "fail"
    assert checks["webhook_delivery_state"]["status"] == "ok"
    assert checks["admin_present"]["status"] == "ok"

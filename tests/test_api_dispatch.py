"""Dispatch: routing, auth, scopes, pagination, errors, rate limits.

Also covers the route table matcher and both rate-limit mechanisms,
since dispatch is where they meet.
"""

from __future__ import annotations

import pytest

from conftest import ACTOR, seed_contract_stock
from linenloop import api_keys, api_routes, rate_limit, users
from linenloop.api_dispatch import dispatch
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.deliveries import add_delivery_line, plan_delivery
from linenloop.errors import ValidationError

AT = "2027-03-01T09:00"


@pytest.fixture()
def key(db: Database) -> str:
    users.create_user(db, ACTOR, "ada", "Ada")
    issued = api_keys.issue_api_key(db, ACTOR, "KEY-1", "ada", "Test", "read,deliveries.write")
    return str(issued["plaintext"])


def seed_customers(db: Database, count: int) -> None:
    for index in range(count):
        add_customer(db, ACTOR, f"HTL-{index:02d}", f"Hotel {index}", "hotel")


# --- route table ---------------------------------------------------------


def test_match_route_extracts_params() -> None:
    matched = api_routes.match_route("get", "/customers/HTL-01/")
    assert matched is not None
    route, params = matched
    assert route.handler == "get_customer"
    assert route.scope == "customers.read"
    assert params == {"code": "HTL-01"}
    assert api_routes.match_route("GET", "/customers") is not None
    assert api_routes.match_route("POST", "/customers") is None
    assert api_routes.match_route("GET", "/nope") is None
    assert api_routes.match_route("GET", "/customers/HTL-01/extra") is None


def test_classify_distinguishes_404_and_405() -> None:
    assert api_routes.classify("GET", "/nope")["kind"] == "not_found"
    verdict = api_routes.classify("DELETE", "/customers/HTL-01")
    assert verdict["kind"] == "method_not_allowed"
    assert verdict["allowed_methods"] == ["GET"]
    assert api_routes.allowed_methods("/deliveries/D-1/pick") == ["POST"]
    rows = api_routes.list_routes()
    assert rows[0] == {
        "method": "GET",
        "path": "/health",
        "handler": "health",
        "scope": "public",
        "summary": "Service health and schema version",
    }
    assert len(rows) == len(api_routes.ROUTES)


# --- rate limiting -------------------------------------------------------


def test_token_bucket_with_injected_clock() -> None:
    now = [1000.0]
    limiter = rate_limit.RateLimiter(60, clock=lambda: now[0])
    assert limiter.remaining("KEY-1") == 60
    for _ in range(60):
        assert limiter.allow("KEY-1") is True
    assert limiter.allow("KEY-1") is False
    assert limiter.remaining("KEY-1") == 0
    assert limiter.allow("KEY-2") is True
    now[0] += 30.0  # half a minute refills half the bucket
    assert limiter.remaining("KEY-1") == 30
    assert limiter.allow("KEY-1", cost=30) is True
    assert limiter.allow("KEY-1") is False
    limiter.reset("KEY-1")
    assert limiter.remaining("KEY-1") == 60
    with pytest.raises(ValidationError, match="at least 1"):
        rate_limit.RateLimiter(0)


def test_persisted_usage_buckets(db: Database) -> None:
    assert rate_limit.minute_bucket(AT) == "2027-03-01T09:00"
    first = rate_limit.record_usage(db, "KEY-1", AT)
    assert first["request_count"] == 1
    second = rate_limit.record_usage(db, "KEY-1", "2027-03-01T09:00:45")
    assert second["request_count"] == 2
    assert rate_limit.usage_in_minute(db, "KEY-1", AT) == 2
    assert rate_limit.usage_in_minute(db, "KEY-1", "2027-03-01T09:01") == 0
    verdict = rate_limit.check_rate_limit(db, "KEY-1", 2, AT)
    assert verdict == {
        "key_code": "KEY-1",
        "minute_bucket": "2027-03-01T09:00",
        "used": 2,
        "limit_per_minute": 2,
        "allowed": False,
        "remaining": 0,
    }
    refused = rate_limit.consume(db, "KEY-1", 2, AT)
    assert refused["allowed"] is False
    assert rate_limit.usage_in_minute(db, "KEY-1", AT) == 2  # refusals not counted
    report = rate_limit.usage_report(db, "2027-03-01", "2027-03-01")
    assert report == [
        {
            "key_code": "KEY-1",
            "day": "2027-03-01",
            "requests": 2,
            "active_minutes": 1,
            "peak_minute": 2,
        }
    ]
    assert rate_limit.prune_usage(db, ACTOR, "2027-03-02") == {
        "before_date": "2027-03-02",
        "deleted_buckets": 1,
    }
    assert rate_limit.key_usage_totals(db) == []


# --- dispatch ------------------------------------------------------------


def test_health_is_public(db: Database) -> None:
    status, payload = dispatch(db, "GET", "/health")
    assert status == 200
    assert payload["data"]["status"] == "ok"
    assert payload["data"]["schema_version"] >= 23


def test_unknown_route_and_wrong_method(db: Database, key: str) -> None:
    status, payload = dispatch(db, "GET", "/nope", api_key=key)
    assert status == 404
    assert payload == {"error": {"code": "not_found", "message": "no such route: GET /nope"}}
    status, payload = dispatch(db, "DELETE", "/customers", api_key=key)
    assert status == 405
    assert payload["error"]["code"] == "method_not_allowed"
    assert "GET" in payload["error"]["message"]


def test_auth_required_and_scope_enforced(db: Database, key: str) -> None:
    seed_customers(db, 1)
    status, payload = dispatch(db, "GET", "/customers")
    assert status == 401
    assert payload["error"]["code"] == "unauthenticated"
    status, _ = dispatch(db, "GET", "/customers", api_key="llk_bogus-bogus-bogus")
    assert status == 401
    # read scope covers customers.read but not the access report's
    # reports.read? reports.read ends in .read, so it does; use a
    # write-only key against a read route for the 403 instead.
    issued = api_keys.issue_api_key(db, ACTOR, "KEY-2", "ada", "Writer", "invoices.write")
    status, payload = dispatch(db, "GET", "/customers", api_key=str(issued["plaintext"]))
    assert status == 403
    assert payload["error"]["code"] == "forbidden"
    assert "customers.read" in payload["error"]["message"]


def test_list_pagination_and_filters(db: Database, key: str) -> None:
    seed_customers(db, 7)
    status, payload = dispatch(
        db, "GET", "/customers", {"limit": "3", "offset": "0"}, api_key=key, at=AT
    )
    assert status == 200
    assert [row["code"] for row in payload["data"]] == ["HTL-00", "HTL-01", "HTL-02"]
    assert payload["pagination"] == {
        "limit": 3,
        "offset": 0,
        "total": 7,
        "next_offset": 3,
        "prev_offset": None,
    }
    status, payload = dispatch(
        db, "GET", "/customers", {"limit": "3", "offset": "6"}, api_key=key, at=AT
    )
    assert [row["code"] for row in payload["data"]] == ["HTL-06"]
    assert payload["pagination"]["next_offset"] is None
    assert payload["pagination"]["prev_offset"] == 3
    status, payload = dispatch(db, "GET", "/customers", {"status": "suspended"}, api_key=key, at=AT)
    assert payload["data"] == []
    assert payload["pagination"]["total"] == 0


@pytest.mark.parametrize(
    "query",
    [
        {"limit": "0"},
        {"limit": "201"},
        {"limit": "many"},
        {"offset": "-1"},
        {"offset": "x"},
        {"bogus": "1"},
    ],
)
def test_bad_pagination_and_query_refused(db: Database, key: str, query: dict[str, str]) -> None:
    status, payload = dispatch(db, "GET", "/customers", query, api_key=key, at=AT)
    assert status == 400
    assert payload["error"]["code"] == "validation"


def test_get_one_and_missing(db: Database, key: str) -> None:
    seed_customers(db, 1)
    status, payload = dispatch(db, "GET", "/customers/HTL-00", api_key=key, at=AT)
    assert status == 200
    assert payload["data"]["name"] == "Hotel 0"
    status, payload = dispatch(db, "GET", "/customers/HTL-99", api_key=key, at=AT)
    assert status == 404
    assert payload["error"]["code"] == "not_found"
    status, _ = dispatch(db, "GET", "/customers/HTL-00", {"limit": "1"}, api_key=key, at=AT)
    assert status == 400
    status, _ = dispatch(db, "GET", "/customers", body={"x": 1}, api_key=key, at=AT)
    assert status == 400


def test_delivery_write_flow_and_body_validation(db: Database, key: str) -> None:
    seed_contract_stock(db)
    plan_delivery(db, ACTOR, "D-1", "C-1", "2027-02-01")
    add_delivery_line(db, ACTOR, "D-1", "SHT-Q", "collect", 100)
    # Complete before dispatch is a state conflict, not a 400.
    status, payload = dispatch(db, "POST", "/deliveries/D-1/complete", api_key=key, at=AT)
    assert status == 409
    assert payload["error"]["code"] == "state"
    status, payload = dispatch(
        db, "POST", "/deliveries/D-1/pick", body={"surprise": 1}, api_key=key, at=AT
    )
    assert status == 400
    assert "surprise" in payload["error"]["message"]
    status, payload = dispatch(db, "POST", "/deliveries/D-1/pick", api_key=key, at=AT)
    assert status == 200
    assert payload["data"]["status"] == "picked"
    status, payload = dispatch(db, "POST", "/deliveries/D-1/dispatch", api_key=key, at=AT)
    assert payload["data"]["status"] == "dispatched"
    status, payload = dispatch(
        db,
        "POST",
        "/deliveries/D-1/complete",
        body={"collected": {"SHT-Q": "many"}},
        api_key=key,
        at=AT,
    )
    assert status == 400
    status, payload = dispatch(
        db,
        "POST",
        "/deliveries/D-1/complete",
        body={"collected": {"SHT-Q": 100}, "bogus": {}},
        api_key=key,
        at=AT,
    )
    assert status == 400
    status, payload = dispatch(
        db,
        "POST",
        "/deliveries/D-1/complete",
        body={"collected": {"SHT-Q": 100}},
        api_key=key,
        at=AT,
    )
    assert status == 200
    assert payload["data"]["status"] == "delivered"
    # The API actor in the audit trail is the key's owner.
    actors = db.query("SELECT DISTINCT actor FROM audit_log WHERE action = 'delivery.status'")
    assert {"actor": "ada"} in actors


def test_rate_limit_returns_429(db: Database, key: str) -> None:
    seed_customers(db, 1)
    for _ in range(3):
        status, _ = dispatch(db, "GET", "/customers", api_key=key, at=AT, rate_limit_per_minute=3)
        assert status == 200
    status, payload = dispatch(db, "GET", "/customers", api_key=key, at=AT, rate_limit_per_minute=3)
    assert status == 429
    assert payload["error"]["code"] == "rate_limited"
    # Next minute the budget resets.
    status, _ = dispatch(
        db,
        "GET",
        "/customers",
        api_key=key,
        at="2027-03-01T09:01",
        rate_limit_per_minute=3,
    )
    assert status == 200
    # Health is never throttled.
    status, _ = dispatch(db, "GET", "/health", at=AT, rate_limit_per_minute=1)
    assert status == 200


def test_access_review_route(db: Database, key: str) -> None:
    status, payload = dispatch(db, "GET", "/reports/access-review", api_key=key, at=AT)
    assert status == 200
    assert payload["data"] == [
        {
            "user_code": "ada",
            "user_status": "active",
            "role_code": "",
            "role_status": "",
            "permission": "",
        }
    ]

"""Pure HTTP dispatch: request in, (status, payload) out. No sockets.

The server adapter (:mod:`linenloop.api_server`) translates bytes to
this call and back; everything testable lives here. Order of checks
is deliberate: route first (404/405), then authentication (401), then
scope (403), then rate limit (429), then body/query validation (400).
An unauthenticated caller learns nothing about payload rules, and a
throttled key is refused before work is done on its behalf. Errors
share one envelope, ``{"error": {"code": ..., "message": ...}}``, so
clients parse one shape. Unknown query fields and unknown body
fields are refused rather than ignored: silently dropping a typo'd
filter returns unfiltered data that looks filtered.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from linenloop import access_reports, api_keys, billing, contracts, customers, deliveries, items
from linenloop import rate_limit as rate
from linenloop.api_routes import Route, classify
from linenloop.db import Database, Row, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError

DEFAULT_PAGE_LIMIT = 50
MAX_PAGE_LIMIT = 200
_FETCH_LIMIT = 10000

# Query filters each list handler accepts, beyond limit/offset.
_LIST_FILTERS: dict[str, tuple[str, ...]] = {
    "list_customers": ("status", "kind"),
    "list_items": ("category", "status"),
    "list_contracts": ("customer", "status"),
    "list_deliveries": ("status", "contract"),
    "list_invoices": ("customer", "status"),
    "access_review": (),
}
_COMPLETE_FIELDS = ("delivered", "collected", "damaged")


def _error(status: int, code: str, message: str) -> tuple[int, dict[str, Any]]:
    return status, {"error": {"code": code, "message": message}}


def _pagination(query: dict[str, str]) -> tuple[int, int]:
    raw_limit = query.get("limit", str(DEFAULT_PAGE_LIMIT))
    raw_offset = query.get("offset", "0")
    try:
        limit = int(raw_limit)
        offset = int(raw_offset)
    except ValueError:
        raise ValidationError("limit and offset must be integers") from None
    if not 1 <= limit <= MAX_PAGE_LIMIT:
        raise ValidationError(f"limit must be between 1 and {MAX_PAGE_LIMIT}: {limit}")
    if offset < 0:
        raise ValidationError(f"offset must be at least 0: {offset}")
    return limit, offset


def _page(rows: list[dict[str, Any]], limit: int, offset: int) -> dict[str, Any]:
    total = len(rows)
    window = rows[offset : offset + limit]
    next_offset = offset + limit if offset + limit < total else None
    prev_offset = max(0, offset - limit) if offset > 0 else None
    return {
        "data": window,
        "pagination": {
            "limit": limit,
            "offset": offset,
            "total": total,
            "next_offset": next_offset,
            "prev_offset": prev_offset,
        },
    }


def _check_query(handler: str, query: dict[str, str]) -> None:
    allowed = {"limit", "offset", *_LIST_FILTERS.get(handler, ())}
    unknown = sorted(set(query) - allowed)
    if unknown:
        raise ValidationError(f"unknown query parameter(s): {', '.join(unknown)}")


def _list_rows(db: Database, handler: str, query: dict[str, str]) -> list[dict[str, Any]]:
    if handler == "list_customers":
        return customers.list_customers(db, query.get("status"), query.get("kind"), _FETCH_LIMIT)
    if handler == "list_items":
        return items.list_items(db, query.get("category"), query.get("status"), _FETCH_LIMIT)
    if handler == "list_contracts":
        return contracts.list_contracts(
            db, query.get("customer"), query.get("status"), _FETCH_LIMIT
        )
    if handler == "list_deliveries":
        return deliveries.list_deliveries(
            db, query.get("status"), query.get("contract"), _FETCH_LIMIT
        )
    if handler == "list_invoices":
        return billing.list_invoices(db, query.get("customer"), query.get("status"), _FETCH_LIMIT)
    return access_reports.access_review_rows(db)


_GETTERS: dict[str, Callable[[Database, str], Row]] = {
    "get_customer": customers.get_customer,
    "get_item": items.get_item,
    "get_contract": contracts.get_contract,
    "get_delivery": deliveries.get_delivery,
    "get_invoice": billing.get_invoice,
}


def _quantity_map(body: dict[str, Any], field: str) -> dict[str, int]:
    value = body.get(field, {})
    if not isinstance(value, dict):
        raise ValidationError(f"{field} must be an object of item code to quantity")
    result: dict[str, int] = {}
    for item_code, quantity in value.items():
        if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity < 0:
            raise ValidationError(f"{field}.{item_code} must be a non-negative integer")
        result[str(item_code)] = quantity
    return result


def _write(db: Database, route: Route, code: str, actor: str, body: dict[str, Any] | None) -> Row:
    payload = body or {}
    if route.handler == "complete_delivery":
        unknown = sorted(set(payload) - set(_COMPLETE_FIELDS))
        if unknown:
            raise ValidationError(f"unknown body field(s): {', '.join(unknown)}")
        return deliveries.complete_delivery(
            db,
            actor,
            code,
            delivered=_quantity_map(payload, "delivered") or None,
            collected=_quantity_map(payload, "collected") or None,
            damaged=_quantity_map(payload, "damaged") or None,
        )
    if payload:
        raise ValidationError(
            f"unknown body field(s): {', '.join(sorted(payload))} (this endpoint takes no body)"
        )
    if route.handler == "pick_delivery":
        return deliveries.pick_delivery(db, actor, code)
    return deliveries.dispatch_delivery(db, actor, code)


def dispatch(
    db: Database,
    method: str,
    path: str,
    query: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
    api_key: str | None = None,
    on_date: str | None = None,
    at: str | None = None,
    rate_limit_per_minute: int = rate.DEFAULT_LIMIT_PER_MINUTE,
) -> tuple[int, dict[str, Any]]:
    """Dispatch one request; returns (HTTP status, JSON-able payload).

    ``on_date`` judges key expiry; ``at`` is the moment rate-limit
    buckets use (defaults to now). Both are injectable so tests never
    depend on the wall clock. The public health route skips auth and
    rate limiting entirely.
    """
    query = query or {}
    verdict = classify(method, path)
    if verdict["kind"] == "not_found":
        return _error(404, "not_found", f"no such route: {method.upper()} {path}")
    if verdict["kind"] == "method_not_allowed":
        allowed = ", ".join(verdict["allowed_methods"])
        return _error(405, "method_not_allowed", f"{path} allows: {allowed}")
    route: Route = verdict["route"]
    params: dict[str, str] = verdict["params"]
    try:
        if route.handler == "health":
            if query:
                raise ValidationError(f"unknown query parameter(s): {', '.join(sorted(query))}")
            row = db.query_one("SELECT version FROM schema_version")
            return 200, {
                "data": {
                    "status": "ok",
                    "schema_version": int(row["version"]) if row else 0,
                }
            }
        if not api_key:
            return _error(401, "unauthenticated", "an API key is required (X-API-Key header)")
        auth = api_keys.authenticate_key(db, api_key, route.scope, on_date)
        if not auth["ok"]:
            if auth["reason"] == "insufficient_scope":
                return _error(403, "forbidden", f"key lacks required scope: {route.scope}")
            return _error(401, "unauthenticated", f"API key refused: {auth['reason']}")
        moment = at or utc_now()
        limit_verdict = rate.consume(db, str(auth["key_code"]), rate_limit_per_minute, moment)
        if not limit_verdict["allowed"]:
            return _error(
                429,
                "rate_limited",
                f"rate limit of {rate_limit_per_minute} requests per minute exceeded"
                f" for key {auth['key_code']}",
            )
        if route.method == "GET":
            if body:
                raise ValidationError("GET requests take no body")
            if route.handler in _GETTERS:
                if query:
                    raise ValidationError(f"unknown query parameter(s): {', '.join(sorted(query))}")
                return 200, {"data": _GETTERS[route.handler](db, params["code"])}
            _check_query(route.handler, query)
            limit, offset = _pagination(query)
            return 200, _page(_list_rows(db, route.handler, query), limit, offset)
        if query:
            raise ValidationError(f"unknown query parameter(s): {', '.join(sorted(query))}")
        row = _write(db, route, params["code"], str(auth["user_code"]), body)
        return 200, {"data": row}
    except NotFoundError as exc:
        return _error(404, exc.code, exc.message)
    except ValidationError as exc:
        return _error(400, exc.code, exc.message)
    except (ConflictError, StateError) as exc:
        return _error(409, exc.code, exc.message)

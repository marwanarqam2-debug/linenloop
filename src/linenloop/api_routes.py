"""The HTTP route table as data.

One tuple is the whole API surface: dispatch matches against it, the
OpenAPI document is generated from it, and the drift check compares
the two. Adding an endpoint means adding a row here and a handler in
:mod:`linenloop.api_dispatch`; there is no second list to forget.
Paths use ``{code}`` placeholders for the coded-entity segment every
domain record already has. An empty scope means public (health only).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    handler: str
    scope: str
    summary: str

    @property
    def parameters(self) -> tuple[str, ...]:
        return tuple(
            segment[1:-1]
            for segment in self.path.split("/")
            if segment.startswith("{") and segment.endswith("}")
        )


ROUTES: tuple[Route, ...] = (
    Route("GET", "/health", "health", "", "Service health and schema version"),
    Route("GET", "/customers", "list_customers", "customers.read", "List customers"),
    Route("GET", "/customers/{code}", "get_customer", "customers.read", "One customer"),
    Route("GET", "/items", "list_items", "items.read", "List catalogue items"),
    Route("GET", "/items/{code}", "get_item", "items.read", "One catalogue item"),
    Route("GET", "/contracts", "list_contracts", "contracts.read", "List contracts"),
    Route("GET", "/contracts/{code}", "get_contract", "contracts.read", "One contract"),
    Route("GET", "/deliveries", "list_deliveries", "deliveries.read", "List deliveries"),
    Route("GET", "/deliveries/{code}", "get_delivery", "deliveries.read", "One delivery"),
    Route(
        "POST",
        "/deliveries/{code}/pick",
        "pick_delivery",
        "deliveries.write",
        "Pick a planned delivery",
    ),
    Route(
        "POST",
        "/deliveries/{code}/dispatch",
        "dispatch_delivery",
        "deliveries.write",
        "Dispatch a picked delivery",
    ),
    Route(
        "POST",
        "/deliveries/{code}/complete",
        "complete_delivery",
        "deliveries.write",
        "Complete a dispatched delivery with actuals",
    ),
    Route("GET", "/invoices", "list_invoices", "invoices.read", "List invoices"),
    Route("GET", "/invoices/{code}", "get_invoice", "invoices.read", "One invoice"),
    Route(
        "GET",
        "/reports/access-review",
        "access_review",
        "reports.read",
        "User/role/permission review rows",
    ),
)


def _segments(path: str) -> list[str]:
    cleaned = path.strip()
    if len(cleaned) > 1 and cleaned.endswith("/"):
        cleaned = cleaned.rstrip("/")
    if not cleaned.startswith("/"):
        cleaned = "/" + cleaned
    return [segment for segment in cleaned.split("/") if segment]


def _match_path(route: Route, path: str) -> dict[str, str] | None:
    route_segments = _segments(route.path)
    path_segments = _segments(path)
    if len(route_segments) != len(path_segments):
        return None
    params: dict[str, str] = {}
    for route_segment, path_segment in zip(route_segments, path_segments, strict=True):
        if route_segment.startswith("{") and route_segment.endswith("}"):
            params[route_segment[1:-1]] = unquote(path_segment)
        elif route_segment != path_segment:
            return None
    return params


def match_route(method: str, path: str) -> tuple[Route, dict[str, str]] | None:
    """The route for a method+path and its captured parameters, or None."""
    verb = method.strip().upper()
    for route in ROUTES:
        if route.method != verb:
            continue
        params = _match_path(route, path)
        if params is not None:
            return route, params
    return None


def allowed_methods(path: str) -> list[str]:
    """Methods whose routes match this path shape, whatever the verb."""
    return sorted({route.method for route in ROUTES if _match_path(route, path) is not None})


def classify(method: str, path: str) -> dict[str, Any]:
    """Distinguish 404 from 405: unknown path versus known path, wrong verb.

    A client told only "not found" for a real resource with the wrong
    method will debug the URL; the allowed-methods list points at the
    actual mistake.
    """
    matched = match_route(method, path)
    if matched is not None:
        route, params = matched
        return {"kind": "ok", "route": route, "params": params, "allowed_methods": [route.method]}
    methods = allowed_methods(path)
    if methods:
        return {
            "kind": "method_not_allowed",
            "route": None,
            "params": {},
            "allowed_methods": methods,
        }
    return {"kind": "not_found", "route": None, "params": {}, "allowed_methods": []}


def list_routes() -> list[dict[str, Any]]:
    """The table as plain rows for the CLI and documentation."""
    return [
        {
            "method": route.method,
            "path": route.path,
            "handler": route.handler,
            "scope": route.scope or "public",
            "summary": route.summary,
        }
        for route in ROUTES
    ]

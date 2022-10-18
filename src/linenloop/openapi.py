"""OpenAPI 3.1 generation from the route table, with a drift check.

The document is generated, never hand-maintained: paths, methods,
parameters and security come from :data:`linenloop.api_routes.ROUTES`,
so the published contract cannot quietly diverge from dispatch. The
drift check exists for the other direction -- a document file someone
edited or generated from an older build -- and names every path or
method that disagrees with the table.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from linenloop.api_routes import ROUTES, Route

API_VERSION = "0.16.0"
_ERROR_REF = {"$ref": "#/components/schemas/Error"}


def _error_response(description: str) -> dict[str, Any]:
    return {
        "description": description,
        "content": {"application/json": {"schema": _ERROR_REF}},
    }


def _operation(route: Route) -> dict[str, Any]:
    parameters: list[dict[str, Any]] = [
        {
            "name": name,
            "in": "path",
            "required": True,
            "schema": {"type": "string"},
            "description": "Coded entity identifier",
        }
        for name in route.parameters
    ]
    is_list = route.method == "GET" and not route.parameters and route.handler != "health"
    if is_list:
        parameters.extend(
            [
                {
                    "name": "limit",
                    "in": "query",
                    "required": False,
                    "schema": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
                },
                {
                    "name": "offset",
                    "in": "query",
                    "required": False,
                    "schema": {"type": "integer", "minimum": 0, "default": 0},
                },
            ]
        )
    success_schema: dict[str, Any] = (
        {"$ref": "#/components/schemas/PagedList"}
        if is_list
        else {
            "type": "object",
            "properties": {"data": {"type": "object"}},
            "required": ["data"],
        }
    )
    operation: dict[str, Any] = {
        "operationId": route.handler,
        "summary": route.summary,
        "parameters": parameters,
        "responses": {
            "200": {
                "description": "Success",
                "content": {"application/json": {"schema": success_schema}},
            },
            "400": _error_response("Validation failed or unknown field"),
            "401": _error_response("Missing, unknown, revoked or expired API key"),
            "403": _error_response("API key lacks the required scope"),
            "404": _error_response("No such route or record"),
            "405": _error_response("Path exists, method does not"),
            "409": _error_response("State conflict"),
            "429": _error_response("Rate limit exceeded"),
        },
    }
    if route.scope:
        operation["security"] = [{"ApiKeyAuth": []}]
        operation["x-required-scope"] = route.scope
    else:
        operation["security"] = []
    if route.method == "POST":
        properties: dict[str, Any] = {}
        if route.handler == "complete_delivery":
            quantity_map = {
                "type": "object",
                "additionalProperties": {"type": "integer", "minimum": 0},
            }
            properties = {
                "delivered": quantity_map,
                "collected": quantity_map,
                "damaged": quantity_map,
            }
        operation["requestBody"] = {
            "required": False,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": properties,
                        "additionalProperties": False,
                    }
                }
            },
        }
    return operation


def build_openapi(version: str = API_VERSION) -> dict[str, Any]:
    """The full OpenAPI document as a plain dict."""
    paths: dict[str, Any] = {}
    for route in ROUTES:
        paths.setdefault(route.path, {})[route.method.lower()] = _operation(route)
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "Linenloop API",
            "version": version,
            "description": (
                "Industrial linen rental and laundry operations. "
                "Authenticate with an API key in the X-API-Key header; "
                "each operation names its required scope."
            ),
        },
        "paths": paths,
        "components": {
            "securitySchemes": {
                "ApiKeyAuth": {
                    "type": "apiKey",
                    "in": "header",
                    "name": "X-API-Key",
                    "description": "Scoped API key (llk_...) issued per user",
                }
            },
            "schemas": {
                "Error": {
                    "type": "object",
                    "properties": {
                        "error": {
                            "type": "object",
                            "properties": {
                                "code": {"type": "string"},
                                "message": {"type": "string"},
                            },
                            "required": ["code", "message"],
                        }
                    },
                    "required": ["error"],
                },
                "PagedList": {
                    "type": "object",
                    "properties": {
                        "data": {"type": "array", "items": {"type": "object"}},
                        "pagination": {
                            "type": "object",
                            "properties": {
                                "limit": {"type": "integer"},
                                "offset": {"type": "integer"},
                                "total": {"type": "integer"},
                                "next_offset": {"type": ["integer", "null"]},
                                "prev_offset": {"type": ["integer", "null"]},
                            },
                            "required": [
                                "limit",
                                "offset",
                                "total",
                                "next_offset",
                                "prev_offset",
                            ],
                        },
                    },
                    "required": ["data", "pagination"],
                },
            },
        },
    }


def write_openapi(path: str | Path, version: str = API_VERSION) -> dict[str, Any]:
    """Write the document as JSON; returns what was written."""
    document = build_openapi(version)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {"path": str(target), "version": version, "paths": len(document["paths"])}


def openapi_drift(document: dict[str, Any] | None = None) -> list[str]:
    """Disagreements between a document and the route table.

    With no document, checks the freshly generated one (which must
    always pass -- a failure there means the generator broke). Each
    problem names the path and method so the fix is obvious.
    """
    doc = document if document is not None else build_openapi()
    documented = doc.get("paths")
    if not isinstance(documented, dict):
        return ["document has no paths object"]
    problems: list[str] = []
    expected: dict[str, set[str]] = {}
    for route in ROUTES:
        expected.setdefault(route.path, set()).add(route.method.lower())
    for path in sorted(set(expected) | set(documented)):
        if path not in documented:
            problems.append(f"missing path in document: {path}")
            continue
        if path not in expected:
            problems.append(f"documented path not in route table: {path}")
            continue
        operations = documented[path]
        methods = set(operations) if isinstance(operations, dict) else set()
        for method in sorted(expected[path] - methods):
            problems.append(f"missing operation in document: {method.upper()} {path}")
        for method in sorted(methods - expected[path]):
            problems.append(f"documented operation not in route table: {method.upper()} {path}")
        if isinstance(operations, dict):
            for route in ROUTES:
                if route.path != path or route.method.lower() not in operations:
                    continue
                operation = operations[route.method.lower()]
                scope = operation.get("x-required-scope", "") if isinstance(operation, dict) else ""
                if scope != route.scope:
                    problems.append(
                        f"scope drift on {route.method} {path}:"
                        f" document says {scope or 'public'}, table says {route.scope or 'public'}"
                    )
    return problems

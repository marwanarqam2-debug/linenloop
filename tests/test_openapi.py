"""OpenAPI generation, drift detection, and the HTTP translation layer."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from conftest import ACTOR
from linenloop import api_keys, api_routes, api_server, openapi, users
from linenloop.customers import add_customer
from linenloop.db import Database


def test_document_shape_and_security() -> None:
    document = openapi.build_openapi()
    assert document["openapi"] == "3.1.0"
    assert document["info"]["version"] == "0.16.0"
    assert document["info"]["title"] == "Linenloop API"
    scheme = document["components"]["securitySchemes"]["ApiKeyAuth"]
    assert scheme["type"] == "apiKey"
    assert scheme["in"] == "header"
    assert scheme["name"] == "X-API-Key"
    assert "Error" in document["components"]["schemas"]
    assert "PagedList" in document["components"]["schemas"]
    health = document["paths"]["/health"]["get"]
    assert health["security"] == []
    customers = document["paths"]["/customers"]["get"]
    assert customers["security"] == [{"ApiKeyAuth": []}]
    assert customers["x-required-scope"] == "customers.read"
    parameter_names = [parameter["name"] for parameter in customers["parameters"]]
    assert parameter_names == ["limit", "offset"]
    one = document["paths"]["/customers/{code}"]["get"]
    assert one["parameters"][0]["name"] == "code"
    assert one["parameters"][0]["in"] == "path"
    complete = document["paths"]["/deliveries/{code}/complete"]["post"]
    schema = complete["requestBody"]["content"]["application/json"]["schema"]
    assert sorted(schema["properties"]) == ["collected", "damaged", "delivered"]
    assert schema["additionalProperties"] is False
    for path_item in document["paths"].values():
        for operation in path_item.values():
            assert set(operation["responses"]) == {
                "200",
                "400",
                "401",
                "403",
                "404",
                "405",
                "409",
                "429",
            }


def test_every_route_is_documented_exactly_once() -> None:
    document = openapi.build_openapi()
    documented = {
        (method.upper(), path) for path, item in document["paths"].items() for method in item
    }
    expected = {(route.method, route.path) for route in api_routes.ROUTES}
    assert documented == expected
    assert openapi.openapi_drift() == []
    assert openapi.openapi_drift(document) == []


def test_drift_names_missing_extra_and_scope_changes() -> None:
    document = openapi.build_openapi()
    broken = copy.deepcopy(document)
    del broken["paths"]["/invoices"]
    broken["paths"]["/secret"] = {"get": {}}
    del broken["paths"]["/customers"]["get"]
    broken["paths"]["/items"]["delete"] = {}
    broken["paths"]["/contracts"]["get"]["x-required-scope"] = "admin.users"
    problems = openapi.openapi_drift(broken)
    assert "missing path in document: /invoices" in problems
    assert "documented path not in route table: /secret" in problems
    assert "missing operation in document: GET /customers" in problems
    assert "documented operation not in route table: DELETE /items" in problems
    assert any(problem.startswith("scope drift on GET /contracts") for problem in problems)
    assert openapi.openapi_drift({}) == ["document has no paths object"]


def test_write_openapi_round_trips(tmp_path: Path) -> None:
    target = tmp_path / "docs" / "openapi.json"
    result = openapi.write_openapi(target)
    assert result["path"] == str(target)
    assert result["version"] == "0.16.0"
    assert result["paths"] == len({route.path for route in api_routes.ROUTES})
    loaded = json.loads(target.read_text(encoding="utf-8"))
    assert openapi.openapi_drift(loaded) == []


def test_handle_request_translation(db: Database) -> None:
    users.create_user(db, ACTOR, "ada", "Ada")
    issued = api_keys.issue_api_key(db, ACTOR, "KEY-1", "ada", "Test", "read")
    add_customer(db, ACTOR, "HTL-01", "Harbour", "hotel")
    status, headers, body = api_server.handle_request(
        db,
        "GET",
        "/customers?limit=10",
        {"X-Api-Key": str(issued["plaintext"]), "X-Request-Id": "req-123"},
        b"",
    )
    assert status == 200
    assert headers["X-Request-Id"] == "req-123"
    assert headers["Content-Type"] == "application/json"
    payload = json.loads(body)
    assert payload["data"][0]["code"] == "HTL-01"
    assert payload["pagination"]["total"] == 1


def test_handle_request_refuses_bad_bodies(db: Database) -> None:
    status, headers, body = api_server.handle_request(
        db, "POST", "/deliveries/D-1/pick", {"Content-Type": "text/plain"}, b"hello"
    )
    assert status == 415
    assert json.loads(body)["error"]["code"] == "unsupported_media_type"
    assert headers["X-Request-Id"]  # generated when not supplied
    status, _, body = api_server.handle_request(
        db, "POST", "/deliveries/D-1/pick", {"Content-Type": "application/json"}, b"{nope"
    )
    assert status == 400
    status, _, _ = api_server.handle_request(
        db, "POST", "/deliveries/D-1/pick", {"Content-Type": "application/json"}, b"[1,2]"
    )
    assert status == 400
    oversized = b"x" * (api_server.MAX_BODY_BYTES + 1)
    status, _, body = api_server.handle_request(
        db, "POST", "/deliveries/D-1/pick", {"Content-Type": "application/json"}, oversized
    )
    assert status == 413
    assert json.loads(body)["error"]["code"] == "payload_too_large"


def test_server_binds_ephemeral_port_and_shuts_down(tmp_path: Path) -> None:
    server = api_server.make_server(tmp_path / "api.db", "127.0.0.1", 0)
    try:
        host, port = server.server_address[:2]
        assert host == "127.0.0.1"
        assert port > 0
    finally:
        # shutdown() waits for serve_forever; with none running, close
        # the socket directly -- the graceful path is serve()'s.
        server.server_close()

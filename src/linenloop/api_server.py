"""Stdlib HTTP adapter over :mod:`linenloop.api_dispatch`.

Deliberately thin: translate bytes to a dispatch call and back.
Everything with rules -- auth, scopes, pagination, envelopes -- is
in dispatch and tested there; ``handle_request`` is the translation
layer as a pure-ish function so it too is testable without sockets.
Each request opens its own database connection (SQLite connections
are not shared across the threading server's threads) and migrates,
which is a no-op once current. Bodies are capped, JSON content type
is required when a body is present, and every response carries a
request id (echoed when the caller supplies one).
"""

from __future__ import annotations

import json
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from linenloop.api_dispatch import dispatch
from linenloop.db import Database

MAX_BODY_BYTES = 65536
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765


def _json_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True).encode("utf-8")


def _error_body(code: str, message: str) -> dict[str, Any]:
    return {"error": {"code": code, "message": message}}


def handle_request(
    db: Database,
    method: str,
    raw_path: str,
    headers: dict[str, str],
    body: bytes,
) -> tuple[int, dict[str, str], bytes]:
    """Translate one HTTP request to dispatch and back.

    Returns (status, response headers, response body bytes). Header
    lookup is case-insensitive, as HTTP requires.
    """
    lowered = {name.lower(): value for name, value in headers.items()}
    request_id = lowered.get("x-request-id", "").strip() or uuid.uuid4().hex
    response_headers = {"Content-Type": "application/json", "X-Request-Id": request_id}
    if len(body) > MAX_BODY_BYTES:
        payload = _error_body("payload_too_large", f"body exceeds {MAX_BODY_BYTES} bytes")
        return 413, response_headers, _json_bytes(payload)
    parsed_body: dict[str, Any] | None = None
    if body:
        content_type = lowered.get("content-type", "").split(";")[0].strip().lower()
        if content_type != "application/json":
            payload = _error_body("unsupported_media_type", "request body must be application/json")
            return 415, response_headers, _json_bytes(payload)
        try:
            decoded = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return (
                400,
                response_headers,
                _json_bytes(_error_body("validation", "request body is not valid JSON")),
            )
        if not isinstance(decoded, dict):
            return (
                400,
                response_headers,
                _json_bytes(_error_body("validation", "request body must be a JSON object")),
            )
        parsed_body = decoded
    split = urlsplit(raw_path)
    query = dict(parse_qsl(split.query, keep_blank_values=True))
    status, payload = dispatch(
        db,
        method,
        split.path,
        query=query,
        body=parsed_body,
        api_key=lowered.get("x-api-key"),
    )
    return status, response_headers, _json_bytes(payload)


def make_handler(db_path: str | Path) -> type[BaseHTTPRequestHandler]:
    """A request-handler class bound to one database path."""

    class LinenloopHandler(BaseHTTPRequestHandler):
        server_version = "Linenloop/0.16.0"
        protocol_version = "HTTP/1.1"

        def _handle(self, method: str) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            # Read at most one byte past the cap: enough for
            # handle_request to refuse, without buffering a flood.
            body = self.rfile.read(min(length, MAX_BODY_BYTES + 1)) if length else b""
            headers = {name: value for name, value in self.headers.items()}
            db = Database(db_path)
            try:
                db.migrate()
                status, response_headers, payload = handle_request(
                    db, method, self.path, headers, body
                )
            finally:
                db.close()
            self.send_response(status)
            for name, value in response_headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            self._handle("GET")

        def do_POST(self) -> None:
            self._handle("POST")

        def do_PUT(self) -> None:
            self._handle("PUT")

        def do_PATCH(self) -> None:
            self._handle("PATCH")

        def do_DELETE(self) -> None:
            self._handle("DELETE")

        def log_message(self, format: str, *args: Any) -> None:
            # Access logging belongs to the operator's reverse proxy;
            # stderr noise per request helps nobody here.
            return

    return LinenloopHandler


def make_server(
    db_path: str | Path, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT
) -> ThreadingHTTPServer:
    """A bound-but-not-serving server (tests use port 0, then shut down)."""
    return ThreadingHTTPServer((host, port), make_handler(db_path))


def serve(db_path: str | Path, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    """Serve until interrupted; the CLI ``api serve`` leaf calls this."""
    server = make_server(db_path, host, port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        shutdown_server(server)


def shutdown_server(server: ThreadingHTTPServer) -> None:
    """Graceful stop: finish in-flight requests, then close the socket."""
    server.shutdown()
    server.server_close()

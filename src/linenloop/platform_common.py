"""Shared platform plumbing: bounded files, JSON, versions, redaction.

The platform surface is where operator-supplied *files* enter the
system -- plugin manifests, connector definitions and source data,
configuration documents -- so the rules for reading them live here
once: a size bound checked before parsing, duplicate JSON keys
refused instead of silently keeping the last, and path confinement
to a declared base directory so ``../`` cannot walk out of the
import folder an operator pointed the CLI at. Nothing in this
module (or the platform round) evaluates supplied text as code;
documents are data, validated against closed catalogues elsewhere.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from linenloop.errors import EnvironmentError_, ValidationError

MAX_DOCUMENT_BYTES = 256 * 1024
MAX_SOURCE_BYTES = 2 * 1024 * 1024
MAX_JSON_DEPTH = 12
REDACTED = "[redacted]"

_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# Keys whose values are credential material wherever they appear.
_SECRET_KEY_RE = re.compile(
    r"(secret|password|passwd|token|api[_-]?key|authorization|cookie"
    r"|private|credential|signing|session)",
    re.IGNORECASE,
)
# Keys whose values identify a person or a place they can be found.
_PII_KEY_RE = re.compile(
    r"(email|phone|address|contact|recipient|latitude|longitude)", re.IGNORECASE
)
_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_BEARER_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}")
_ASSIGNMENT_RE = re.compile(r"(?i)\b(secret|password|token|api[_-]?key)\s*[:=]\s*\S+")
# Long opaque runs (hashes, keys) embedded in free text.
_OPAQUE_RE = re.compile(r"\b[A-Za-z0-9+/=_-]{40,}\b")
_PHONE_RE = re.compile(r"\+\d[\d\s()-]{7,}\d")


def canonical_json(document: Any) -> str:
    """The one serialisation hashes and stored documents agree on."""
    return json.dumps(document, sort_keys=True, separators=(",", ":"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def document_sha256(document: Any) -> str:
    return sha256_text(canonical_json(document))


def refuse_control_characters(value: str, field: str) -> str:
    """Text fields carry no terminal escapes into logs or listings."""
    if _CONTROL_RE.search(value):
        raise ValidationError(f"{field} must not contain control characters")
    return value


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    document: dict[str, Any] = {}
    for key, value in pairs:
        if key in document:
            # json.loads would keep the last value; a manifest that
            # names a capability twice is ambiguous, not last-wins.
            raise ValidationError(f"duplicate JSON key: {key!r}")
        document[key] = value
    return document


def _check_depth(value: Any, depth: int = 0) -> None:
    if depth > MAX_JSON_DEPTH:
        raise ValidationError(f"JSON document nests deeper than {MAX_JSON_DEPTH} levels")
    if isinstance(value, dict):
        for item in value.values():
            _check_depth(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _check_depth(item, depth + 1)


def parse_json(text: str, field: str, max_bytes: int = MAX_DOCUMENT_BYTES) -> Any:
    """Parse bounded JSON, refusing duplicates and deep nesting."""
    if len(text.encode("utf-8")) > max_bytes:
        raise ValidationError(f"{field} is larger than {max_bytes} bytes")
    try:
        parsed = json.loads(text, object_pairs_hook=_no_duplicate_keys)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"{field} is not valid JSON: {exc.msg}") from None
    _check_depth(parsed)
    return parsed


def parse_json_object(text: str, field: str, max_bytes: int = MAX_DOCUMENT_BYTES) -> dict[str, Any]:
    parsed = parse_json(text, field, max_bytes)
    if not isinstance(parsed, dict):
        raise ValidationError(f"{field} must be a JSON object")
    return parsed


def check_keys(document: dict[str, Any], allowed: tuple[str, ...], field: str) -> None:
    """Refuse unknown keys: a typo'd key is a silently dropped rule."""
    unknown = sorted(set(document) - set(allowed))
    if unknown:
        raise ValidationError(
            f"{field} has unknown key(s) {unknown}; allowed: {', '.join(allowed)}"
        )


def confined_path(path: str | Path, base_dir: str | Path | None, field: str) -> Path:
    """Resolve ``path`` and, when a base is declared, keep it inside.

    Resolution happens before the containment check so symlinks and
    ``..`` segments cannot smuggle a path out of the base; the base
    itself must exist, because a typo'd base that silently matched
    nothing would read as "file not found" forever.
    """
    raw = str(path)
    if "\x00" in raw or not raw.strip():
        raise ValidationError(f"{field} path must not be blank")
    candidate = Path(raw)
    if base_dir is None:
        return candidate
    base = Path(base_dir).resolve()
    if not base.is_dir():
        raise EnvironmentError_(f"{field} base directory does not exist: {base_dir}")
    resolved = (candidate if candidate.is_absolute() else base / candidate).resolve()
    if resolved != base and base not in resolved.parents:
        raise ValidationError(f"{field} path escapes its base directory: {path}")
    return resolved


def read_bounded_text(
    path: str | Path,
    field: str,
    base_dir: str | Path | None = None,
    max_bytes: int = MAX_DOCUMENT_BYTES,
) -> str:
    """Read a UTF-8 file under a size bound, checked before reading."""
    target = confined_path(path, base_dir, field)
    try:
        size = target.stat().st_size
    except OSError as exc:
        raise EnvironmentError_(f"cannot read {field} file {path}: {exc}") from exc
    if not target.is_file():
        raise EnvironmentError_(f"{field} path is not a file: {path}")
    if size > max_bytes:
        raise ValidationError(f"{field} file is larger than {max_bytes} bytes: {path}")
    try:
        return target.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise EnvironmentError_(f"cannot read {field} file {path}: {exc}") from exc


def write_bounded_text(
    path: str | Path,
    text: str,
    field: str,
    base_dir: str | Path | None = None,
    force: bool = False,
) -> Path:
    """Write a document 0600, refusing to clobber without ``force``.

    Platform documents (config exports, diagnostics bundles) can
    carry pricing and operational detail, so they get the same
    permissions as the database file, and an existing file is an
    operator decision, not an accident to overwrite.
    """
    target = confined_path(path, base_dir, field)
    if target.exists() and not force:
        raise ValidationError(f"{field} file already exists (pass --force): {path}")
    if not target.parent.is_dir():
        raise EnvironmentError_(f"{field} directory does not exist: {target.parent}")
    try:
        target.write_text(text, encoding="utf-8")
        target.chmod(0o600)
    except OSError as exc:
        raise EnvironmentError_(f"cannot write {field} file {path}: {exc}") from exc
    return target


def parse_version(value: str, field: str = "version") -> tuple[int, int, int]:
    """A strict ``MAJOR.MINOR.PATCH`` version; no pre-release suffixes."""
    match = _VERSION_RE.match(value.strip())
    if not match:
        raise ValidationError(f"{field} must look like MAJOR.MINOR.PATCH: {value!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def version_satisfies(version: str, requirement: str, field: str = "requires") -> bool:
    """Check ``version`` against comma-separated comparators.

    Supported comparators are ``>=``, ``<=``, ``>``, ``<`` and ``==``
    over strict versions. Anything else (``~=``, ranges with ``||``,
    wildcards) is refused rather than half-understood: a manifest
    whose compatibility claim cannot be read exactly must not be
    treated as compatible.
    """
    actual = parse_version(version, "current version")
    clauses = [part.strip() for part in requirement.split(",") if part.strip()]
    if not clauses or len(clauses) > 4:
        raise ValidationError(f"{field} must name 1 to 4 comparators: {requirement!r}")
    for clause in clauses:
        matched = False
        for operator in (">=", "<=", "==", ">", "<"):
            if clause.startswith(operator):
                wanted = parse_version(clause[len(operator) :].strip(), field)
                matched = {
                    ">=": actual >= wanted,
                    "<=": actual <= wanted,
                    "==": actual == wanted,
                    ">": actual > wanted,
                    "<": actual < wanted,
                }[operator]
                break
        else:
            raise ValidationError(f"{field} comparator is not supported: {clause!r}")
        if not matched:
            return False
    return True


def redact_text(text: str) -> tuple[str, int]:
    """Scrub credential- and person-shaped substrings from free text.

    Returns the scrubbed text and how many substitutions were made,
    so a bundle can report that redaction happened (and how much)
    without reporting what was removed.
    """
    count = 0
    for pattern in (_BEARER_RE, _ASSIGNMENT_RE, _EMAIL_RE, _PHONE_RE, _OPAQUE_RE):
        text, made = pattern.subn(REDACTED, text)
        count += made
    return text, count


def redact_document(value: Any, key: str = "") -> tuple[Any, int]:
    """Recursively redact a JSON-shaped document by key and by shape.

    Key-based redaction runs first (a field *named* ``api_key`` is
    credential material whatever it contains); surviving strings are
    then scrubbed for credential/PII shapes embedded in free text.
    Numbers and booleans pass through: counts are the point of a
    diagnostics bundle, and a bare number identifies nobody.
    """
    if key and (_SECRET_KEY_RE.search(key) or _PII_KEY_RE.search(key)):
        return REDACTED, 1
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        total = 0
        for name, item in value.items():
            cleaned[name], made = redact_document(item, str(name))
            total += made
        return cleaned, total
    if isinstance(value, list):
        items: list[Any] = []
        total = 0
        for item in value:
            scrubbed, made = redact_document(item)
            items.append(scrubbed)
            total += made
        return items, total
    if isinstance(value, str):
        return redact_text(value)
    return value, 0

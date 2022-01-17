"""Typed errors with stable codes.

Every failure a user can cause is a :class:`LinenloopError` carrying a stable
machine-readable ``code`` and the process exit status the CLI must return.
The exit-code contract is applied uniformly by every command handler:

* ``0`` -- the command answered the question or completed the work;
* ``1`` -- a negative or partial answer (for example a report that found
  shortages, or an import where some rows failed);
* ``2`` -- unusable input or environment (bad values, missing references,
  a database that cannot be opened).
"""

from __future__ import annotations


class LinenloopError(Exception):
    """Base class for all expected, user-facing failures."""

    code = "error"
    exit_status = 2

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ValidationError(LinenloopError):
    """A supplied value is malformed or outside its allowed range."""

    code = "validation"


class NotFoundError(LinenloopError):
    """A referenced record does not exist."""

    code = "not_found"


class ConflictError(LinenloopError):
    """The request conflicts with current state (duplicates, illegal moves)."""

    code = "conflict"


class StateError(LinenloopError):
    """A state transition is not allowed from the record's current state."""

    code = "state"


class PartialError(LinenloopError):
    """Work completed partially; the answer is reported, not hidden."""

    code = "partial"
    exit_status = 1


class EnvironmentError_(LinenloopError):
    """The environment cannot support the request (database, files)."""

    code = "environment"

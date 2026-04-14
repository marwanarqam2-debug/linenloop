"""The closed allowlist of coded-entity tables.

Table names cannot be bound parameters, so every shared record
helper that interpolates one checks it against this set first.
The list itself lives in two halves -- core platform and early
verticals in :mod:`linenloop.records_tables_core`, later vertical
rounds in :mod:`linenloop.records_tables_vertical` -- split when
the single literal passed 500 lines. New verticals add their
coded tables to the vertical half (and only there).
"""

from __future__ import annotations

from linenloop.records_tables_core import CORE_CODED_TABLES
from linenloop.records_tables_vertical import VERTICAL_CODED_TABLES

__all__ = ["CODED_TABLES", "CORE_CODED_TABLES", "VERTICAL_CODED_TABLES"]

CODED_TABLES = CORE_CODED_TABLES | VERTICAL_CODED_TABLES

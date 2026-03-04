"""Shared plumbing for the leisure & sport round.

Stadiums, gyms and spas buy linen by the event, the member and
the treatment, so this round's quantities are people (capacity,
attendance, members), pieces (towels issued, returned, lost),
minutes (turnaround) and integer USD cents; ratios are basis
points. Floats and bools are refused at the boundary, exactly as
elsewhere, and every division that reaches storage goes through
the exact helpers re-exported here -- a demand forecast, a loss
rate and a charge split are recomputed identically on any
machine. Holder and member references are coded strings validated
here; no personal data is held. Splits that must sum to a total
(a charge pool across venues) use largest-remainder
apportionment via :func:`linenloop.tenders_common.allocate_exact`,
so no cent and no basis point is created or lost. Segregation of
duties is one helper: whoever drafted a charge run or a peak
plan is never who finalises or approves it.
"""

from __future__ import annotations

from datetime import datetime

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, bps_share, ceil_div, ratio_bps, round_div
from linenloop.records import (
    child_inserter,
    require_second_person,
    stamp,
)
from linenloop.tenders_common import allocate_exact, parse_pairs
from linenloop.validation import bps_checker, cents_checker, count_checker

__all__ = [
    "BPS_WHOLE",
    "CHILD_TABLES",
    "allocate_exact",
    "bps_share",
    "ceil_div",
    "insert_child_row",
    "moment",
    "parse_pairs",
    "ratio_bps",
    "reference_code",
    "require_bps",
    "require_cents",
    "require_count",
    "require_second_person",
    "round_div",
    "stamp",
]

CHILD_TABLES = frozenset(
    {
        "leisure_venue_zones",
        "leisure_exchange_points",
        "leisure_charge_lines",
        "leisure_pass_admissions",
        "leisure_peak_days",
    }
)
MAX_CENTS = 10**12

require_cents = cents_checker(MAX_CENTS, 0)
# People and pieces: a stadium crowd or a day's towels fits well
# inside a million; the cap keeps products inside int64.
require_count = count_checker(0, 1_000_000)
require_bps = bps_checker(BPS_WHOLE)


def reference_code(value: str, field: str) -> str:
    """An external reference (member, holder, zone) as a coded string."""
    return v.require_code(value, field)


def moment(value: str, field: str) -> tuple[datetime, str]:
    """A validated operator moment and its stored text form."""
    parsed = v.naive_utc(v.parse_moment(value, field))
    return parsed, v.moment_text(parsed)


insert_child_row = child_inserter(CHILD_TABLES)

"""Shared plumbing for the clinic round (healthcare II).

The hospital round covered wards and theatres; this one covers the
places linen actually cycles fastest outside a hospital: dental and
veterinary practices (chair and surgery linen, sterile packs for
minor operations, uniform programmes), ambulance services (crew
uniforms, blanket exchange at hospital doors, vehicle stock pars,
decontamination after infectious transports) and care-at-home
agencies (carer uniforms, client home linen packs, visit-linked
exchanges). One site table carries all three because the ledger
underneath -- programmes, pars, exchanges, quarantine, charges --
is the same; closed compatibility matrices keep a dental chair
from acquiring a vehicle par or a care round from exchanging
blankets at a hospital.

Money is integer USD cents, ratios are basis points, and splits
that must sum to a total use largest-remainder apportionment via
:func:`linenloop.tenders_common.allocate_exact`. Patient, client,
visit and wearer references are synthetic codes only -- an
uppercase prefix and a number, never a name -- enforced here so
no operator can type a real person into the ledger.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, bps_share, ratio_bps, round_div
from linenloop.errors import ValidationError
from linenloop.records import child_inserter, stamp
from linenloop.tenders_common import allocate_exact
from linenloop.validation import bps_checker, cents_checker, count_checker

__all__ = [
    "BPS_WHOLE",
    "CHILD_TABLES",
    "EXCHANGE_KINDS",
    "ITEMS_BY_PROGRAMME",
    "ITEM_KINDS",
    "PACK_KINDS_BY_SITE",
    "PROGRAMME_KINDS_BY_SITE",
    "SITE_KINDS",
    "UNIT_KINDS_BY_SITE",
    "WEARER_ROLES_BY_SITE",
    "allocate_exact",
    "bps_share",
    "insert_child_row",
    "moment_after_hours",
    "optional_synthetic_code",
    "parse_exchange_lines",
    "parse_moment_text",
    "ratio_bps",
    "require_bps",
    "require_cents",
    "require_count",
    "round_div",
    "stamp",
    "synthetic_code",
]

CHILD_TABLES = frozenset(
    {
        "clinic_par_lines",
        "clinic_exchange_lines",
        "clinic_charge_lines",
        "clinic_compliance_findings",
    }
)
MAX_CENTS = 10**12
SITE_KINDS = ("dental", "vet", "ambulance", "care_home")
UNIT_KINDS_BY_SITE: dict[str, tuple[str, ...]] = {
    "dental": ("chair", "surgery", "store"),
    "vet": ("surgery", "consult_room", "kennel", "store"),
    "ambulance": ("vehicle", "station_store"),
    "care_home": ("client_home", "carer_round", "store"),
}
PROGRAMME_KINDS_BY_SITE: dict[str, tuple[str, ...]] = {
    "dental": ("chair_linen", "sterile_packs", "uniforms"),
    "vet": ("surgery_linen", "sterile_packs", "uniforms"),
    "ambulance": ("vehicle_stock", "blanket_exchange", "sterile_packs", "uniforms"),
    "care_home": ("home_packs", "sterile_packs", "uniforms"),
}
ITEM_KINDS = (
    "towel",
    "sheet",
    "blanket",
    "pillowcase",
    "gown",
    "drape",
    "apron",
    "uniform_set",
    "scrub_set",
    "sterile_pack",
)
ITEMS_BY_PROGRAMME: dict[str, tuple[str, ...]] = {
    "chair_linen": ("towel", "drape", "gown", "apron", "sheet"),
    "surgery_linen": ("drape", "gown", "towel", "sheet", "sterile_pack"),
    "sterile_packs": ("sterile_pack", "drape", "gown"),
    "uniforms": ("uniform_set", "scrub_set", "apron"),
    "vehicle_stock": ("blanket", "sheet", "towel", "pillowcase", "gown"),
    "blanket_exchange": ("blanket", "sheet", "pillowcase"),
    "home_packs": ("sheet", "towel", "pillowcase", "blanket", "gown"),
}
EXCHANGE_KINDS = ("delivery", "collection", "exchange", "hospital_exchange", "visit_exchange")
PACK_KINDS_BY_SITE: dict[str, tuple[str, ...]] = {
    "dental": ("dental_surgery", "minor_ops"),
    "vet": ("vet_surgery", "minor_ops"),
    "ambulance": ("trauma", "minor_ops"),
    "care_home": ("wound_care", "minor_ops"),
}
WEARER_ROLES_BY_SITE: dict[str, tuple[str, ...]] = {
    "dental": ("dentist", "hygienist", "nurse", "reception"),
    "vet": ("vet", "vet_nurse", "kennel_hand", "reception"),
    "ambulance": ("paramedic", "technician", "dispatcher"),
    "care_home": ("carer", "coordinator", "nurse"),
}
_SYNTHETIC_RE = re.compile(r"^[A-Z]{2,12}-[0-9]{1,10}$")

require_cents = cents_checker(MAX_CENTS, 0)
require_count = count_checker()
require_bps = bps_checker(BPS_WHOLE)
insert_child_row = child_inserter(CHILD_TABLES)


def synthetic_code(value: str, field: str) -> str:
    """A synthetic reference: ``PREFIX-123``, never a person's name."""
    cleaned = value.strip()
    if not _SYNTHETIC_RE.match(cleaned):
        raise ValidationError(
            f"{field} must be a synthetic code like SYN-001 "
            f"(uppercase prefix, hyphen, number): {value!r}"
        )
    return cleaned


def optional_synthetic_code(value: str, field: str) -> str:
    """A synthetic reference that may be left blank, never free text."""
    if not value.strip():
        return ""
    return synthetic_code(value, field)


def parse_moment_text(value: str, field: str) -> tuple[datetime, str]:
    """An explicit operator moment and its stored ISO-minute form."""
    moment = v.parse_moment(value, field)
    return moment, v.moment_text(moment)


def moment_after_hours(moment: datetime, hours: int) -> str:
    """Stored form of ``moment`` shifted by whole hours (decon due)."""
    return v.moment_text(moment + timedelta(hours=hours))


def parse_exchange_lines(text: str) -> list[tuple[str, int, int, int]]:
    """Parse ``item=delivered:collected:flagged,...`` exchange lines.

    Flagged pieces are the infection-flagged subset of the collected
    return, so ``flagged <= collected`` per line; duplicates and an
    all-zero exchange fail loudly rather than ledgering nothing.
    """
    lines: list[tuple[str, int, int, int]] = []
    seen: set[str] = set()
    for part in text.split(","):
        token = part.strip()
        if not token:
            raise ValidationError(f"exchange lines have an empty entry: {text!r}")
        item, separator, quantities = token.partition("=")
        item = v.require_choice(item.strip(), ITEM_KINDS, "item kind")
        if not separator:
            raise ValidationError(f"exchange lines look like item=del:col:flag: {part!r}")
        if item in seen:
            raise ValidationError(f"exchange lines name item {item} twice")
        seen.add(item)
        fields = quantities.split(":")
        if len(fields) != 3:
            raise ValidationError(f"exchange lines look like item=del:col:flag: {part!r}")
        numbers: list[int] = []
        for raw in fields:
            try:
                numbers.append(int(raw.strip()))
            except ValueError:
                raise ValidationError(f"exchange line quantity is not a number: {part!r}") from None
        delivered, collected, flagged = numbers
        require_count(delivered, f"delivered {item}")
        require_count(collected, f"collected {item}")
        require_count(flagged, f"flagged {item}")
        if flagged > collected:
            raise ValidationError(
                f"flagged {item} ({flagged}) cannot exceed collected ({collected})"
            )
        lines.append((item, delivered, collected, flagged))
    if not lines or all(d + c == 0 for _, d, c, _ in lines):
        raise ValidationError("an exchange must move at least one piece")
    return lines

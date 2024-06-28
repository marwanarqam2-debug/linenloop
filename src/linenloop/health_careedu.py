"""Doctor checks for care & education.

Failures are broken invariants the domain enforces on write: charge
splits that do not sum, credit balances below zero, overlapping
calendar periods, infectious collections not double-bagged, handovers
returning more pieces than were collected, occupied lockers with no
live drop. Warnings are states an operator should clear: overdue
collections, lost property past retention, houses over capacity.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "careedu_charges",
        "careedu_charge_splits",
        "SELECT COUNT(*) AS n FROM careedu_charges"
        " WHERE person_cents + institution_cents != amount_cents OR amount_cents <= 0",
        "every charge split sums to its amount",
        "{n} charge(s) whose split does not sum to the amount",
    ),
    fail(
        "careedu_credit_ledger",
        "careedu_credit_negative",
        "SELECT COUNT(*) AS n FROM (SELECT subscription_id, SUM(credits) AS bal"
        " FROM careedu_credit_ledger GROUP BY subscription_id HAVING bal < 0)",
        "no subscription credit balance is negative",
        "{n} subscription(s) with a negative credit balance",
    ),
    fail(
        "careedu_terms",
        "careedu_term_overlaps",
        "SELECT COUNT(*) AS n FROM careedu_terms a JOIN careedu_terms b"
        " ON b.institution_id = a.institution_id AND b.id > a.id"
        " AND a.starts_on <= b.ends_on AND b.starts_on <= a.ends_on",
        "calendar periods never overlap at an institution",
        "{n} overlapping calendar period pair(s)",
    ),
    fail(
        "careedu_collections",
        "careedu_infectious_double_bagged",
        "SELECT COUNT(*) AS n FROM careedu_collections"
        " WHERE segregation = 'infectious' AND double_bagged = 0"
        " AND status <> 'cancelled'",
        "infectious collections are double-bagged",
        "{n} infectious collection(s) not double-bagged",
    ),
    fail(
        "careedu_handovers",
        "careedu_handover_pieces",
        "SELECT COUNT(*) AS n FROM careedu_collections c WHERE"
        " COALESCE((SELECT SUM(pieces_returned) FROM careedu_handovers h"
        " WHERE h.collection_id = c.id AND h.status = 'completed'), 0) > c.pieces",
        "handovers never return more pieces than were collected",
        "{n} collection(s) with more pieces returned than collected",
    ),
    fail(
        "careedu_garments",
        "careedu_garment_labels",
        "SELECT COUNT(*) AS n FROM (SELECT label_code FROM careedu_garments"
        " GROUP BY label_code HAVING COUNT(*) > 1)",
        "garment label codes are unique",
        "{n} label code(s) naming more than one garment",
    ),
    fail(
        "careedu_lockers",
        "careedu_locker_occupancy",
        "SELECT COUNT(*) AS n FROM careedu_lockers l WHERE"
        " (l.status = 'occupied' AND NOT EXISTS (SELECT 1 FROM careedu_drops d"
        " WHERE d.locker_id = l.id AND d.status IN ('dropped', 'in_laundry', 'ready')))"
        " OR (l.status = 'available' AND EXISTS (SELECT 1 FROM careedu_drops d"
        " WHERE d.locker_id = l.id AND d.status IN ('dropped', 'in_laundry', 'ready')))",
        "locker occupancy matches live drops",
        "{n} locker(s) whose occupancy disagrees with live drops",
    ),
    fail(
        "careedu_drops",
        "careedu_drop_hashes",
        "SELECT COUNT(*) AS n FROM careedu_drops WHERE length(pickup_code_hash) != 64",
        "locker pickup codes are stored only as hashes",
        "{n} drop(s) storing something other than a pickup hash",
    ),
    fail(
        "careedu_people",
        "careedu_person_splits",
        "SELECT COUNT(*) AS n FROM careedu_people WHERE"
        " (billing_mode = 'institution' AND split_bps != 0)"
        " OR (billing_mode = 'self' AND split_bps != 10000)"
        " OR (billing_mode = 'split' AND split_bps IN (0, 10000))",
        "billing mode and split basis points agree",
        "{n} person(s) whose billing mode and split disagree",
    ),
    fail(
        "careedu_lost_property",
        "careedu_lost_retention",
        "SELECT COUNT(*) AS n FROM careedu_lost_property"
        " WHERE status IN ('disposed', 'donated')"
        " AND (disposed_on IS NULL OR disposed_on < retention_until)",
        "lost property is never disposed of before retention runs out",
        "{n} lost-property item(s) disposed of early",
    ),
    fail(
        "careedu_subscriptions",
        "careedu_subscription_single_live",
        "SELECT COUNT(*) AS n FROM (SELECT person_id FROM careedu_subscriptions"
        " WHERE status IN ('active', 'paused') GROUP BY person_id HAVING COUNT(*) > 1)",
        "at most one live subscription per person",
        "{n} person(s) holding multiple live subscriptions",
    ),
    warn(
        "careedu_collections",
        "careedu_collections_overdue",
        "SELECT COUNT(*) AS n FROM careedu_collections"
        " WHERE status NOT IN ('returned', 'cancelled')"
        " AND due_on < date('now')",
        "no open collections past their due date",
        "{n} open collection(s) past their due date",
    ),
    warn(
        "careedu_lost_property",
        "careedu_lost_retention_due",
        "SELECT COUNT(*) AS n FROM careedu_lost_property"
        " WHERE status = 'held' AND retention_until <= date('now')",
        "no held lost property past its retention date",
        "{n} held lost-property item(s) past retention, awaiting a decision",
    ),
    warn(
        "careedu_houses",
        "careedu_house_over_capacity",
        "SELECT COUNT(*) AS n FROM careedu_houses h WHERE h.status = 'active'"
        " AND (SELECT COUNT(*) FROM careedu_people p WHERE p.house_id = h.id"
        " AND p.status = 'active') > h.capacity_people",
        "no house holds more active people than its capacity",
        "{n} house(s) over stated capacity",
    ),
    warn(
        "careedu_collectors",
        "careedu_collectors_expired_active",
        "SELECT COUNT(*) AS n FROM careedu_collectors"
        " WHERE status = 'active' AND valid_to < date('now')",
        "no active collector authorisations past their validity",
        "{n} collector authorisation(s) expired but still marked active",
    ),
)


def careedu_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)

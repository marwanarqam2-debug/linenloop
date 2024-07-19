"""Care & education command group: institutions, people, collections.

People are synthetic codes; safeguarding references are attribution,
not authentication (see docs/care-education.md). Exit 1 is the
negative answer: overdue collections in a list, a collection shown
with pieces outstanding past due. Money arguments are decimal
strings parsed exactly to cents. Leaves are table-driven through
``cli/common.call_handler``; only the branching list stays
hand-written.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    careedu_access,
    careedu_collections,
    careedu_garments,
    careedu_institutions,
    careedu_people,
    careedu_safeguarding,
)
from linenloop.cli import care_education_ops
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT = c.LIMIT_ARG
STATUS = "--status"
call = c.call_handler

_institution_add = call(
    careedu_institutions.add_institution,
    "code",
    "customer",
    "kind",
    "name",
    "safeguarding",
    "retention_days",
    actor=True,
)
_institution_list = call(careedu_institutions.list_institutions, "status", "kind", "limit")
_house_add = call(
    careedu_institutions.add_house,
    "code",
    "institution",
    "kind",
    "name",
    "capacity",
    actor=True,
)
_house_list = call(careedu_institutions.list_houses, "institution", "limit")
_segregation_rule_add = call(
    careedu_institutions.add_segregation_rule,
    "code",
    "institution",
    "segregation",
    "wash_program",
    "max_load_grams",
    "double_bag",
    actor=True,
)
_person_add = call(
    careedu_people.add_person,
    "code",
    "institution",
    "kind",
    "house",
    "room",
    "billing_mode",
    "split_bps",
    "joined_on",
    actor=True,
)
_person_list = call(careedu_people.list_people, "institution", "status", "limit")
_person_show = call(careedu_people.get_person, "code")
_person_status = call(careedu_people.set_person_status, "code", "status", "on", actor=True)
_bag_add = call(
    careedu_garments.add_bag,
    "code",
    "person",
    "kind",
    "segregation",
    "capacity_grams",
    actor=True,
)
_bag_list = call(careedu_garments.list_bags, "person", "status", "limit")
_garment_add = call(
    careedu_garments.add_garment,
    "code",
    "person",
    "bag",
    "item",
    "category",
    "label",
    "replacement",
    actor=True,
    money=(("replacement", "replacement"),),
)
_garment_list = call(careedu_garments.list_garments, "person", "status", "limit")
_collection_add = call(
    careedu_collections.add_collection,
    "code",
    "institution",
    "person",
    "bag",
    "segregation",
    "pieces",
    "weight_grams",
    "double_bagged",
    "collected_on",
    "due_on",
    actor=True,
)
_collection_show = call(careedu_collections.get_collection, "code")
_collection_status = call(
    careedu_collections.set_collection_status, "code", "status", "on", actor=True
)
_collection_item_add = call(
    careedu_collections.add_collection_item,
    "collection",
    "garment",
    "category",
    "quantity",
    "segregation",
    actor=True,
)
_collector_add = call(
    careedu_safeguarding.add_collector,
    "code",
    "institution",
    "person",
    "collector_ref",
    "relationship",
    "valid_from",
    "valid_to",
    actor=True,
)
_collector_list = call(careedu_safeguarding.list_collectors, "institution", "status", "limit")
_collector_revoke = call(careedu_safeguarding.revoke_collector, "code", "on", "reason", actor=True)
_handover_add = call(
    careedu_safeguarding.add_handover,
    "code",
    "collection",
    "collector",
    "witness",
    "pieces",
    "on",
    actor=True,
)
_access_record = call(
    careedu_access.record_access,
    "institution",
    "person",
    "action",
    "reason",
    "on",
    actor=True,
)
_access_list = call(careedu_access.list_access_log, "institution", "person", "limit")


def _collection_list(db: Database, a: Args) -> Result:
    if a.overdue_as_of:
        rows = careedu_collections.overdue_collections(db, a.overdue_as_of, a.limit)
        return rows, 1 if rows else 0
    return careedu_collections.list_collections(db, a.institution, a.status, a.limit), 0


def register(groups: SubParsers) -> None:
    group = c.add_group(groups, "care-education", "care homes, schools and student laundry")
    c.register_table(
        group,
        {
            "institution-add": (
                "register a care home, school, university or student housing",
                _institution_add,
                (
                    req("--code"),
                    req("--customer"),
                    req("--kind"),
                    req("--name"),
                    int_arg("--safeguarding"),
                    int_arg("--retention-days"),
                ),
            ),
            "institution-list": (
                "list institutions",
                _institution_list,
                (STATUS, "--kind", LIMIT),
            ),
            "institution-status": (
                "suspend, reactivate or close an institution",
                c.arg_status_handler(careedu_institutions.set_institution_status),
                ("code", req("--status")),
            ),
            "house-add": (
                "add a boarding house, ward, floor or block",
                _house_add,
                (
                    req("--code"),
                    req("--institution"),
                    req("--kind"),
                    req("--name"),
                    int_arg("--capacity"),
                ),
            ),
            "house-list": (
                "list houses with occupancy",
                _house_list,
                ("--institution", LIMIT),
            ),
            "segregation-rule-add": (
                "state how one segregation stream is washed",
                _segregation_rule_add,
                (
                    req("--code"),
                    req("--institution"),
                    req("--segregation"),
                    req("--wash-program"),
                    int_arg("--max-load-grams"),
                    int_arg("--double-bag"),
                ),
            ),
            "person-add": (
                "register a resident, pupil or student code",
                _person_add,
                (
                    req("--code"),
                    req("--institution"),
                    req("--kind"),
                    dft("--house", ""),
                    dft("--room", ""),
                    req("--billing-mode"),
                    int_arg("--split-bps"),
                    req("--joined-on"),
                ),
            ),
            "person-list": (
                "list people",
                _person_list,
                ("--institution", STATUS, LIMIT),
            ),
            "person-show": (
                "show one person",
                _person_show,
                ("code",),
            ),
            "person-status": (
                "suspend, reactivate or record a person leaving",
                _person_status,
                ("code", req("--status"), req("--on")),
            ),
            "bag-add": (
                "add a personal laundry bag",
                _bag_add,
                (
                    req("--code"),
                    req("--person"),
                    req("--kind"),
                    req("--segregation"),
                    int_arg("--capacity-grams"),
                ),
            ),
            "bag-list": (
                "list bags",
                _bag_list,
                ("--person", STATUS, LIMIT),
            ),
            "garment-add": (
                "register a named, label-coded garment",
                _garment_add,
                (
                    req("--code"),
                    req("--person"),
                    dft("--bag", ""),
                    dft("--item", ""),
                    req("--category"),
                    req("--label"),
                    req("--replacement"),
                ),
            ),
            "garment-list": (
                "list named garments",
                _garment_list,
                ("--person", STATUS, LIMIT),
            ),
            "garment-status": (
                "move a garment through its states",
                c.arg_status_handler(careedu_garments.set_garment_status),
                ("code", req("--status")),
            ),
            "collection-add": (
                "take in one collection under its segregation rule",
                _collection_add,
                (
                    req("--code"),
                    req("--institution"),
                    dft("--person", ""),
                    dft("--bag", ""),
                    req("--segregation"),
                    int_arg("--pieces"),
                    int_arg("--weight-grams"),
                    int_arg("--double-bagged"),
                    req("--collected-on"),
                    req("--due-on"),
                ),
            ),
            "collection-show": (
                "show one collection with pieces outstanding",
                _collection_show,
                ("code",),
            ),
            "collection-list": (
                "list collections; --overdue-as-of exits 1 when any are overdue",
                _collection_list,
                (
                    "--institution",
                    STATUS,
                    "--overdue-as-of",
                    LIMIT,
                ),
            ),
            "collection-status": (
                "move a collection through its states",
                _collection_status,
                ("code", req("--status"), req("--on")),
            ),
            "collection-item-add": (
                "name a garment or category inside a collection",
                _collection_item_add,
                (
                    req("--collection"),
                    dft("--garment", ""),
                    req("--category"),
                    int_arg("--quantity"),
                    req("--segregation"),
                ),
            ),
            "collector-add": (
                "authorise a collector for a person or institution",
                _collector_add,
                (
                    req("--code"),
                    req("--institution"),
                    dft("--person", ""),
                    req("--collector-ref"),
                    req("--relationship"),
                    req("--valid-from"),
                    req("--valid-to"),
                ),
            ),
            "collector-list": (
                "list authorised collectors",
                _collector_list,
                ("--institution", STATUS, LIMIT),
            ),
            "collector-revoke": (
                "revoke a collector authorisation",
                _collector_revoke,
                ("code", req("--on"), req("--reason")),
            ),
            "handover-add": (
                "hand ready property to an authorised collector, witnessed",
                _handover_add,
                (
                    req("--code"),
                    req("--collection"),
                    req("--collector"),
                    dft("--witness", ""),
                    int_arg("--pieces"),
                    req("--on"),
                ),
            ),
            "access-record": (
                "log access to a person's records with a reason",
                _access_record,
                (
                    req("--institution"),
                    dft("--person", ""),
                    req("--action"),
                    req("--reason"),
                    req("--on"),
                ),
            ),
            "access-list": (
                "list the access log for an institution",
                _access_list,
                (req("--institution"), "--person", LIMIT),
            ),
        },
    )
    care_education_ops.register_ops(group)

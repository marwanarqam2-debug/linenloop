"""Corporate insurance command group: policies, claims, analytics.

Distinct from the customer ``claim`` group: this is the company
claiming on its own cover. Amounts are decimal USD strings parsed to
cents exactly, as elsewhere in the CLI.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import insurance_analytics, insurance_claims, insurance_policies
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT = c.LIMIT_ARG


def _policy_add(db: Database, a: Args) -> Result:
    return insurance_policies.add_policy(
        db,
        c.actor_from(a),
        a.code,
        a.kind,
        a.insurer,
        parse_cents(a.cover_limit, "cover limit"),
        parse_cents(a.premium, "premium"),
        a.starts_on,
        a.ends_on,
        excess_cents=parse_cents(a.excess, "excess") if a.excess else 0,
        renewal_due_on=a.renewal_due_on,
        policy_number=a.policy_number or "",
        broker=a.broker or "",
        plant_code=a.plant,
        notes=a.notes or "",
    ), 0


def _policy_list(db: Database, a: Args) -> Result:
    return insurance_policies.list_policies(db, a.status, a.kind, a.plant, a.limit), 0


def _policy_status(db: Database, a: Args) -> Result:
    return insurance_policies.set_policy_status(db, c.actor_from(a), a.code, a.status), 0


def _policy_renew(db: Database, a: Args) -> Result:
    return insurance_policies.renew_policy(
        db,
        c.actor_from(a),
        a.code,
        a.new_code,
        parse_cents(a.premium, "premium"),
        a.starts_on,
        a.ends_on,
        cover_limit_cents=parse_cents(a.cover_limit, "cover limit") if a.cover_limit else None,
        excess_cents=parse_cents(a.excess, "excess") if a.excess else None,
        renewal_due_on=a.renewal_due_on,
        insurer=a.insurer,
        policy_number=a.policy_number or "",
    ), 0


def _renewal_pipeline(db: Database, a: Args) -> Result:
    rows = insurance_policies.renewal_pipeline(db, a.as_of, a.within_days)
    return rows, 1 if any(row["stage"] == "overdue" for row in rows) else 0


def _cover_summary(db: Database, a: Args) -> Result:
    rows = insurance_policies.cover_summary(db, a.as_of)
    return rows, 1 if any(int(row["policies"]) == 0 for row in rows) else 0


def _claim_open(db: Database, a: Args) -> Result:
    return insurance_claims.open_corp_claim(
        db,
        c.actor_from(a),
        a.code,
        a.policy,
        a.kind,
        parse_cents(a.claimed, "claimed amount"),
        a.occurred_on,
        description=a.description or "",
        incident_code=a.incident,
        fixed_asset_code=a.asset,
    ), 0


def _claim_list(db: Database, a: Args) -> Result:
    return insurance_claims.list_corp_claims(db, a.status, a.policy, a.kind, a.limit), 0


def _claim_notify(db: Database, a: Args) -> Result:
    return insurance_claims.notify_corp_claim(
        db, c.actor_from(a), a.code, a.reported_on, a.insurer_reference
    ), 0


def _claim_reserve(db: Database, a: Args) -> Result:
    return insurance_claims.set_reserve(
        db, c.actor_from(a), a.code, parse_cents(a.reserve, "reserve")
    ), 0


def _claim_payment(db: Database, a: Args) -> Result:
    return insurance_claims.record_payment(
        db,
        c.actor_from(a),
        a.code,
        parse_cents(a.paid, "paid amount"),
        parse_cents(a.recovered, "recovered amount") if a.recovered else 0,
    ), 0


def _claim_settle(db: Database, a: Args) -> Result:
    return insurance_claims.settle_corp_claim(
        db,
        c.actor_from(a),
        a.code,
        parse_cents(a.paid, "paid amount"),
        a.closed_on,
        recovered_cents=parse_cents(a.recovered, "recovered amount") if a.recovered else None,
    ), 0


def _claim_close(db: Database, a: Args) -> Result:
    return insurance_claims.close_corp_claim(db, c.actor_from(a), a.code, a.status, a.closed_on), 0


def _loss_ratio(db: Database, a: Args) -> Result:
    result = insurance_analytics.loss_ratio(db, a.period_start, a.period_end)
    ratio = result["loss_ratio_percent"]
    return result, 1 if isinstance(ratio, float) and ratio > 100 else 0


def _frequency_severity(db: Database, a: Args) -> Result:
    return insurance_analytics.frequency_severity(db, a.period_start, a.period_end, a.by), 0


def _claim_ageing(db: Database, a: Args) -> Result:
    rows = insurance_analytics.claim_ageing(db, a.as_of)
    stale = [row for row in rows if row["bucket"] == "over_90_days" and int(row["claims"])]
    return rows, 1 if stale else 0


def _exposure(db: Database, a: Args) -> Result:
    return insurance_analytics.open_claim_exposure(db), 0


def register(groups: SubParsers) -> None:
    g = c.add_group(groups, "insurance", "corporate insurance policies and claims")
    c.register_table(
        g,
        {
            "policy-add": (
                "add an insurance policy (amounts in USD)",
                _policy_add,
                (
                    req("--code"),
                    req("--kind"),
                    req("--insurer"),
                    req("--cover-limit"),
                    req("--premium"),
                    req("--starts-on"),
                    req("--ends-on"),
                    "--excess",
                    "--renewal-due-on",
                    "--policy-number",
                    "--broker",
                    "--plant",
                    "--notes",
                ),
            ),
            "policy-show": (
                "show one policy",
                lambda db, a: (insurance_policies.get_policy(db, a.code), 0),
                ("code",),
            ),
            "policies": ("list policies", _policy_list, ("--status", "--kind", "--plant", LIMIT)),
            "policy-status": (
                "move a policy to a status (draft/active/expired/cancelled)",
                _policy_status,
                ("code", req("--status")),
            ),
            "policy-renew": (
                "renew a policy into its successor",
                _policy_renew,
                (
                    "code",
                    req("--new-code"),
                    req("--premium"),
                    req("--starts-on"),
                    req("--ends-on"),
                    "--cover-limit",
                    "--excess",
                    "--renewal-due-on",
                    "--insurer",
                    "--policy-number",
                ),
            ),
            "renewal-pipeline": (
                "renewals due by urgency (exit 1 when any overdue)",
                _renewal_pipeline,
                ("--as-of", int_arg("--within-days", 90)),
            ),
            "cover-summary": (
                "active cover by kind (exit 1 when a kind has no cover)",
                _cover_summary,
                ("--as-of",),
            ),
            "claim-open": (
                "open a corporate claim against a policy",
                _claim_open,
                (
                    req("--code"),
                    req("--policy"),
                    req("--kind"),
                    req("--claimed"),
                    req("--occurred-on"),
                    "--description",
                    "--incident",
                    "--asset",
                ),
            ),
            "claim-show": (
                "show one corporate claim",
                lambda db, a: (insurance_claims.get_corp_claim(db, a.code), 0),
                ("code",),
            ),
            "claims": (
                "list corporate claims",
                _claim_list,
                ("--status", "--policy", "--kind", LIMIT),
            ),
            "claim-notify": (
                "notify the insurer of a claim",
                _claim_notify,
                ("code", req("--reported-on"), req("--insurer-reference")),
            ),
            "claim-reserve": ("set a claim reserve", _claim_reserve, ("code", req("--reserve"))),
            "claim-payment": (
                "record cumulative paid/recovered amounts",
                _claim_payment,
                ("code", req("--paid"), "--recovered"),
            ),
            "claim-settle": (
                "settle a claim",
                _claim_settle,
                ("code", req("--paid"), req("--closed-on"), "--recovered"),
            ),
            "claim-close": (
                "reject or withdraw a claim",
                _claim_close,
                ("code", req("--status"), req("--closed-on")),
            ),
            "loss-ratio": (
                "incurred claims vs earned premium (exit 1 over 100%)",
                _loss_ratio,
                (req("--period-start"), req("--period-end")),
            ),
            "frequency-severity": (
                "claim frequency and severity by kind or policy",
                _frequency_severity,
                (req("--period-start"), req("--period-end"), dft("--by", "kind")),
            ),
            "claim-ageing": (
                "open claim ageing (exit 1 when any over 90 days)",
                _claim_ageing,
                ("--as-of",),
            ),
            "exposure": ("open claim exposure by status", _exposure, ()),
        },
    )

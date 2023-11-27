"""Textile command group: specs, programmes, lab, economics, design.

One group, verb-prefixed leaves (``spec-add``, ``lab-trend`` ...), so
the whole engineering record sits under ``textile``. Exit-1 negatives:
coverage gaps, a check or batch-check that does not pass, a failing
lab test or batch gate, programme risks, stale specs, and an
assessment recommending replacement. Recording a measurement still
succeeds when it fails its gate -- the exit code is the alarm, the
row is the evidence.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import textile_compatibility as compat
from linenloop import textile_programmes as prog
from linenloop import textile_reports as reports
from linenloop import textile_spec_reports as spec_reports
from linenloop import textile_specs as specs
from linenloop.cli import common as c
from linenloop.cli import textile_ops
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, num, dft, flag = c.required, c.integer, c.defaulted, c.flag


def _spec_add(db: Database, a: Args) -> Result:
    return specs.add_spec(
        db,
        c.actor_from(a),
        a.code,
        a.item,
        a.blend,
        a.weave,
        a.gsm,
        a.effective_from,
        thread_count=a.thread_count,
        finishes=a.finishes or "",
        max_temp_c=a.max_temp_c,
        ph_min_tenths=a.ph_min_tenths,
        ph_max_tenths=a.ph_max_tenths,
        chlorine_allowed=a.chlorine_allowed,
        peroxide_allowed=not a.no_peroxide,
        max_alkali_ml_per_kg=a.max_alkali,
        max_duration_minutes=a.max_duration,
        mechanical_limit=a.mechanical_limit,
        max_shrinkage_bps=a.max_shrinkage_bps,
        min_colourfastness_tenths=a.min_colourfastness,
        min_tensile_newtons=a.min_tensile,
        expected_life_washes=a.expected_life,
        notes=a.notes or "",
    ), 0


def _programme_add(db: Database, a: Args) -> Result:
    return prog.add_programme(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.wash_program,
        a.temp_c,
        a.ph_tenths,
        duration_minutes=a.duration,
        mechanical_action=a.mechanical_action,
        chemicals=a.chemicals or "",
    ), 0


def _check(db: Database, a: Args) -> Result:
    row = compat.check_compatibility(db, c.actor_from(a), a.code, a.spec, a.programme, on=a.on)
    return row, 0 if row["verdict"] == "pass" else 1


def _preview(db: Database, a: Args) -> Result:
    row = compat.preview_compatibility(db, a.spec, a.programme)
    return row, 0 if row["verdict"] == "pass" else 1


def _batch_check(db: Database, a: Args) -> Result:
    rows = compat.batch_compatibility(db, a.batch, a.as_of)
    return rows, 1 if any(r["verdict"] != "pass" for r in rows) else 0


def _spec_clone(db: Database, a: Args) -> Result:
    overrides: dict[str, object] = {}
    if a.blend:
        overrides["blend"] = a.blend
    if a.gsm:
        overrides["gsm"] = a.gsm
    if a.max_temp_c:
        overrides["max_temp_c"] = a.max_temp_c
    if a.finishes:
        overrides["finishes"] = a.finishes
    return specs.clone_spec(db, c.actor_from(a), a.code, a.source, a.effective_from, **overrides), 0


def _risks(db: Database, a: Args) -> Result:
    return c.negative(reports.programme_risks(db))


_SPEC_ARGS = (
    req("--code"),
    req("--item"),
    req("--blend"),
    req("--weave"),
    num("--gsm"),
    req("--effective-from"),
    num("--thread-count", 0),
    "--finishes",
    num("--max-temp-c", 60),
    num("--ph-min-tenths", 60),
    num("--ph-max-tenths", 110),
    flag("--chlorine-allowed"),
    flag("--no-peroxide"),
    num("--max-alkali", 20),
    num("--max-duration", 60),
    dft("--mechanical-limit", "normal"),
    num("--max-shrinkage-bps", 300),
    num("--min-colourfastness", 40),
    num("--min-tensile", 200),
    num("--expected-life", 100),
    "--notes",
)
_PROGRAMME_ARGS = (
    req("--code"),
    req("--name"),
    req("--wash-program"),
    num("--temp-c"),
    num("--ph-tenths"),
    num("--duration", 45),
    dft("--mechanical-action", "normal"),
    "--chemicals",
)


def register(groups: SubParsers) -> None:
    """Create the ``textile`` group and register every leaf.

    The sustainability module already owns a ``textile`` group for
    end-of-life disposals; the integrator merges the two by creating
    the group once and calling :func:`register_leaves` on it (verb
    names do not collide), rather than registering this module as-is.
    """
    g = c.add_group(groups, "textile", "fabric specs, wash chemistry, lab gates, design")
    register_leaves(g)


def register_leaves(g: SubParsers) -> None:
    """Register all textile-science leaves on an existing group."""
    c.register_table(
        g,
        {
            "spec-add": ("draft a fabric spec version for an item", _spec_add, _SPEC_ARGS),
            "spec-show": (
                "show one fabric spec",
                lambda db, a: (specs.get_spec(db, a.code), 0),
                ("code",),
            ),
            "spec-list": (
                "list fabric specs",
                lambda db, a: (specs.list_specs(db, a.item, a.status, a.limit), 0),
                ("--item", "--status", c.LIMIT_ARG),
            ),
            "spec-approve": (
                "approve a draft spec, superseding the current one",
                lambda db, a: (specs.approve_spec(db, c.actor_from(a), a.code, a.on), 0),
                ("code", "--on"),
            ),
            "spec-withdraw": (
                "withdraw a draft or approved spec",
                lambda db, a: (specs.withdraw_spec(db, c.actor_from(a), a.code), 0),
                ("code",),
            ),
            "spec-current": (
                "approved spec in force for an item",
                lambda db, a: (specs.current_spec(db, a.item, a.as_of), 0),
                (req("--item"), "--as-of"),
            ),
            "spec-history": (
                "every spec version for an item",
                lambda db, a: (specs.spec_history(db, a.item), 0),
                (req("--item"),),
            ),
            "spec-compare": (
                "deltas between two specs",
                lambda db, a: (spec_reports.compare_specs(db, a.first, a.second), 0),
                ("first", "second"),
            ),
            "spec-coverage": (
                "items with and without an approved spec",
                lambda db, a: (spec_reports.spec_coverage(db, a.as_of), 0),
                ("--as-of",),
            ),
            "coverage-gaps": (
                "uncovered items (exit 1 when any)",
                lambda db, a: c.negative(reports.coverage_gaps(db, a.as_of)),
                ("--as-of",),
            ),
            "programme-add": ("record a wash programme recipe", _programme_add, _PROGRAMME_ARGS),
            "programme-show": (
                "show one wash programme",
                lambda db, a: (prog.get_programme(db, a.code), 0),
                ("code",),
            ),
            "programme-list": (
                "list wash programmes",
                lambda db, a: (prog.list_programmes(db, a.wash_program, a.status, a.limit), 0),
                ("--wash-program", "--status", c.LIMIT_ARG),
            ),
            "programme-retire": (
                "retire a wash programme",
                lambda db, a: (prog.retire_programme(db, c.actor_from(a), a.code), 0),
                ("code",),
            ),
            "check": (
                "persist a spec/programme compatibility check (exit 1 unless pass)",
                _check,
                (req("--code"), req("--spec"), req("--programme"), "--on"),
            ),
            "check-preview": (
                "preview compatibility without persisting (exit 1 unless pass)",
                _preview,
                (req("--spec"), req("--programme")),
            ),
            "check-show": (
                "show one compatibility check",
                lambda db, a: (compat.get_check(db, a.code), 0),
                ("code",),
            ),
            "check-list": (
                "list compatibility checks",
                lambda db, a: (compat.list_checks(db, a.verdict, a.spec, a.limit), 0),
                ("--verdict", "--spec", c.LIMIT_ARG),
            ),
            "matrix": (
                "approved specs against active programmes",
                lambda db, a: (compat.compatibility_matrix(db), 0),
                (),
            ),
            "batch-check": (
                "check a batch's items against its programmes (exit 1 unless pass)",
                _batch_check,
                (req("--batch"), "--as-of"),
            ),
            "programme-risks": ("refused/warned pairings (exit 1 when any)", _risks, ()),
            "spec-clone": (
                "draft next version from a spec with named changes",
                _spec_clone,
                (
                    req("--code"),
                    req("--source"),
                    req("--effective-from"),
                    "--blend",
                    num("--gsm", 0),
                    num("--max-temp-c", 0),
                    "--finishes",
                ),
            ),
            "spec-timeline": (
                "approved-spec coverage and gaps for an item",
                lambda db, a: (spec_reports.spec_timeline(db, a.item, a.as_of), 0),
                (req("--item"), "--as-of"),
            ),
            "programme-rank": (
                "active programmes for a spec, safest first",
                lambda db, a: (compat.rank_programmes(db, a.spec), 0),
                (req("--spec"),),
            ),
            "items-by-fibre": (
                "approved specs containing a fibre",
                lambda db, a: (spec_reports.items_by_fibre(db, a.fibre, a.minimum_bps), 0),
                (req("--fibre"), num("--minimum-bps", 1)),
            ),
            "blend-exposure": (
                "stock-weighted fibre exposure",
                lambda db, a: (spec_reports.blend_exposure(db, a.as_of), 0),
                ("--as-of",),
            ),
            "chemical-summary": (
                "chemical load per active programme",
                lambda db, a: (prog.chemical_summary(db), 0),
                (),
            ),
            "programme-usage": (
                "batches per wash program vs described programmes",
                lambda db, a: (prog.programme_usage(db), 0),
                (),
            ),
            "dosing-comparison": (
                "programme doses against dosing rules",
                lambda db, a: (prog.dosing_comparison(db, a.programme), 0),
                (req("--programme"),),
            ),
        },
    )
    textile_ops.register_leaves(g)

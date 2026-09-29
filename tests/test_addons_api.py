"""API registry lifecycle, change classification, compatibility."""

from __future__ import annotations

import pytest

from addons_seed import api_versions, installed
from conftest import ACTOR
from linenloop import addons_api, addons_changes, addons_reports
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_api_versions_register_in_order(db: Database) -> None:
    api_versions(db)
    rows = addons_api.list_api_versions(db)
    assert [row["label"] for row in rows] == ["2.0", "2.1", "3.0"]
    assert [row["status"] for row in rows] == ["stable", "stable", "preview"]
    with pytest.raises(ConflictError):
        addons_api.add_api_version(db, ACTOR, "API-25", "2.5", "2027-02-01")
    with pytest.raises(ValidationError):
        addons_api.add_api_version(db, ACTOR, "API-X", "3", "2027-02-01")


def test_deprecation_notice_is_enforced(db: Database) -> None:
    api_versions(db)
    with pytest.raises(ValidationError):
        addons_api.move_api_version(db, ACTOR, "API-20", "deprecated", "2027-01-01")
    # 180 days minimum notice: 2027-01-01 + 180 = 2027-06-30.
    with pytest.raises(ConflictError):
        addons_api.move_api_version(
            db,
            ACTOR,
            "API-20",
            "deprecated",
            "2027-01-01",
            sunset_on="2027-06-29",
            notice="Move to 2.1.",
        )
    row = addons_api.move_api_version(
        db,
        ACTOR,
        "API-20",
        "deprecated",
        "2027-01-01",
        sunset_on="2027-06-30",
        notice="Move to 2.1.",
    )
    assert row["status"] == "deprecated"
    assert row["sunset_on"] == "2027-06-30"
    with pytest.raises(ConflictError):
        addons_api.move_api_version(db, ACTOR, "API-20", "sunset", "2027-06-29")
    row = addons_api.move_api_version(db, ACTOR, "API-20", "sunset", "2027-06-30")
    assert row["status"] == "sunset"


def test_lifecycle_cannot_skip_states(db: Database) -> None:
    api_versions(db)
    with pytest.raises(StateError):
        addons_api.move_api_version(db, ACTOR, "API-30", "sunset", "2027-02-01")
    with pytest.raises(StateError):
        addons_api.move_api_version(db, ACTOR, "API-21", "preview", "2027-02-01")


def test_sunset_refuses_with_enabled_installs(db: Database) -> None:
    installed(db)
    addons_api.move_api_version(
        db,
        ACTOR,
        "API-21",
        "deprecated",
        "2027-01-01",
        sunset_on="2027-07-01",
        notice="Move to 3.0.",
    )
    with pytest.raises(StateError):
        addons_api.move_api_version(db, ACTOR, "API-21", "sunset", "2027-07-01")
    exposure = addons_api.sunset_exposure(db, "2027-06-01", 60)
    assert len(exposure) == 1
    assert exposure[0]["code"] == "API-21"
    assert exposure[0]["enabled_installs"] == 1
    assert exposure[0]["days_left"] == 30


def test_change_classification_follows_kind(db: Database) -> None:
    api_versions(db)
    change = addons_changes.add_api_change(
        db,
        ACTOR,
        "CHG-1",
        "API-30",
        "removed",
        "GET /v2/routes",
        "Route listing removed.",
        "2027-01-15",
        migration_note="Use GET /v3/routes.",
    )
    assert change["classification"] == "breaking"
    with pytest.raises(ValidationError):
        addons_changes.add_api_change(
            db,
            ACTOR,
            "CHG-2",
            "API-30",
            "removed",
            "GET /v2/sites",
            "Site listing removed.",
            "2027-01-15",
            classification="non_breaking",
            migration_note="Use v3.",
        )
    with pytest.raises(ValidationError):
        addons_changes.add_api_change(
            db,
            ACTOR,
            "CHG-3",
            "API-30",
            "changed",
            "POST /v3/routes",
            "Payload reshaped.",
            "2027-01-16",
        )


def test_breaking_changes_belong_in_preview(db: Database) -> None:
    api_versions(db)
    with pytest.raises(ConflictError):
        addons_changes.add_api_change(
            db,
            ACTOR,
            "CHG-1",
            "API-21",
            "changed",
            "POST /v2/routes",
            "Payload reshaped.",
            "2027-01-15",
            migration_note="Resend.",
        )
    change = addons_changes.add_api_change(
        db,
        ACTOR,
        "CHG-2",
        "API-21",
        "added",
        "GET /v2/routes/export",
        "Export endpoint added.",
        "2027-01-15",
    )
    assert change["classification"] == "additive"
    summary = addons_changes.change_summary(db, "API-21")
    assert summary["additive"] == 1
    assert summary["breaking"] == 0
    assert summary["total"] == 1


def test_compatibility_matrix_is_exact(db: Database) -> None:
    installed(db)
    matrix = addons_reports.compatibility_matrix(db)
    cells = {(row["api_label"]): row for row in matrix}
    assert set(cells) == {"2.0", "2.1", "3.0"}
    assert cells["2.0"]["covered"] is True
    assert cells["2.1"]["installable"] is True
    assert cells["3.0"]["covered"] is False
    assert cells["3.0"]["installable"] is False
    assert all(row["semver"] == "1.2.0" for row in matrix)


def test_exposure_report_names_deprecated_api(db: Database) -> None:
    installed(db)
    assert addons_reports.exposure_report(db) == []
    addons_api.move_api_version(
        db,
        ACTOR,
        "API-21",
        "deprecated",
        "2027-01-01",
        sunset_on="2027-07-01",
        notice="Move to 3.0.",
    )
    rows = addons_reports.exposure_report(db)
    assert len(rows) == 1
    assert rows[0]["exposure"] == "deprecated_api"
    assert rows[0]["installation_code"] == "INS-1"

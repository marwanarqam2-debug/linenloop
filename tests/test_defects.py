"""Defect code registry rules."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import defects
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_add_list_retire_defect_codes(db: Database) -> None:
    defects.add_defect_code(db, ACTOR, "STN-01", "Persistent stain", "stain")
    defects.add_defect_code(db, ACTOR, "FOD-01", "Foreign object", "foreign_object", "critical")
    assert [d["code"] for d in defects.list_defect_codes(db)] == ["FOD-01", "STN-01"]
    assert [d["code"] for d in defects.list_defect_codes(db, category="stain")] == ["STN-01"]
    with pytest.raises(ConflictError, match="already exists"):
        defects.add_defect_code(db, ACTOR, "STN-01", "Again", "stain")
    with pytest.raises(ValidationError, match="category"):
        defects.add_defect_code(db, ACTOR, "X-1", "X", "mystery")
    defects.retire_defect_code(db, ACTOR, "STN-01")
    with pytest.raises(StateError, match="retired"):
        defects.require_active_defect(db, "STN-01")
    assert defects.list_defect_codes(db, status="active")[0]["recorded_quantity"] == 0

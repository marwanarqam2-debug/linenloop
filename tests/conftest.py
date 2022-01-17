from collections.abc import Iterator

import pytest

from linenloop.db import Database


@pytest.fixture()
def db() -> Iterator[Database]:
    database = Database(":memory:")
    database.migrate()
    yield database
    database.close()

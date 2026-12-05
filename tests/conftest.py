"""Shared pytest fixtures. pytest loads this file automatically.

API tests run against the real Postgres (see SPEC §11), so start it first:
    docker start jobs-postgres
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import Base, engine
from app.main import app


@pytest.fixture
def db():
    """Give each test an empty jobs table.

    Wipes data *before* the test, not after, so a failed test leaves its rows
    behind for you to inspect, and leftovers from earlier runs can't leak in.
    """
    Base.metadata.create_all(engine)
    with engine.begin() as conn:  # begin() = one transaction, committed on exit
        conn.execute(text("TRUNCATE jobs"))


@pytest.fixture
def client(db):
    """An HTTP client that calls the app in-process (no server needed).

    Depends on `db`, so any test using `client` also gets a clean table.
    """
    with TestClient(app) as c:  # `with` runs the app's startup/shutdown (lifespan)
        yield c

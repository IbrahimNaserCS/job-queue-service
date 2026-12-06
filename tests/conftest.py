"""Shared pytest fixtures. pytest loads this file automatically.

Tests run against the real Postgres and Redis, so start them first:
    docker compose up -d postgres redis
"""

import os

# Tests use Redis database 1, so they never touch the dev queue in database 0.
# Must be set before importing app code: config.py reads env vars on import.
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/1")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.queue import queue, redis_conn  # noqa: E402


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
def job_queue():
    """Give each test an empty queue (wipes Redis database 1)."""
    redis_conn.flushdb()
    return queue


@pytest.fixture
def client(db, job_queue):
    """An HTTP client that calls the app in-process (no server needed).

    Depends on `db` and `job_queue`, so every API test starts clean.
    """
    with TestClient(app) as c:  # `with` runs the app's startup/shutdown (lifespan)
        yield c

"""Database connection setup: one engine (connection pool) per process."""

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import DATABASE_URL

# The engine owns a pool of connections. pool_pre_ping checks a connection
# is alive before using it, so a Postgres restart doesn't cause errors.
engine = create_engine(DATABASE_URL, pool_pre_ping=True)

# A factory for Sessions. A Session is one unit of work: you load/modify
# objects, then commit (or roll back) them together as a transaction.
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    """Parent class for all ORM models; it collects their table definitions."""


def get_session() -> Iterator[Session]:
    """FastAPI dependency: one Session per request, always closed afterwards."""
    with SessionLocal() as session:
        yield session

"""Pydantic models: the shape of data going in and out of the API.

These are separate from the ORM model on purpose: the API contract (what
clients see) can differ from the table (e.g. we never echo `text` back).
"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models import JobStatus


class JobCreate(BaseModel):
    """Request body for POST /jobs. Invalid input is rejected with a 422."""

    text: str = Field(min_length=1, max_length=100_000)
    top_n: int = Field(default=10, ge=1, le=100)


class JobResponse(BaseModel):
    # from_attributes lets Pydantic read fields off an ORM object (job.status, ...)
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: JobStatus
    top_n: int
    result: dict[str, Any] | None
    error: str | None
    attempts: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class JobList(BaseModel):
    items: list[JobResponse]
    limit: int
    offset: int

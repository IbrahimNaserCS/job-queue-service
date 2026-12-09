"""HTTP API.

POST /jobs only records the job and queues it; workers do the processing.
"""

import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from redis.exceptions import RedisError
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db import Base, engine, get_session
from app.logging_config import setup_logging
from app.models import Job, JobStatus
from app.queue import enqueue_job, redis_conn
from app.schemas import JobCreate, JobList, JobResponse

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Runs once at startup: JSON logs, then create tables if missing (no migrations; see SPEC §15).
    setup_logging()
    Base.metadata.create_all(engine)
    yield


app = FastAPI(title="Job Queue Service", lifespan=lifespan)

# "Give this endpoint a Session": FastAPI calls get_session() per request.
SessionDep = Annotated[Session, Depends(get_session)]


@app.post("/jobs", response_model=JobResponse, status_code=202)
def submit_job(body: JobCreate, response: Response, session: SessionDep) -> Job:
    job = Job(text=body.text, top_n=body.top_n)  # status defaults to pending
    session.add(job)
    # Commit BEFORE enqueueing, so a worker can never receive an ID whose
    # row isn't in the database yet.
    session.commit()

    try:
        enqueue_job(job.id)
    except RedisError:
        # The row is saved, but no worker will ever see it. Mark it failed so it
        # doesn't sit in "pending" forever, and tell the client to try again later.
        logger.exception("failed to enqueue job %s", job.id)
        job.status = JobStatus.failed
        job.error = "failed to enqueue job"
        job.finished_at = datetime.now(timezone.utc)
        session.commit()
        raise HTTPException(status_code=503, detail="queue unavailable, try again later")

    response.headers["Location"] = f"/jobs/{job.id}"
    return job


@app.get("/jobs/{job_id}", response_model=JobResponse)
def get_job(job_id: uuid.UUID, session: SessionDep) -> Job:
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job


@app.get("/jobs", response_model=JobList)
def list_jobs(
    session: SessionDep,
    status: JobStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> JobList:
    query = select(Job).order_by(Job.created_at.desc()).limit(limit).offset(offset)
    if status is not None:
        query = query.where(Job.status == status)
    jobs = session.scalars(query).all()
    return JobList(
        items=[JobResponse.model_validate(job) for job in jobs],
        limit=limit,
        offset=offset,
    )


@app.get("/health")
def health() -> dict:
    # Liveness: "is this process up?" Checks nothing external on purpose.
    return {"status": "ok"}


@app.get("/ready")
def ready(response: Response) -> dict:
    # Readiness: "can this process do its job right now?" Checks both dependencies.
    checks = {}
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        checks["postgres"] = "ok"
    except SQLAlchemyError:
        checks["postgres"] = "error"
    try:
        redis_conn.ping()
        checks["redis"] = "ok"
    except RedisError:
        checks["redis"] = "error"

    ok = all(result == "ok" for result in checks.values())
    if not ok:
        response.status_code = 503
    return {"status": "ok" if ok else "error", "checks": checks}

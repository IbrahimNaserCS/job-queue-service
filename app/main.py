"""HTTP API.

POST /jobs only records the job and queues it; workers do the processing.
"""

import logging
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from redis.exceptions import RedisError
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db import Base, engine, get_session
from app.logging_config import setup_logging
from app.metrics import (
    HTTP_REQUEST_DURATION,
    HTTP_REQUESTS,
    JOBS_ENQUEUE_FAILURES,
    JOBS_SUBMITTED,
)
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


@app.middleware("http")
async def log_and_measure(request: Request, call_next):
    # Wraps EVERY request: time it, count it, and log one JSON line for it.
    start = time.perf_counter()
    status_code = 500  # if the handler crashes, there's no response; count it as a 500
    try:
        response = await call_next(request)  # run the actual endpoint
        status_code = response.status_code
        return response
    finally:
        duration = time.perf_counter() - start
        # Label by route TEMPLATE ("/jobs/{job_id}"), not the real path: one label
        # per job ID would create millions of separate counters.
        route = request.scope.get("route")
        route_label = route.path if route else "unmatched"
        HTTP_REQUESTS.labels(request.method, route_label, status_code).inc()
        HTTP_REQUEST_DURATION.labels(request.method, route_label).observe(duration)
        logger.info(
            "request",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status_code": status_code,
                "duration_ms": round(duration * 1000, 2),
            },
        )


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
        JOBS_ENQUEUE_FAILURES.inc()
        job.status = JobStatus.failed
        job.error = "failed to enqueue job"
        job.finished_at = datetime.now(timezone.utc)
        session.commit()
        raise HTTPException(status_code=503, detail="queue unavailable, try again later")

    JOBS_SUBMITTED.inc()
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


@app.get("/metrics")
def metrics() -> Response:
    # Every metric's current value, in Prometheus's text format. Prometheus reads this.
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

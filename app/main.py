"""HTTP API.

Layer 2: jobs are processed synchronously inside POST /jobs. This is
temporary and deliberately naive; Layer 4 moves the work to a queue + worker.
"""

import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import Base, engine, get_session
from app.models import Job, JobStatus
from app.schemas import JobCreate, JobList, JobResponse
from app.wordfreq import analyze


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Runs once at startup: create tables if missing (no migrations; see SPEC §15).
    Base.metadata.create_all(engine)
    yield


app = FastAPI(title="Job Queue Service", lifespan=lifespan)

# "Give this endpoint a Session": FastAPI calls get_session() per request.
SessionDep = Annotated[Session, Depends(get_session)]


@app.post("/jobs", response_model=JobResponse, status_code=201)
def submit_job(body: JobCreate, response: Response, session: SessionDep) -> Job:
    started = datetime.now(timezone.utc)
    job = Job(text=body.text, top_n=body.top_n, attempts=1, started_at=started)

    # TEMPORARY: the client waits while we do the work. Layer 4 fixes this.
    job.result = analyze(body.text, body.top_n)
    job.status = JobStatus.completed
    job.finished_at = datetime.now(timezone.utc)

    session.add(job)
    session.commit()
    session.refresh(job)  # load created_at, which Postgres generated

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

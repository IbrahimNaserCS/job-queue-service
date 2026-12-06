"""HTTP API.

POST /jobs only records the job and queues it; workers do the processing.
"""

import uuid
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import Base, engine, get_session
from app.models import Job, JobStatus
from app.queue import enqueue_job
from app.schemas import JobCreate, JobList, JobResponse


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Runs once at startup: create tables if missing (no migrations; see SPEC §15).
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

    enqueue_job(job.id)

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

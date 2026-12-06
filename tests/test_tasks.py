"""Tests for process_job, called directly (no worker or queue needed)."""

import uuid

from app.db import SessionLocal
from app.models import Job, JobStatus
from app.tasks import process_job


def make_job(text="the cat and the hat", top_n=1) -> uuid.UUID:
    with SessionLocal() as session:
        job = Job(text=text, top_n=top_n)
        session.add(job)
        session.commit()
        return job.id


def load(job_id: uuid.UUID) -> Job:
    with SessionLocal() as session:
        return session.get(Job, job_id)


def test_process_job_completes_pending_job(db):
    job_id = make_job()

    process_job(str(job_id))

    job = load(job_id)
    assert job.status == JobStatus.completed
    assert job.result["top_words"] == [{"word": "the", "count": 2}]
    assert job.attempts == 1
    assert job.started_at <= job.finished_at


def test_process_job_skips_missing_job(db):
    # A queued ID whose row no longer exists: log and return, don't raise.
    process_job(str(uuid.uuid4()))

"""Tests for process_job, called directly (no worker or queue needed)."""

import uuid

import pytest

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


def test_duplicate_delivery_is_skipped(db):
    job_id = make_job()
    process_job(str(job_id))
    first = load(job_id)

    process_job(str(job_id))  # the same job delivered a second time

    second = load(job_id)
    assert second.attempts == 1  # the work was not redone
    assert second.finished_at == first.finished_at  # the record was not touched


def explode(text, top_n):
    raise RuntimeError("boom")


def test_failure_with_no_retries_left_marks_job_failed(db, monkeypatch):
    job_id = make_job()
    monkeypatch.setattr("app.tasks.analyze", explode)  # make the work fail

    with pytest.raises(RuntimeError):  # the error is re-raised for RQ
        process_job(str(job_id))

    job = load(job_id)
    assert job.status == JobStatus.failed  # not stuck in "processing"
    assert job.error == "RuntimeError: boom"
    assert job.finished_at is not None


def test_failure_with_retries_left_puts_job_back_to_pending(db, monkeypatch):
    job_id = make_job()
    monkeypatch.setattr("app.tasks.analyze", explode)
    monkeypatch.setattr("app.tasks._retries_left", lambda: 1)  # pretend RQ will retry

    with pytest.raises(RuntimeError):
        process_job(str(job_id))

    job = load(job_id)
    assert job.status == JobStatus.pending
    assert job.error == "RuntimeError: boom"
    assert job.finished_at is None  # not finished: a retry is coming

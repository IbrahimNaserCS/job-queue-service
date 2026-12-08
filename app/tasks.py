"""The function a worker runs for each job it takes off the queue."""

import logging
import uuid
from datetime import datetime, timezone

from rq import get_current_job

from app.db import SessionLocal
from app.models import Job, JobStatus
from app.wordfreq import analyze

logger = logging.getLogger(__name__)


def process_job(job_id: str) -> None:
    with SessionLocal() as session:
        job = session.get(Job, uuid.UUID(job_id))
        if job is None:
            # The row is gone (e.g. deleted after it was queued). Nothing to do.
            logger.error("job %s not found, skipping", job_id)
            return
        if job.status == JobStatus.completed:
            # Duplicate delivery (at-least-once queues can deliver twice). The
            # work is already done, so don't redo it or overwrite the record.
            logger.info("job %s already completed, skipping duplicate", job_id)
            return

        # Mark it as started, and commit so GET /jobs shows "processing" right away.
        job.status = JobStatus.processing
        job.started_at = datetime.now(timezone.utc)
        job.attempts += 1
        session.commit()

        try:
            job.result = analyze(job.text, job.top_n)
        except Exception as exc:
            # Never leave the job stuck in "processing": record what went wrong,
            # then mark it pending (a retry is coming) or failed (no retries left).
            job.error = f"{type(exc).__name__}: {exc}"
            if _retries_left() > 0:
                job.status = JobStatus.pending
            else:
                job.status = JobStatus.failed
                job.finished_at = datetime.now(timezone.utc)
            session.commit()
            logger.exception("job %s failed on attempt %d", job_id, job.attempts)
            raise  # tell RQ it failed, so RQ schedules the retry

        job.status = JobStatus.completed
        job.finished_at = datetime.now(timezone.utc)
        job.error = None  # clear any error from an earlier failed attempt
        session.commit()
        logger.info("job %s completed", job_id)


def _retries_left() -> int:
    """How many retries RQ will still make for the job being processed."""
    rq_job = get_current_job()  # None when called outside a worker (e.g. tests)
    return (rq_job.retries_left or 0) if rq_job else 0

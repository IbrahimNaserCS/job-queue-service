"""The function a worker runs for each job it takes off the queue."""

import logging
import uuid
from datetime import datetime, timezone

from rq import get_current_job

from app.db import SessionLocal
from app.metrics import JOB_PROCESSING_SECONDS, JOB_QUEUE_WAIT_SECONDS, JOBS_PROCESSED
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
        if job.attempts == 1:
            # First attempt only: later attempts' wait would include the retry delay.
            JOB_QUEUE_WAIT_SECONDS.observe((job.started_at - job.created_at).total_seconds())

        try:
            job.result = analyze(job.text, job.top_n)
        except Exception as exc:
            # Never leave the job stuck in "processing": record what went wrong,
            # then mark it pending (a retry is coming) or failed (no retries left).
            job.error = f"{type(exc).__name__}: {exc}"
            if _retries_left() > 0:
                job.status = JobStatus.pending
                JOBS_PROCESSED.labels("retried").inc()
            else:
                job.status = JobStatus.failed
                job.finished_at = datetime.now(timezone.utc)
                JOBS_PROCESSED.labels("failed").inc()
            session.commit()
            duration = _seconds_since(job.started_at)
            JOB_PROCESSING_SECONDS.observe(duration)
            logger.exception(
                "job failed",
                extra=_log_fields(job_id, job.status, job.attempts, duration),
            )
            raise  # tell RQ it failed, so RQ schedules the retry

        job.status = JobStatus.completed
        job.finished_at = datetime.now(timezone.utc)
        job.error = None  # clear any error from an earlier failed attempt
        session.commit()
        duration = _seconds_since(job.started_at)
        JOBS_PROCESSED.labels("completed").inc()
        JOB_PROCESSING_SECONDS.observe(duration)
        logger.info(
            "job completed",
            extra=_log_fields(job_id, job.status, job.attempts, duration),
        )


def _retries_left() -> int:
    """How many retries RQ will still make for the job being processed."""
    rq_job = get_current_job()  # None when called outside a worker (e.g. tests)
    return (rq_job.retries_left or 0) if rq_job else 0


def _seconds_since(start: datetime) -> float:
    return (datetime.now(timezone.utc) - start).total_seconds()


def _log_fields(job_id: str, status: JobStatus, attempt: int, seconds: float) -> dict:
    # The extra= fields JsonFormatter puts on the log line (see app/logging_config.py).
    return {
        "job_id": job_id,
        "status": status,
        "attempt": attempt,
        "duration_ms": round(seconds * 1000, 2),
    }

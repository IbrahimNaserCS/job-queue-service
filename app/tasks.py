"""The function a worker runs for each job it takes off the queue."""

import logging
import uuid
from datetime import datetime, timezone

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

        # Mark it as started, and commit so GET /jobs shows "processing" right away.
        job.status = JobStatus.processing
        job.started_at = datetime.now(timezone.utc)
        job.attempts += 1
        session.commit()

        job.result = analyze(job.text, job.top_n)
        job.status = JobStatus.completed
        job.finished_at = datetime.now(timezone.utc)
        session.commit()
        logger.info("job %s completed", job_id)

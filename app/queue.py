"""The job queue: a list in Redis, managed by RQ.

The API puts job IDs on it (producer); workers take them off (consumer).
"""

import uuid

from redis import Redis
from rq import Queue

from app.config import QUEUE_NAME, REDIS_URL

redis_conn = Redis.from_url(REDIS_URL)
queue = Queue(QUEUE_NAME, connection=redis_conn)


def enqueue_job(job_id: uuid.UUID) -> None:
    # Only the ID goes on the queue; the worker loads the job itself from Postgres.
    # The function is named by its import path, so the API never imports worker code.
    queue.enqueue("app.tasks.process_job", str(job_id))

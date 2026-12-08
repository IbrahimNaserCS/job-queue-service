"""The job queue: a list in Redis, managed by RQ.

The API puts job IDs on it (producer); workers take them off (consumer).
"""

import uuid

from redis import Redis
from rq import Queue, Retry

from app.config import QUEUE_NAME, REDIS_URL

# If Redis is unreachable, give up connecting after 2s instead of hanging.
redis_conn = Redis.from_url(REDIS_URL, socket_connect_timeout=2)
queue = Queue(QUEUE_NAME, connection=redis_conn)


def enqueue_job(job_id: uuid.UUID) -> None:
    # Only the ID goes on the queue; the worker loads the job itself from Postgres.
    # The function is named by its import path, so the API never imports worker code.
    queue.enqueue(
        "app.tasks.process_job",
        str(job_id),
        job_timeout=30,  # RQ stops the job if it runs longer than 30 seconds
        retry=Retry(max=2, interval=[2, 5]),  # on error, retry after 2s, then 5s
    )

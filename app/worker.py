"""Worker entrypoint. Run with: python -m app.worker

Waits for job IDs on the Redis queue and runs process_job for each, forever.
"""

from rq import SimpleWorker

from app.logging_config import setup_logging
from app.queue import queue, redis_conn


def main() -> None:
    setup_logging()
    # SimpleWorker runs each job inside this process. (RQ's default Worker
    # starts a new child process per job; Layer 6 explains why we avoid that.)
    worker = SimpleWorker([queue], connection=redis_conn)
    # with_scheduler: also run the scheduler that re-queues retries when they are due
    worker.work(with_scheduler=True)


if __name__ == "__main__":
    main()

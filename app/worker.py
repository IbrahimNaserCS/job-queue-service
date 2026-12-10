"""Worker entrypoint. Run with: python -m app.worker

Waits for job IDs on the Redis queue and runs process_job for each, forever.
"""

from prometheus_client import start_http_server
from rq import SimpleWorker

from app.logging_config import setup_logging
from app.queue import queue, redis_conn


def main() -> None:
    setup_logging()
    # Serve this worker's metrics at :9100/metrics (in a background thread).
    # Each worker replica has its own counters; Prometheus scrapes every replica.
    start_http_server(9100)
    # SimpleWorker runs each job inside THIS process, so the metrics process_job
    # updates are the same ones served on :9100. RQ's default Worker runs each job
    # in a short-lived child process, whose counter updates would die with it.
    worker = SimpleWorker([queue], connection=redis_conn)
    # with_scheduler: also run the scheduler that re-queues retries when they are due
    worker.work(with_scheduler=True)


if __name__ == "__main__":
    main()

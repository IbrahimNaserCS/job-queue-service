"""Load test: submit N jobs, wait until all are finished, report throughput and latency.

Run with the full stack up (docker compose up -d), e.g.:
    python scripts/loadtest.py --jobs 500 --size 50000
"""

import argparse
import random
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import httpx

WORDS = ["queue", "worker", "redis", "postgres", "job", "retry", "the", "a", "fast", "slow"]


def make_text(size: int) -> str:
    words = [random.choice(WORDS) for _ in range(size // 4)]  # ~5 chars per word incl. space
    return " ".join(words)[:size]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--jobs", type=int, default=500)
    parser.add_argument("--size", type=int, default=50_000, help="characters of text per job")
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--concurrency", type=int, default=20, help="requests in flight at once")
    args = parser.parse_args()
    text = make_text(args.size)

    with httpx.Client(base_url=args.url, timeout=30) as client, ThreadPoolExecutor(
        args.concurrency
    ) as pool:

        def submit(_: int) -> str:
            response = client.post("/jobs", json={"text": text})
            response.raise_for_status()
            return response.json()["id"]

        def fetch(job_id: str) -> dict:
            return client.get(f"/jobs/{job_id}").json()

        start = time.perf_counter()
        ids = list(pool.map(submit, range(args.jobs)))  # 20 submits at a time
        print(f"submitted {len(ids)} jobs in {time.perf_counter() - start:.1f}s")

        # Poll until every job has finished. Only re-check the ones still unfinished.
        finished = {}
        while len(finished) < len(ids):
            time.sleep(0.5)
            unfinished = [i for i in ids if i not in finished]
            for job in pool.map(fetch, unfinished):
                if job["status"] in ("completed", "failed"):
                    finished[job["id"]] = job

    # Use the server's own timestamps, so polling every 0.5s doesn't blur the numbers.
    jobs = list(finished.values())
    created = [datetime.fromisoformat(j["created_at"]) for j in jobs]
    done = [datetime.fromisoformat(j["finished_at"]) for j in jobs]
    latencies = [(d - c).total_seconds() for c, d in zip(created, done)]
    elapsed = (max(done) - min(created)).total_seconds()

    print(f"throughput:  {len(jobs) / elapsed:.1f} jobs/s  ({len(jobs)} jobs in {elapsed:.1f}s)")
    print(f"latency p50: {statistics.median(latencies):.2f}s  (submitted -> finished)")
    print(f"latency p95: {statistics.quantiles(latencies, n=20)[18]:.2f}s")
    print(f"failed:      {sum(j['status'] == 'failed' for j in jobs)}")


if __name__ == "__main__":
    main()

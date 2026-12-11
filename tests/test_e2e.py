"""End-to-end: the API, Redis, a real RQ worker and Postgres, working together.

test_api.py checks the API alone; test_tasks.py calls process_job directly.
This is the only test where a job takes the real path: API → queue → worker → DB.
"""

from rq import SimpleWorker

from app.queue import redis_conn


def run_worker_until_queue_is_empty(queue):
    # burst=True: process everything in the queue, then return instead of
    # waiting forever. Runs in this process, so the test can wait for it.
    SimpleWorker([queue], connection=redis_conn).work(burst=True)


def test_submitted_jobs_are_processed_by_a_worker(client, job_queue):
    texts = ["the cat and the hat", "to be or not to be", "a b a"]
    ids = [client.post("/jobs", json={"text": t, "top_n": 1}).json()["id"] for t in texts]
    assert job_queue.count == 3  # all three are waiting in Redis

    run_worker_until_queue_is_empty(job_queue)

    assert job_queue.count == 0
    jobs = [client.get(f"/jobs/{job_id}").json() for job_id in ids]
    assert [job["status"] for job in jobs] == ["completed"] * 3
    assert [job["result"]["top_words"][0] for job in jobs] == [
        {"word": "the", "count": 2},
        {"word": "to", "count": 2},
        {"word": "a", "count": 2},
    ]
    assert all(job["attempts"] == 1 and job["error"] is None for job in jobs)

import uuid

import pytest
import redis
from prometheus_client import REGISTRY


def submit(client, text="the cat and the hat", top_n=10):
    return client.post("/jobs", json={"text": text, "top_n": top_n})


def test_submit_saves_pending_job_and_queues_it(client, job_queue):
    resp = submit(client)

    assert resp.status_code == 202
    body = resp.json()
    assert resp.headers["location"] == f"/jobs/{body['id']}"
    assert body["status"] == "pending"
    assert body["result"] is None
    assert "text" not in body  # JobResponse never echoes the input back
    # Exactly one message was queued, and it carries only the job ID.
    assert job_queue.count == 1
    assert job_queue.jobs[0].args == (body["id"],)


def test_submit_returns_503_and_marks_job_failed_when_queue_is_down(client, monkeypatch):
    def queue_down(job_id):
        raise redis.ConnectionError("Redis is down")

    monkeypatch.setattr("app.main.enqueue_job", queue_down)

    resp = submit(client)

    assert resp.status_code == 503
    jobs = client.get("/jobs").json()["items"]
    assert len(jobs) == 1  # the row was saved before the enqueue failed...
    assert jobs[0]["status"] == "failed"  # ...so it's marked failed, not left pending
    assert jobs[0]["error"] == "failed to enqueue job"


@pytest.mark.parametrize(
    "payload",
    [
        {"text": "", "top_n": 5},           # empty text
        {"text": "hello", "top_n": 0},      # top_n below minimum
        {"text": "hello", "top_n": 101},    # top_n above maximum
        {"text": "x" * 100_001},            # text too long
        {"top_n": 5},                       # text missing
    ],
)
def test_submit_rejects_invalid_input(client, job_queue, payload):
    assert client.post("/jobs", json=payload).status_code == 422
    assert job_queue.count == 0  # invalid input never reaches the queue


def test_get_job(client):
    job_id = submit(client).json()["id"]

    resp = client.get(f"/jobs/{job_id}")

    assert resp.status_code == 200
    assert resp.json()["id"] == job_id


def test_get_unknown_job_returns_404(client):
    assert client.get(f"/jobs/{uuid.uuid4()}").status_code == 404


def test_get_malformed_id_returns_422(client):
    assert client.get("/jobs/12345").status_code == 422


def test_list_is_newest_first_and_paginated(client):
    ids = [submit(client, f"job {i}").json()["id"] for i in range(3)]

    first = client.get("/jobs", params={"limit": 2}).json()
    second = client.get("/jobs", params={"limit": 2, "offset": 2}).json()

    assert [j["id"] for j in first["items"]] == [ids[2], ids[1]]
    assert [j["id"] for j in second["items"]] == [ids[0]]
    assert (first["limit"], first["offset"]) == (2, 0)


def test_list_filters_by_status(client):
    submit(client)

    pending = client.get("/jobs", params={"status": "pending"}).json()["items"]
    completed = client.get("/jobs", params={"status": "completed"}).json()["items"]

    assert len(pending) == 1
    assert completed == []  # no worker has processed it


def test_list_rejects_limit_over_100(client):
    assert client.get("/jobs", params={"limit": 500}).status_code == 422


def test_health_returns_ok(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_returns_ok_when_postgres_and_redis_are_up(client):
    response = client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"postgres": "ok", "redis": "ok"}}


def test_ready_returns_503_when_redis_is_down(client, monkeypatch):
    def broken_ping():
        raise redis.ConnectionError("redis is down")

    monkeypatch.setattr("app.main.redis_conn.ping", broken_ping)

    response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "error", "checks": {"postgres": "ok", "redis": "error"}}


# Metrics are global counters that keep growing across tests, so each test
# compares the value before and after, instead of expecting an exact number.
def metric(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0


def test_submit_counts_a_submitted_job(client):
    before = metric("jobs_submitted_total")

    submit(client)

    assert metric("jobs_submitted_total") == before + 1


def test_enqueue_failure_is_counted(client, monkeypatch):
    def queue_down(job_id):
        raise redis.ConnectionError("redis is down")

    monkeypatch.setattr("app.main.enqueue_job", queue_down)
    before = metric("jobs_enqueue_failures_total")

    submit(client)

    assert metric("jobs_enqueue_failures_total") == before + 1


def test_requests_are_counted_by_route_template_not_raw_path(client):
    labels = {"method": "GET", "route": "/jobs/{job_id}", "status": "404"}
    before = metric("http_requests_total", **labels)

    client.get(f"/jobs/{uuid.uuid4()}")
    client.get(f"/jobs/{uuid.uuid4()}")

    # Two different IDs, one shared counter.
    assert metric("http_requests_total", **labels) == before + 2


def test_metrics_endpoint_exposes_prometheus_text(client):
    response = client.get("/metrics")

    assert response.status_code == 200
    assert "jobs_submitted_total" in response.text

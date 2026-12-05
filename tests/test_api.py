import uuid

import pytest


def submit(client, text="the cat and the hat", top_n=10):
    return client.post("/jobs", json={"text": text, "top_n": top_n})


def test_submit_returns_completed_job(client):
    resp = submit(client, "the cat and the hat", top_n=1)

    assert resp.status_code == 201
    body = resp.json()
    assert resp.headers["location"] == f"/jobs/{body['id']}"
    assert body["status"] == "completed"
    assert body["result"]["top_words"] == [{"word": "the", "count": 2}]
    assert "text" not in body  # JobResponse never echoes the input back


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
def test_submit_rejects_invalid_input(client, payload):
    assert client.post("/jobs", json=payload).status_code == 422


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

    completed = client.get("/jobs", params={"status": "completed"}).json()["items"]
    pending = client.get("/jobs", params={"status": "pending"}).json()["items"]

    assert len(completed) == 1
    assert pending == []


def test_list_rejects_limit_over_100(client):
    assert client.get("/jobs", params={"limit": 500}).status_code == 422

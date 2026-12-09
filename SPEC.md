# Job Queue Service: Implementation Spec

This document is the contract for the build. Implementation follows it exactly.
Any deviation is agreed with the owner first and written here *before* code changes.

## 1. Goal

A small async job-processing service that demonstrates messaging queues, background
workers, containerized infra, failure handling, observability, and testing.
Clients submit word-frequency jobs over REST; jobs are queued in Redis, processed by
independent RQ workers, and tracked in PostgreSQL.

**Non-goals:** frontend, auth, Kubernetes, managed cloud services (RDS/ElastiCache/SQS), Alembic migrations, Grafana,
Celery, async SQLAlchemy, multiple job types.

## 2. Stack

| Concern | Choice |
|---|---|
| Language | Python 3.11 |
| API | FastAPI + Uvicorn, Pydantic v2 models |
| DB | PostgreSQL 17 via SQLAlchemy 2.0 (sync, ORM) + psycopg 3 |
| Queue | Redis 7 + RQ (`SimpleWorker`, scheduler enabled for retries) |
| Metrics | `prometheus_client`, Prometheus container |
| Logging | stdlib `logging` + small custom JSON formatter |
| Tests | pytest, FastAPI `TestClient` (httpx) |
| Infra | Docker, Docker Compose, GitHub Actions |
| Packaging | `requirements.txt`, versions pinned to latest at implementation time |

Allowed dependencies (nothing else without agreement): `fastapi`, `uvicorn[standard]`,
`sqlalchemy`, `psycopg[binary]`, `redis`, `rq`, `prometheus-client`, `httpx`, `pytest`.

## 3. Architecture

```
client ──HTTP──▶ api (FastAPI) ──1. INSERT pending, COMMIT──▶ postgres
                    │                                            ▲
                    └──2. enqueue(job_id)──▶ redis ──▶ worker ×N ─┘
                                                     (process_job)
prometheus ──scrapes──▶ api:8000/metrics, worker:9100/metrics (each replica)
```

- **Postgres is the source of truth** for job state. Redis/RQ is only the transport;
  RQ's own job status is never exposed to clients.
- **Only `job_id` goes on the queue.** The worker loads input from Postgres.
- **Commit before enqueue**, so a worker can never receive an ID whose row isn't visible yet.

### Job lifecycle

```
pending ──worker picks up──▶ processing ──success──▶ completed
   ▲                              │
   └──── exception, retries left ─┤
                                  └──── exception, no retries left ──▶ failed
pending ──enqueue fails in API──▶ failed
```

## 4. Repository layout

```
app/
  __init__.py
  config.py          env-var settings (plain os.environ, no pydantic-settings)
  db.py              engine, SessionLocal, Base, get_session dependency
  models.py          Job ORM model + JobStatus enum
  schemas.py         Pydantic request/response models
  wordfreq.py        pure workload function (DONE in Layer 1)
  queue.py           Redis connection + RQ Queue + enqueue_job()
  tasks.py           process_job(job_id): the function RQ executes
  worker.py          worker entrypoint: logging, metrics server, SimpleWorker
  main.py            FastAPI app, routes, request-logging middleware, startup
  logging_config.py  JSON formatter + setup_logging()
  metrics.py         all Prometheus metric objects (single place)
tests/
  conftest.py        fixtures: DB cleanup, test Redis queue, TestClient
  test_wordfreq.py   (DONE)
  test_api.py
  test_tasks.py
  test_e2e.py
scripts/
  loadtest.py        submit N jobs, measure throughput + latency
Dockerfile
docker-compose.yml
prometheus.yml
.github/workflows/ci.yml
requirements.txt
pytest.ini
README.md
SPEC.md
```

No other modules: no repository/service layers, no base classes, no plugin systems.

## 5. Configuration (env vars)

| Var | Default (host dev/tests) | In Compose |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg://jobs:jobs@localhost:5433/jobs` | host `postgres` |
| `REDIS_URL` | `redis://localhost:6379/0` | host `redis` |
| `QUEUE_NAME` | `jobs` | |
| `LOG_LEVEL` | `INFO` | |
| `WORKER_METRICS_PORT` | `9100` | |

## 6. Data model: table `jobs`

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | generated in app (`uuid4`) |
| `status` | varchar + CHECK | `pending`/`processing`/`completed`/`failed` |
| `text` | TEXT not null | job input |
| `top_n` | INT not null | |
| `result` | JSONB null | output of `analyze()` |
| `error` | TEXT null | last error message |
| `attempts` | INT not null default 0 | incremented when processing starts |
| `created_at` | timestamptz not null default now() | |
| `started_at` | timestamptz null | set on each attempt start |
| `finished_at` | timestamptz null | set on completed/failed |

Index: `ix_jobs_created_at` on `created_at` (list endpoint orders by it).
Tables are created with `Base.metadata.create_all` on API startup only (the worker only
touches the DB after the API has inserted a job, so it cannot run before the table exists).

## 7. API contract

Response model `JobResponse` (used everywhere; input `text` is never echoed back):
`id, status, top_n, result, error, attempts, created_at, started_at, finished_at`.

| Method & path | Request | Success | Errors |
|---|---|---|---|
| `POST /jobs` | `{"text": str 1..100_000 chars, "top_n": int 1..100 = 10}` | **202** `JobResponse` (status `pending`), `Location: /jobs/{id}` | 422 validation; **503** if enqueue fails (row marked `failed`, `error="failed to enqueue job"`) |
| `GET /jobs/{id}` | | 200 `JobResponse` | 404 not found; 422 malformed UUID |
| `GET /jobs` | query `status` (optional enum), `limit` 1..100 = 20, `offset` ≥0 = 0 | 200 `{"items": [JobResponse], "limit", "offset"}`, newest first | 422 |
| `GET /health` | | 200 `{"status": "ok"}`: liveness, checks nothing external | |
| `GET /ready` | | 200 `{"status":"ok","checks":{"postgres":"ok","redis":"ok"}}` | 503 same shape with `"error"` for failed checks |
| `GET /metrics` | | Prometheus text format | |

No total count in list responses (avoids `COUNT(*)` on every page; documented tradeoff).

## 8. Worker behavior

Entrypoint `python -m app.worker`: configure JSON logging, start
`prometheus_client.start_http_server(WORKER_METRICS_PORT)`, run
`SimpleWorker([queue]).work(with_scheduler=True)`.

- **Why `SimpleWorker`:** the default RQ worker forks a child per job; metric increments in
  the child die with it. `SimpleWorker` runs jobs in-process so metrics persist.
  Tradeoff: a job that crashes the interpreter takes the worker down (Compose restarts it).
- **Enqueue options:** `job_timeout=30`, `retry=Retry(max=2, interval=[2, 5])`.

`process_job(job_id)` in `app/tasks.py`:
1. Load row. Missing → log error, return. Status `completed` → log "duplicate delivery,
   skipping", return (**idempotency guard**).
2. Set `processing`, `started_at=now()`, `attempts += 1`, commit.
3. `result = analyze(text, top_n)`.
4. Success: `completed`, `result`, `finished_at`, clear `error`, commit; record metrics.
5. Exception: record `error`. If `rq.get_current_job().retries_left` > 0 → status
   `pending` (retry scheduled), else `failed` + `finished_at`. Commit, record metrics,
   **re-raise** so RQ applies its retry policy.

### Failure matrix (also goes in README)

| Failure | Behavior |
|---|---|
| Redis down at submit | 503, row marked `failed`, counted in `jobs_enqueue_failures_total` |
| Exception during processing | retried up to 2× with 2s/5s delay, then `failed` |
| Job runs > 30s | RQ kills it → treated as exception → retry/fail |
| Same job delivered twice | second run sees `completed` and skips |
| Same job delivered twice *concurrently* | **known limitation**: both runs pass the `completed` check (check-then-act race) and both process it; harmless because results are deterministic. Fix: atomic claim (`UPDATE ... WHERE status='pending'`). |
| Worker hard-crashes mid-job | Row stays `processing` until RQ notices: the worker's heartbeat expires (~60s) and registry cleanup (every 10 min) marks the job abandoned. If retries remain, RQ retries it and another worker completes it. **Known limitation:** if no retries remain, RQ marks it failed in Redis but the row stays `processing`. Fix (out of scope): reaper that fails/re-enqueues rows `processing` longer than the timeout. |
| Permanent error (e.g. bad input) | retried anyway (all exceptions are retried), then `failed`. Improvement: classify exceptions and only retry transient ones. |
| API crashes between commit and enqueue | **known limitation**: row stays `pending` forever. Fix: transactional outbox. |
| Postgres down at submit | 500 (insert fails), nothing enqueued |

## 9. Observability

**Logs:** one JSON object per line: `ts, level, logger, msg` + extras passed via `extra=`:
`job_id, status, attempt, duration_ms, method, path, status_code`. API middleware logs
one line per request; Uvicorn access log disabled to avoid duplicates.

**Metrics** (all defined in `app/metrics.py`):

| Metric | Type | Labels | Emitted by |
|---|---|---|---|
| `http_requests_total` | Counter | `method, route, status` | api |
| `http_request_duration_seconds` | Histogram | `method, route` | api |
| `jobs_submitted_total` | Counter | | api |
| `jobs_enqueue_failures_total` | Counter | | api |
| `jobs_processed_total` | Counter | `outcome` = completed/failed/retried | worker |
| `job_processing_seconds` | Histogram | | worker (started→finished) |
| `job_queue_wait_seconds` | Histogram | | worker (created→started, first attempt) |

`route` uses the route template (`/jobs/{id}`), not the raw path, to avoid label explosion.
Prometheus discovers all worker replicas via `dns_sd_configs` on Compose service name
`worker` (port 9100), so `--scale worker=N` works without config changes.

## 10. Docker

- **Dockerfile:** `python:3.11-slim`, install requirements, copy `app/`, run as non-root user.
  One image is used for both api and worker.
- **Compose services:**
  - `postgres` (17-alpine, `pg_isready` healthcheck, named volume, published on host port **5433** (5432 is taken by a local Homebrew Postgres))
  - `redis` (7-alpine, `redis-cli ping` healthcheck, port 6379 exposed)
  - `api` (`uvicorn app.main:app`, port 8000, `depends_on` healthy postgres + redis)
  - `worker` (`python -m app.worker`, no published ports so it can scale, `restart: unless-stopped`)
  - `prometheus` (port 9090, mounts `prometheus.yml`)

## 11. Testing

Tests run on the host venv against Compose's Postgres + Redis (`docker compose up -d postgres redis`).
Tests use Redis DB 1 and truncate `jobs` between tests.

- `test_api.py`: submit → 202 + pending row + job in queue; validation 422s (empty text,
  top_n 0/101, oversize text); get 404; list filter + pagination + ordering; health;
  ready; enqueue failure → 503 + row `failed` (monkeypatch enqueue to raise).
- `test_tasks.py`: `process_job` directly → completed with result; missing ID no-op;
  already-completed skip; `analyze` raising with no retries left → `failed` + error.
- `test_e2e.py`: submit via API, run `SimpleWorker(...).work(burst=True)` in-process,
  GET → completed with correct result.

**CI** (`.github/workflows/ci.yml`): on push/PR, Postgres + Redis service containers,
Python 3.11, `pip install -r requirements.txt`, `pytest`.

## 12. Load test

`scripts/loadtest.py --jobs 500 --size 50000`: submits N jobs of the given text size,
polls until all are terminal, prints throughput (jobs/s), p50/p95 end-to-end latency,
and the failure count. Run with `--scale worker=1` vs `3`, and record real numbers and the
machine they ran on in the README. **Only measured numbers go on the resume.**

## 13. Build plan

Each layer ends runnable and tested; the owner commits after each.

| Layer | Delivers | Done when |
|---|---|---|
| 1 ✅ | `wordfreq.py` + tests | `pytest` green |
| 2 | FastAPI + Pydantic + SQLAlchemy; Postgres via `docker run`; **processes synchronously inside POST** (temporary, to show why queues exist) | POST/GET/list work against real Postgres; API tests green |
| 3 | Dockerfile + Compose (postgres, api) | `docker compose up` serves the API |
| 4 | Redis + RQ: `queue.py`, `tasks.py`, `worker.py`; POST becomes 202/pending | jobs complete via worker; `--scale worker=3` distributes them |
| 5 | Failure handling: enqueue-failure 503, retries, timeout, idempotency guard | failure-path tests green; matrix in §8 holds |
| 6 | JSON logging, `/health`, `/ready`, metrics, Prometheus container | metrics visible at :9090 for api + all workers |
| 7 | `test_e2e.py`, CI workflow, load test, README | CI green; README complete with real numbers |
| 8 | AWS: CI builds and pushes the image to **ECR**; the Compose stack runs on one **EC2** instance (free tier) | image in ECR from a CI run; API reachable at the EC2 public address; instance stopped afterwards and billing alert set |

## 14. README outline

Overview · Architecture diagram · Job lifecycle · Design decisions & tradeoffs (from §3, §7,
§8) · Failure matrix · Setup & run · Example `curl` requests · Running tests · Metrics &
example PromQL · Load-test results · Known limitations & next steps (reaper, outbox
pattern, queue-depth gauge, migrations, auth) · Likely interview questions.

## 15. Decisions log

| Decision | Rejected alternative | Why |
|---|---|---|
| RQ | Celery, Kafka | Minimal surface area; Celery's features unneeded; Kafka is a log, not a task queue |
| Postgres as state source of truth | RQ job status in Redis | Durable, queryable, and survives Redis data loss |
| Enqueue ID only | Enqueue full text | Small messages, single copy of input |
| Sync SQLAlchemy | async SQLAlchemy | Workers are sync; FastAPI runs sync routes in a threadpool; less complexity |
| `create_all` | Alembic | One table, no schema evolution yet; noted as limitation |
| Mark failed on enqueue error | Transactional outbox | Outbox is the real fix but overkill here; discussed in README |
| `SimpleWorker` | Forking worker + multiprocess metrics | Metrics correctness with far less machinery |
| One EC2 instance running Compose | ECS/EKS, RDS, ElastiCache | Same stack as local, so nothing new to explain in the code; ~$0 on free tier; managed services noted as next steps |
| Real Postgres/Redis in tests | SQLite + fakeredis | Tests exercise real JSONB, constraints and RQ behavior |

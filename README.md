# Async Job Queue Service

[![CI](https://github.com/IbrahimNaserCS/job-queue-service/actions/workflows/ci.yml/badge.svg)](https://github.com/IbrahimNaserCS/job-queue-service/actions/workflows/ci.yml)

This service is an asynchronous job queue. Jobs are placed into the queue through a REST API and processed asynchronously by a number of workers. The actual workload is analyzing a string and calculating statistics on that string, such as total words, unique words, and the top N most frequent words. The status and details of a job are stored in a Postgres database. 

The stack is Python, FastAPI, SQLAlchemy, Docker Compose, pytest, GitHub Actions, PostgreSQL, Redis + RQ, and Prometheus.

## Architecture

```
client ──1. POST /jobs──▶ api ──2. save job ("pending")──▶ postgres
  ▲                        │                                 ▲
  └───── 202 + job ID ─────┤                                 │  5. load job, check status,
                           │                                 │     save result ("completed")
                           └──3. enqueue job ID──▶ redis     │
                                                     │       │
                                     4. take next ID ▼       │
                                                  worker ×N ─┘

prometheus ──every 5s, pulls /metrics──▶ api (:8000) + each worker (:9100)
```

- POST /jobs returns a 202 because the job is not actually completed by the time that response is given. The 202 is simply an acknowlegement that the job is now pending.
- The source of truth is Postgres. It is durable and queryable. RQ has its own bookkeeping in Redis, but that is only used to run the queue.
- Only the job ID goes on the queue. The workers can look into the database, further showing how the database is the source of truth.
- You scale the workers using docker compose.

### Job lifecycle

```
                  worker takes it
POST /jobs ──▶ pending ─────────────────▶ processing ──success──────────────────▶ completed
                 │  ▲                        │
                 │  └──error, retries left───┤
                 │                           └──error, no retries left──▶ failed
                 │                                                          ▲
                 └──Redis down at submit (503)──────────────────────────────┘
```

## Quick start

Requires Docker.

```bash
docker compose up -d --build --scale worker=3
```

| Service | URL |
|---|---|
| API docs (Swagger UI) | http://localhost:8000/docs |
| Prometheus | http://localhost:9090 |

```bash
# Submit a job (returns 202 with the job's ID and status "pending")
curl -s -X POST localhost:8000/jobs -H 'content-type: application/json' \
  -d '{"text": "to be or not to be, that is the question", "top_n": 3}'

# Check on it
curl -s localhost:8000/jobs/<id>
# {"id": "...", "status": "completed", "attempts": 1,
#  "result": {"total_words": 10, "unique_words": 8,
#             "top_words": [{"word": "to", "count": 2}, {"word": "be", "count": 2}, ...]}, ...}

# List recent jobs, optionally filtered by status
curl -s 'localhost:8000/jobs?status=completed&limit=5'
```

## API

| Endpoint | Success | Errors |
|---|---|---|
| `POST /jobs` `{"text": 1..100000 chars, "top_n": 1..100 = 10}` | **202** + `Location` header, status `pending` | 422 invalid input; **503** if the queue is unavailable |
| `GET /jobs/{id}` | 200 | 404 not found; 422 malformed ID |
| `GET /jobs?status=&limit=&offset=` | 200, newest first | 422 |
| `GET /health` | 200: the process is alive (checks nothing external) | |
| `GET /ready` | 200: Postgres and Redis are reachable | 503, with which check failed |
| `GET /metrics` | Prometheus metrics | |

## Design decisions

| Decision | Alternative | Why |
|---|---|---|
| RQ | Celery, Kafka | Celery has extra features we do not need. Kafka is an event log, which is not what we needed. RQ is light and sufficient. |
| Postgres as the source of truth | RQ's job status in Redis | Postgres is durable and queryable with SQL. |
| Queue only the job ID | queue the whole text | Keeps messages small. |
| Commit to Postgres before enqueueing | enqueue first | A worker will never get an ID that is not in the database. |
| `SimpleWorker` | RQ's default forking worker | Jobs run in the worker's own process, so the metrics they update aren't lost in a short-lived child process. The tradeoff is that a job that crashes the process takes down the whole worker (Docker restarts it). |
| Real Postgres/Redis in tests | SQLite, fakeredis | Fakes do not behave like the real thing. |

## Reliability

RQ supports at-least-once delivery. This ensures that all jobs are given to a worker. It is possible that multiple workers might get the same job one after another. However, the work is idempotent, and so this is not an issue. Workers check status before starting a job, and will skip if that job is already completed. Duplicates can happen if a worker crashes before the job is recorded as finished. The job will be given to another worker. 

| Failure | What happens |
|---|---|
| Redis is down when a job is submitted | The user gets a 503 error and is told to try again. The job is marked as failed. |
| An error happens while processing | Jobs get 2 retries. If a job fails and has retries, it is put back on the queue eventually. If there are no more retries, it is marked as failed. |
| A job runs longer than 30 seconds | RQ stops the job if it takes longer than the timeout of 30s. This goes through the same path as a failed job. |
| The same job is delivered twice | Nothing, the worker sees that it is completed and just skips. |
| A worker is killed mid-job | The job is left as processing. The heartbeat stops being sent and so RQ gives it to another worker. |

### Known limitations

- The API can crash between a commit to the database and an enqueue into Redis. This leaves the job in the database with a pending status. There are two ways that this can be fixed. Firstly is through a reaper that looks in the database for these kinds of jobs which are stuck pending and places them back on the queue. Another is an outbox table that mentions that the job needs to be enqueued. 
- A worker can be killed with no retries left. This job is stuck in processing. RQ notices that the heartbeat is no longer being recieved. Another worker will mark it as abandoned. This is another place the reaper can be useful. It can look for jobs that are stuck in processing.
- Every error is retried, even permanent ones. Retrying transient errors is fine since they will probably get fixed between tries. Permanent errors, like an invalid `top_n` will never succeed. This can be solved by having two classes of errors. Permanent errors just instantly fail with no retries.
- Two workers might get the same job at the same time. This can happen if the same job ID ends up on the queue twice. Both see that the status is pending and thus run the work on it. This is harmless since `analyze()` is deterministic and given the same input will always give the same output. This can be fixed by both checking the status and claiming it in the same SQL query.

## Observability

**Logs**

The logs are in JSON format. This is much better than plain text because it allows us to do things like filtering.

**Health checks**

/health just tells you if the API is alive. If this fails, the API should be restarted. /ready on the other hand checks that both Postgres and Redis are up. If this fails, the platform should stop sending traffic to the API until it recovers, without restarting it, since a restart can't fix Postgres or Redis being down.

**Metrics**

| Metric | Type | From |
|---|---|---|
| `http_requests_total{method,route,status}` | counter | API |
| `http_request_duration_seconds{method,route}` | histogram | API |
| `jobs_submitted_total` | counter | API |
| `jobs_enqueue_failures_total` | counter | API |
| `jobs_processed_total{outcome}` (completed / retried / failed) | counter | workers |
| `job_processing_seconds` | histogram | workers |
| `job_queue_wait_seconds` (submitted → first picked up) | histogram | workers |

- Requests are labeled by route template so that the cardinality is kept manageable.
- It finds every worker by asking the Docker DNS for all containers with the name "worker".

## Load test

The load test script works by submitting the jobs across 20 threads. This is a more accurate representation of real world conditions. It polls the jobs, checking their statuses to either be completed or failed. For the actual timing, it uses the `created_at` and `finished_at` timestamps that are in the database. This allows us to not need to use a stop watch, giving us more accurate timing. Due to the sleeping 0.5s, a stopwatch could be thrown off.

500 jobs of 50,000 characters each, two runs per setup, on an Apple M1 with 8 GB RAM
(Docker: 8 CPUs, 4 GB):

| | 1 worker | 3 workers | Change |
|---|---|---|---|
| Throughput | 124–128 jobs/s | 223–252 jobs/s | ~1.9× higher |
| Latency p50 (submitted → finished) | 1.39–1.48 s | 0.28–0.36 s | ~4.5× lower |
| Latency p95 | 2.33–2.37 s | 0.39–0.45 s | ~5.5× lower |
| Failed jobs | 0 | 0 | |

The bottleneck moved from the number of workers to job submission itself. The workers spent most of the time just waiting around for jobs to come in. Once they did, the work was completed very fast.

```bash
docker compose up -d --scale worker=3
.venv/bin/python scripts/loadtest.py --jobs 500 --size 50000
```

## Running the tests

Tests run against the real Postgres and Redis from Compose (they use a separate Redis
database, and empty the `jobs` table before each test).

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
docker compose up -d postgres redis
.venv/bin/pytest
```

- `test_wordfreq.py`: the analysis function
- `test_api.py`: endpoints, validation, the 503 path, health/ready, metrics
- `test_tasks.py`: the worker logic: success, missing job, duplicate skip, retry vs. fail
- `test_e2e.py`: API → Redis → a real RQ worker → Postgres, end to end

CI runs the full suite on every push, with Postgres and Redis as service containers.
On pushes to `main`, once the tests pass, it builds the Docker image and pushes it to AWS ECR.

## Deployment (AWS)

Upon pushing to main, GitHub Actions runs the tests and then pushes the image to ECR. From there, the EC2 server pulls the image and runs Compose to start it up. EC2 and Compose are used to mirror the local stack, and it is nearly free. The trade-off is a single point of failure; moving to ECS and RDS would be the next step.

```
git push ─▶ GitHub Actions: pytest ─▶ docker build ─▶ push to ECR (tags: <commit sha>, latest)
                                                              │
                                   EC2 (t3.small, Ubuntu) ◀───┘ docker compose pull
                                   api, worker, postgres, redis, prometheus
```

On the server, `docker-compose.prod.yml` is layered on top of `docker-compose.yml`: the api and
worker pull the ECR image instead of building, and Postgres/Redis aren't exposed. The image
address goes in a `.env` file on the server only:

```bash
# one-time setup (Docker, AWS CLI, git clone) omitted; then:
REGISTRY=<account>.dkr.ecr.us-east-2.amazonaws.com
aws ecr get-login-password --region us-east-2 | docker login --username AWS --password-stdin $REGISTRY
echo "IMAGE=$REGISTRY/job-queue-service:latest" > .env
docker compose -f docker-compose.yml -f docker-compose.prod.yml pull
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

To roll back, set `IMAGE` in `.env` to an earlier `:<commit sha>` tag and run `up -d` again.

### Security

- The GitHub key only allows for pushing the image to one specific ECR repository. The worst case is someone could push malicious images, nothing more.
- The EC2 server pulls from ECR without a key because it has a role that lets it do that. The role provides only temporary credentials, there are no keys stored on the server.
- The security group only exposes ports 22, 8000, and 9090, and only to my IP, so nobody else can connect.
- Postgres and Redis are not exposed at all. The prod override removes their ports, so only the api and worker can reach them inside Compose's network.
- I am on a free plan with the zero spend budget and I stopped the instance.

## Project layout

```
app/
  main.py            API routes, request-logging/metrics middleware, health checks
  models.py          the jobs table (SQLAlchemy)
  schemas.py         request/response shapes (Pydantic)
  db.py              database engine and sessions
  queue.py           Redis connection and enqueue_job()
  tasks.py           process_job(): what a worker runs for each job
  worker.py          worker entrypoint (logging, metrics server, SimpleWorker)
  wordfreq.py        the workload: word-frequency analysis
  logging_config.py  JSON log formatter
  metrics.py         all Prometheus metrics
  config.py          settings from environment variables
tests/               pytest suite (see above)
scripts/loadtest.py  load test
docker-compose.yml   postgres, redis, api, worker, prometheus
docker-compose.prod.yml  EC2 overrides: pull the image from ECR, don't expose postgres/redis
prometheus.yml       scrape config
.github/workflows/ci.yml  tests on every push; build and push the image to ECR on main
```

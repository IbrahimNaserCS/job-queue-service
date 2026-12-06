"""Settings read from environment variables, with defaults for local development.

Docker Compose overrides these (e.g. host `postgres` instead of `localhost`).
"""

import os

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql+psycopg://jobs:jobs@localhost:5433/jobs"
)

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
QUEUE_NAME = os.environ.get("QUEUE_NAME", "jobs")

"""Settings read from environment variables, with defaults for local development.

Docker Compose overrides these (e.g. host `postgres` instead of `localhost`).
"""

import os

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql+psycopg://jobs:jobs@localhost:5433/jobs"
)

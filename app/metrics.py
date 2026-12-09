"""All Prometheus metrics, defined in one place (SPEC §9).

Counter: a number that only goes up (e.g. requests served).
Histogram: records how long things took, sorted into buckets, so Prometheus can
compute averages and percentiles (e.g. "95% of requests took under 50ms").
Labels split one metric into separate counts, e.g. one per route and status code.
"""

from prometheus_client import Counter, Histogram

# --- API ---
HTTP_REQUESTS = Counter(
    "http_requests_total", "HTTP requests handled", ["method", "route", "status"]
)
HTTP_REQUEST_DURATION = Histogram(
    "http_request_duration_seconds", "Time spent handling a request", ["method", "route"]
)
JOBS_SUBMITTED = Counter("jobs_submitted_total", "Jobs accepted and queued")
JOBS_ENQUEUE_FAILURES = Counter(
    "jobs_enqueue_failures_total", "Jobs saved but not queued because Redis failed"
)

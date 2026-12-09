"""JSON logging: every log line is one JSON object, so tools can search and filter it."""

import json
import logging
from datetime import datetime, timezone

# Extra fields a log call may attach, e.g. logger.info("done", extra={"job_id": id}).
EXTRA_FIELDS = ("job_id", "status", "attempt", "duration_ms", "method", "path", "status_code")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for field in EXTRA_FIELDS:
            if hasattr(record, field):
                entry[field] = getattr(record, field)
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)  # default=str: UUIDs etc. become strings


def setup_logging(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]  # replace any existing handlers, so lines aren't printed twice
    root.setLevel(level)
    # Uvicorn gives its own loggers their own plain-text handlers; send them through ours.
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers = []
        logging.getLogger(name).propagate = True

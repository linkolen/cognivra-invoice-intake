"""JSON log lines with an allow-list of fields.

Only the fields in `LOGGED_FIELDS` are written, so invoice text or extracted values can never
reach the logs through an `extra=` by accident. Exceptions are logged as their type and stack
frames, without the message, because a message may quote input.

Uvicorn uses this formatter through `logging_config.json` (`--log-config`).
"""

import json
import logging
import traceback
from datetime import UTC, datetime
from typing import Any

LOGGED_FIELDS = (
    "request_id",
    "invoice_id",
    "llm_model",
    "prompt_version",
    "input_tokens",
    "output_tokens",
    "cost_usd",
    "duration_ms",
    "attempt_number",
    "outcome",
    "error_type",
    "status",
    "is_new",
    "method",
    "path",
    "status_code",
)


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in LOGGED_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                entry[field] = value if isinstance(value, int | float | bool) else str(value)
        if record.exc_info and record.exc_info[0] is not None:
            exception_type, _, exception_traceback = record.exc_info
            entry["exception_type"] = exception_type.__name__
            # Frame locations only: no source lines and no message, which could quote input.
            entry["stack"] = [
                f"{frame.filename}:{frame.lineno} in {frame.name}"
                for frame in traceback.extract_tb(exception_traceback)
            ]
        return json.dumps(entry, ensure_ascii=False)

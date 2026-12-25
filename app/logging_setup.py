"""Structured logging (Task 10.2, Arch §15).

One JSON object per line on stdout (Railway collects stdout), for the `app.*`
loggers. The per-request event comes from `QueryPipeline` with these fields:

    request_id, type, scheme_id, path (template / llm / refusal / cache / ...),
    stage, top_score, prompt_tokens, completion_tokens, latency_ms, query*

    * `query` is present only after `redact()`, and never for PII-blocked requests.

As a safety net every message and string field is passed through `redact()`
again here, so a PAN or phone number cannot reach the logs through some other
log call. Uvicorn's own loggers are left as they are.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime

from app.guardrails.pii import redact

_CONFIGURED_FLAG = "_fundfacts_handler"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
        }
        for k, v in (getattr(record, "fields", None) or {}).items():
            out[k] = redact(v) if isinstance(v, str) else v
        if record.exc_info:
            out["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(out, ensure_ascii=False, default=str)


class TextFormatter(logging.Formatter):
    """Readable local alternative (LOG_JSON=false); still redacted."""

    def format(self, record: logging.LogRecord) -> str:
        extra = " ".join(f"{k}={v}" for k, v in (getattr(record, "fields", None) or {}).items()
                         if k not in ("event",) and v is not None)
        line = f"{self.formatTime(record, '%H:%M:%S')} {record.levelname:<7} {record.name}: {record.getMessage()}"
        return redact(f"{line}  {extra}" if extra else line)


def configure_logging(level: str = "INFO", json_logs: bool = True, stream=None) -> logging.Logger:
    """Attach one handler to the `app` logger (idempotent; safe to call per app instance)."""
    logger = logging.getLogger("app")
    for h in list(logger.handlers):
        if getattr(h, _CONFIGURED_FLAG, False):
            logger.removeHandler(h)
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonFormatter() if json_logs else TextFormatter())
    setattr(handler, _CONFIGURED_FLAG, True)
    logger.addHandler(handler)
    logger.setLevel(level.upper())
    # Propagation stays on: under uvicorn the root logger has no handler, so nothing prints twice,
    # and pytest's caplog (on the root logger) still sees app logs.
    return logger

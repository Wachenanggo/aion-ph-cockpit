"""Structured JSON logging with secret redaction.

Every record passes ``redact`` before it is written, so a phone number, VIN,
token, cookie or one-time code that slips into a message is masked anyway.
Code should still never log those values on purpose.
"""
from __future__ import annotations

import json
import logging
import re
import sys
import time

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # JWT-like and long opaque tokens
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"), "<TOKEN>"),
    (re.compile(r"(?i)\b(token|refresh_?token|authorization|cookie|sig|password|secret|verify_?code|otp|code)"
                r"(\"?\s*[:=]\s*\"?)([^\s\",;]+)"), r"\1\2<REDACTED>"),
    # VINs (17 chars, no I/O/Q)
    (re.compile(r"\b[A-HJ-NPR-Z0-9]{17}\b"), "<VIN>"),
    # International and PH local mobile numbers
    (re.compile(r"\+\d{8,15}\b"), "<PHONE>"),
    (re.compile(r"\b0?9\d{9}\b"), "<PHONE>"),
    # Long random strings (session ids, keys)
    (re.compile(r"\b[A-Za-z0-9_-]{40,}\b"), "<SECRET>"),
)


def redact(text: str) -> str:
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        if record.exc_info:
            # Exception type only: tracebacks can carry request data.
            exc = record.exc_info[1]
            message = f"{message} [{type(exc).__name__}]"
        payload = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + "Z",
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(message),
        }
        for key in ("request_id", "path", "status", "duration_ms", "method"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = redact(str(value)) if isinstance(value, str) else value
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    # The vendored library logs request excerpts at DEBUG; keep it at INFO or above
    # so even redacted excerpts never reach production logs.
    logging.getLogger("app._vendor").setLevel(max(logging.INFO, logging.getLevelName(level)))
    for noisy in ("uvicorn.access",):
        logging.getLogger(noisy).setLevel(logging.WARNING)

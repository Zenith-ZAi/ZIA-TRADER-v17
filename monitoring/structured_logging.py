from __future__ import annotations

import json
import logging
import re
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

correlation_id_var: ContextVar[str] = ContextVar("correlation_id", default="-")
_SENSITIVE_KEYS = re.compile(r"(password|passwd|secret|token|api[_-]?key|authorization|cookie|csrf|private[_-]?key|credential)", re.I)
_METADATA_KEYS = re.compile(r"(_id|_ref|_count|_required|_enabled|_source|_backend|_provider|_name)$", re.I)
_TOKEN_PATTERNS = (
    re.compile(r"(?i)\bbearer\s+[a-z0-9._~+/=-]{8,}"),
    re.compile(r"\beyJ[a-zA-Z0-9_-]{8,}\.[a-zA-Z0-9_-]{8,}\.[a-zA-Z0-9_-]{8,}"),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"(?i)([?&](?:api[_-]?key|token|signature|secret|password)=)[^&\s]+"),
    re.compile(r"(?i)\b(password|token|secret|api[_-]?key|signature)\s*[:=]\s*['\"]?[^\s,'\"]+"),
)


def redact_text(value: str) -> str:
    """Redact common credential forms without removing correlation or log context."""
    for pattern in _TOKEN_PATTERNS:
        replacement = r"\1[REDACTED]" if pattern.groups else "[REDACTED]"
        value = pattern.sub(replacement, value)
    return value


def sanitize_log_value(value: Any, *, depth: int = 0, key: str = "") -> Any:
    """Copy and redact structured values; bounded depth prevents recursive logs."""
    key_text = str(key)
    # B18: identificadores/metadata (ex.: exchange_credential_id) não são segredo.
    if _SENSITIVE_KEYS.search(key_text) and not _METADATA_KEYS.search(key_text):
        return "[REDACTED]"
    if depth > 6:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        return {str(k)[:128]: sanitize_log_value(v, depth=depth + 1, key=str(k)) for k, v in list(value.items())[:128]}
    if isinstance(value, (list, tuple, set)):
        return [sanitize_log_value(item, depth=depth + 1) for item in list(value)[:64]]
    if isinstance(value, str):
        return redact_text(value)[:8192]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return redact_text(str(value))[:2048]


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": getattr(record, "trace_id", "-"),
            "correlation_id": correlation_id_var.get(),
        }
        extra = getattr(record, "structured_data", None)
        if isinstance(extra, dict):
            payload["data"] = extra
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(sanitize_log_value(payload), ensure_ascii=False, default=str)


def configure_json_logging(level: int = logging.INFO) -> None:
    root = logging.getLogger()
    root.setLevel(level)
    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        root.addHandler(handler)
    else:
        for handler in root.handlers:
            handler.setFormatter(JsonFormatter())

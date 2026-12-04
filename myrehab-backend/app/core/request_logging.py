"""Structured website logging with opaque correlation and bounded access fields."""
import json
import logging
from datetime import datetime, timezone

from app.core.request_context import get_generation_context, get_request_id, valid_request_id


class JSONFormatter(logging.Formatter):
    def format(self, record):
        generation_id, trace_id = get_generation_context()
        value = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "request_id": valid_request_id(getattr(record, "request_id", "")) or valid_request_id(get_request_id()),
            "logger": record.name,
        }
        if generation_id:
            value["generation_id"] = generation_id
        if trace_id:
            value["trace_id"] = trace_id
        if record.name == "uvicorn.access":
            args = record.args
            if not isinstance(args, tuple) or len(args) != 5:
                value["message"] = "Access record unavailable"
            else:
                _, method, target, protocol, status = args
                path = str(target).partition("?")[0].partition("#")[0]
                value.update(method=method, path=path, protocol=protocol, status=status,
                             message=f"{method} {path} HTTP/{protocol}")
        elif record.name == "gunicorn.access":
            # Never serialize arbitrary request headers, query atoms or remote IP.
            atoms = record.args if isinstance(record.args, dict) else {}
            path = str(atoms.get("U", "")).partition("?")[0].partition("#")[0]
            value.update(method=atoms.get("m", ""), path=path, status=atoms.get("s", ""))
        else:
            value.update(message=record.getMessage(), module=record.module,
                         function=record.funcName, line=record.lineno)
            if record.exc_info:
                value["exception"] = self.formatException(record.exc_info)
        return json.dumps(value)


def configure_request_logging():
    """Website entrypoint only; staging/development must retain correlation too."""
    formatter = JSONFormatter()
    handler = logging.StreamHandler()
    handler.setFormatter(formatter)
    logging.root.handlers = [handler]
    logging.root.setLevel(logging.INFO)
    for name in ("uvicorn.access", "gunicorn.access"):
        for existing in logging.getLogger(name).handlers:
            existing.setFormatter(formatter)

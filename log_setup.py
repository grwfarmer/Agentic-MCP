"""
log_setup.py - structured (JSON) logging shared by the server and the agent.

Why structured logs
-------------------
A plain log line like "tool called" is fine for a human but useless for a
monitoring tool. A JSON line like
    {"time": "...", "event": "tool_call", "tool": "create_service_request",
     "client": "langgraph-agent", "duration_ms": 12, "outcome": "ok"}
can be searched, counted and alerted on by Splunk, Datadog, Azure Monitor,
CloudWatch, ELK and so on. For an agent this is the audit trail: who asked
for what, what the AI decided, who approved it, and what changed.

Each component writes:
  * a short readable line to the console, for you while you demo
    (the server does; the agent keeps its console for the chat);
  * one JSON object per line to logs/<component>.jsonl, for machines.
"""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

LOG_DIR = Path(__file__).parent / "logs"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "component": record.name,
            "event": record.getMessage(),
        }
        entry.update(getattr(record, "fields", {}))  # the extra key/value pairs
        return json.dumps(entry, default=str)


class ConsoleFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        fields = getattr(record, "fields", {})
        detail = " ".join(f"{k}={v}" for k, v in fields.items())
        return f"  [log] {record.getMessage()} {detail}"[:200]


def get_logger(component: str, console: bool = True) -> logging.Logger:
    LOG_DIR.mkdir(exist_ok=True)
    logger = logging.getLogger(component)
    if not logger.handlers:  # only set up once
        logger.setLevel(logging.INFO)
        file_handler = logging.FileHandler(LOG_DIR / f"{component}.jsonl")
        file_handler.setFormatter(JsonFormatter())
        logger.addHandler(file_handler)
        if console:
            screen = logging.StreamHandler()
            screen.setFormatter(ConsoleFormatter())
            logger.addHandler(screen)
        logger.propagate = False
    return logger


def log_event(logger: logging.Logger, event: str, level: int = logging.INFO, **fields) -> None:
    """Write one structured event, e.g. log_event(log, "tool_call", tool="x", duration_ms=5)."""
    logger.log(level, event, extra={"fields": fields})

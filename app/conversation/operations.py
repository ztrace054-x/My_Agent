"""Structured operational events with an explicit field schema."""
import json
import logging
from datetime import datetime, timezone

LOGGER = logging.getLogger("sora.operations")


def event(name, component, *, level=logging.INFO, request_id=None, turn_id=None,
          reason=None, duration_ms=None, status=None, stage=None, from_profile=None, to_profile=None):
    fields = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "level": logging.getLevelName(level),
        "event": name,
        "component": component,
        "request_id": request_id,
        "turn_id": turn_id,
        "reason": reason,
        "duration_ms": duration_ms,
        "status": status,
        "stage": stage,
        "from": from_profile,
        "to": to_profile,
    }
    LOGGER.log(level, json.dumps({key: value for key, value in fields.items()
                                if value is not None}, separators=(",", ":")))


def configure():
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)
    LOGGER.propagate = False

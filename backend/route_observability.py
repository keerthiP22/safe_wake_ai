"""Structured, privacy-conscious route observability events."""
from __future__ import annotations

import json
import logging
from typing import Any

LOGGER = logging.getLogger("safewalk.routes")


def emit_route_event(event: dict[str, Any]) -> None:
    """Emit JSON event fields; callers must not include coordinates or secrets."""
    if not isinstance(event, dict):
        raise TypeError("Route observability event must be a dictionary.")
    safe_event = {
        str(key): value
        for key, value in event.items()
        if key not in {"latitude", "longitude", "coordinates", "api_key", "token"}
    }
    LOGGER.info(json.dumps(safe_event, sort_keys=True, default=str, separators=(",", ":")))

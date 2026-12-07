"""Freshness of saved observations, separate from cluster lifecycle state."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

STALE_AFTER_SECONDS = 180


def timestamp(value: Any) -> datetime | None:
    try:
        result = datetime.fromisoformat(value) if isinstance(value, str) else None
        return result.astimezone(UTC) if result and result.tzinfo else None
    except (ValueError, OverflowError):
        return None


def observation(detail: dict[str, Any], *, now: datetime | None = None, source: str = "stored") -> dict[str, Any]:
    now = now or datetime.now(UTC)
    observed = timestamp(detail.get("observed_at"))
    age = (now - observed).total_seconds() if observed else None
    if not detail.get("health") or age is None or age < 0:
        state = "unknown"
        age = None
    else:
        state = "stale" if age > STALE_AFTER_SECONDS else "current"
    if detail.get("health_error"):
        state = "unavailable"
    return {
        "state": state,
        "source": source,
        "observed_at": detail.get("observed_at"),
        "evaluated_at": now.isoformat(),
        "age_seconds": age,
        "stale_after_seconds": STALE_AFTER_SECONDS,
        "last_attempt_at": detail.get("attempted_at")
        or (detail.get("health_error") or {}).get("observed_at")
        or detail.get("observed_at"),
    }

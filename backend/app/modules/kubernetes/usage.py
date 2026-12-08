"""Validate metrics samples before treating quantities as measured usage."""

import re
from collections import Counter
from datetime import UTC, datetime
from decimal import DecimalException
from typing import Any

from app.modules.kubernetes.health import STALE_AFTER_SECONDS, timestamp
from app.modules.kubernetes.quantities import cpu_millicores, memory_bytes

QUANTITY = re.compile(r"^\+?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+|[numkMGTPE]|[KMGTPE]i)?$")
WINDOW = re.compile(r"^(?:\d+(?:\.\d+)?(?:ms|[hms]))+$")


def quantity(value: Any, *, cpu: bool) -> int | None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (str, int, float))
        or len(str(value)) > 64
        or not QUANTITY.fullmatch(str(value))
    ):
        return None
    exponent = re.search(r"[eE]([+-]?\d+)$", str(value))
    if exponent and abs(int(exponent[1])) > 18:
        return None
    try:
        result = cpu_millicores(value) if cpu else memory_bytes(value)
        return result if 0 <= result <= 2**63 - 1 else None
    except (DecimalException, ValueError, OverflowError):
        return None


def samples(metrics: dict[str, Any] | None, *, now: datetime | None = None) -> dict[str, dict[str, Any]]:
    now = now or datetime.now(UTC)
    rows = metrics.get("items", []) if isinstance(metrics, dict) else []
    if not isinstance(rows, list):
        return {}
    names = Counter(
        r["metadata"]["name"]
        for r in rows
        if isinstance(r, dict) and isinstance(r.get("metadata"), dict) and isinstance(r["metadata"].get("name"), str)
    )
    result = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("metadata"), dict):
            continue
        name = row["metadata"].get("name")
        if not isinstance(name, str) or not name:
            continue
        at = timestamp(row.get("timestamp"))
        age = (now - at).total_seconds() if at else None
        fresh = age is not None and -5 <= age <= STALE_AFTER_SECONDS
        window = str(row.get("window", ""))
        duration = (
            sum(
                float(number) * {"h": 3600, "m": 60, "s": 1, "ms": 0.001}[unit]
                for number, unit in re.findall(r"(\d+(?:\.\d+)?)(ms|[hms])", window)
            )
            if len(window) <= 64 and WINDOW.fullmatch(window)
            else 0
        )
        valid = fresh and names[name] == 1 and 0 < duration <= STALE_AFTER_SECONDS
        raw_usage = row.get("usage")
        usage = raw_usage if isinstance(raw_usage, dict) else {}
        cpu, memory = quantity(usage.get("cpu"), cpu=True), quantity(usage.get("memory"), cpu=False)
        state = (
            "current"
            if valid and cpu is not None and memory is not None
            else "stale"
            if age is not None and age > STALE_AFTER_SECONDS
            else "incomplete"
        )
        result[name] = {
            "cpu_m": cpu if valid else None,
            "memory_bytes": memory if valid else None,
            "measured_at": at.isoformat() if at else None,
            "state": state,
        }
    return result

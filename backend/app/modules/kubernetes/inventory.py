"""Coverage metadata for bounded live inventories and their rollups."""

from datetime import UTC, datetime
from typing import Any


def source(truncated: bool) -> dict[str, Any]:
    return {"state": "partial" if truncated else "complete", "truncated": truncated}


def coverage(**sources: dict[str, Any]) -> dict[str, Any]:
    return {
        "observed_at": datetime.now(UTC).isoformat(),
        "partial": any(s["state"] not in {"complete", "available"} for s in sources.values()),
        "sources": sources,
    }


def collection(items: list[dict[str, Any]], detail: dict[str, Any]) -> dict[str, Any]:
    return {
        "items": items,
        "coverage": detail,
        "truncated": any(s.get("truncated", False) for s in detail["sources"].values()),
    }

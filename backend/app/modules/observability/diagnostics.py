"""Bounded recovery summaries; no raw logs, probe messages or secret-bearing specs."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from typing import Any

REASONS = {
    "CrashLoopBackOff",
    "ImagePullBackOff",
    "ErrImagePull",
    "OOMKilled",
    "Error",
    "ContainerCreating",
    "CreateContainerConfigError",
    "FailedScheduling",
    "FailedMount",
    "Unhealthy",
    "BackOff",
    "Running",
    "Completed",
    "Pending",
    "PodInitializing",
}


def number(value, maximum=10**18):
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return value if 0 <= value <= maximum else None


def collect(k, namespace, node, names):
    result: dict[str, Any] = {
        "sampled_at": datetime.now(UTC).isoformat(),
        "components": {},
        "probe_failures": {},
        "metrics_available": False,
    }
    try:
        pods = k.get("pods", namespace=namespace)
        deployments = k.get("deployments", namespace=namespace)
        owned_uids = {p["metadata"]["uid"] for p in pods}
        grafana_pod_names: set[str] = set()
        grafana_container_name: str | None = None
        for component, name in names.items():
            dep = next((d for d in deployments if d["metadata"]["name"] == name), None)
            if not dep:
                result["components"][component] = {"ready": False, "restarts": 0, "states": ["NotCreated"]}
                continue
            selector = dep["spec"].get("selector", {}).get("matchLabels", {})
            matching = [
                p
                for p in pods
                if selector
                and all(p["metadata"].get("labels", {}).get(key) == value for key, value in selector.items())
            ]
            if component == "grafana":
                grafana_pod_names = {p["metadata"]["name"] for p in matching}
                grafana_container_name = dep["spec"]["template"]["spec"]["containers"][0]["name"]
            statuses = [c for p in matching for c in p.get("status", {}).get("containerStatuses", [])]
            states = []
            for status in statuses:
                state = status.get("state", {})
                reason = (state.get("waiting", {}) or state.get("terminated", {})).get("reason")
                states.append(reason if reason in REASONS else "Running" if "running" in state else "Other")
            result["components"][component] = {
                "ready": dep.get("status", {}).get("availableReplicas", 0) == 1,
                "restarts": sum(c.get("restartCount", 0) for c in statuses),
                "states": sorted(set(states)),
            }
        try:
            for event in k.get("events", namespace=namespace):
                if event.get("involvedObject", {}).get("uid") not in owned_uids or event.get("reason") != "Unhealthy":
                    continue
                text = event.get("message", "").lower()
                category = (
                    "timeout"
                    if "timeout" in text or "deadline" in text
                    else "connection_refused"
                    if "connection refused" in text
                    else "http_503"
                    if "503" in text
                    else "http_500"
                    if "500" in text
                    else "other"
                )
                result["probe_failures"][category] = result["probe_failures"].get(category, 0) + min(
                    int(event.get("count", 1)), 10**9
                )
        except Exception:
            result["events_available"] = False
        # Best effort with existing credentials only. Never grant node-proxy access.
        try:
            raw = k.command("get", "--raw", "/api/v1/nodes/" + node + "/proxy/stats/summary", timeout=3)
            if len(raw) > 8 * 1024**2:
                return result
            summary = json.loads(raw)
            rows = [
                p
                for p in summary.get("pods", [])
                if p.get("podRef", {}).get("namespace") == namespace and p.get("podRef", {}).get("uid") in owned_uids
            ]
            grafana = next(
                (
                    c
                    for p in rows
                    if p["podRef"]["name"] in grafana_pod_names
                    for c in p.get("containers", [])
                    if c.get("name") == grafana_container_name
                ),
                None,
            )
            if grafana:
                result["metrics_available"] = True
                result["grafana_metrics"] = {
                    "working_set_bytes": number(grafana.get("memory", {}).get("workingSetBytes")),
                    "usage_bytes": number(grafana.get("memory", {}).get("usageBytes")),
                    "cpu_nanocores": number(grafana.get("cpu", {}).get("usageNanoCores")),
                    "major_page_faults": number(grafana.get("memory", {}).get("majorPageFaults")),
                    "pressure_full_avg60_percent": {
                        key: number(grafana.get(key, {}).get("psi", {}).get("full", {}).get("avg60"), 100)
                        for key in ("cpu", "memory", "io")
                    },
                    "cpu_throttling": "Not exposed by this summary; not inferred from CPU usage",
                }
            result["node_available_memory_bytes"] = number(
                summary.get("node", {}).get("memory", {}).get("availableBytes")
            )
        except Exception:
            pass
    except Exception:
        result["inventory_available"] = False
    return result

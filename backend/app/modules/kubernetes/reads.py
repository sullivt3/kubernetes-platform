"""Live reads from a cluster's Kubernetes API."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from app.core.errors import PlatformError
from app.modules.kubernetes import views
from app.modules.kubernetes.client import (
    ClusterAPI,
    ClusterAuthError,
    ClusterUnreachableError,
    KubernetesAPIError,
    NotFoundInClusterError,
    get_json,
    list_items,
)

Obj = dict[str, Any]


class HealthAPI:
    """Bound pagination and parallel health reads with a shared transport budget."""

    def __init__(self, api: ClusterAPI) -> None:
        self.api = api
        self.deadline = time.monotonic() + 20

    def request(self, method: str, path: str, **kwargs: Any) -> tuple[int, bytes]:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise ClusterUnreachableError("Cluster health reads exceeded their time budget")
        kwargs["timeout"] = min(remaining, kwargs.get("timeout") or 10)
        kwargs["max_response_bytes"] = 8 * 1024 * 1024
        return self.api.request(method, path, **kwargs)

    def close(self) -> None:
        pass  # The underlying cached transport belongs to the caller.


def _optional(fn: Any, api: ClusterAPI) -> tuple[Any, Obj]:
    try:
        value = fn(api)
        return value, {
            "state": "unavailable" if value is None else "available",
            "message": "Metrics API unavailable or not installed" if value is None else None,
        }
    except PlatformError as exc:
        return None, {
            "state": "forbidden" if exc.details.get("http_status") == 403 else "unavailable",
            "code": exc.code,
            "message": exc.message,
        }


def version(api: ClusterAPI) -> Obj:
    return get_json(api, "/version", timeout=10)


def readyz(api: ClusterAPI) -> tuple[bool, list[Obj]]:
    status, data = api.request("GET", "/readyz", params={"verbose": "1"}, timeout=10)
    checks = []
    for line in data.decode(errors="replace").splitlines():
        if line.startswith("[+]") or line.startswith("[-]"):
            name = line[3:].split(" ", 1)[0]
            checks.append({"name": name, "ok": line.startswith("[+]")})
    return status == 200, checks


def node_metrics(api: ClusterAPI) -> Obj | None:
    """metrics.k8s.io node usage, or None when metrics-server is not installed/available."""
    try:
        return get_json(api, "/apis/metrics.k8s.io/v1beta1/nodes", timeout=10)
    except NotFoundInClusterError:
        return None
    except KubernetesAPIError as exc:
        if exc.http_status in (503, 500):
            return None
        raise


def has_kubeadm_config(api: ClusterAPI) -> bool:
    try:
        get_json(api, "/api/v1/namespaces/kube-system/configmaps/kubeadm-config", timeout=10)
        return True
    except (NotFoundInClusterError, ClusterAuthError):
        return False


def nodes(api: ClusterAPI) -> list[Obj]:
    return node_inventory(api)[0]


def node_inventory(api: ClusterAPI) -> tuple[list[Obj], bool]:
    return list_items(api, "/api/v1/nodes")


def pods(api: ClusterAPI, namespace: str | None = None, *, node: str | None = None) -> tuple[list[Obj], bool]:
    path = f"/api/v1/namespaces/{namespace}/pods" if namespace else "/api/v1/pods"
    params = {"fieldSelector": f"spec.nodeName={node}"} if node else None
    return list_items(api, path, params)


def namespaces(api: ClusterAPI) -> list[Obj]:
    return namespace_inventory(api)[0]


def namespace_inventory(api: ClusterAPI) -> tuple[list[Obj], bool]:
    return list_items(api, "/api/v1/namespaces")


def events(
    api: ClusterAPI, namespace: str | None = None, field_selector: str | None = None, limit: int = 200
) -> list[Obj]:
    return event_inventory(api, namespace, field_selector, limit)[0]


def event_inventory(
    api: ClusterAPI, namespace: str | None = None, field_selector: str | None = None, limit: int = 200
) -> tuple[list[Obj], bool]:
    path = f"/api/v1/namespaces/{namespace}/events" if namespace else "/api/v1/events"
    items, truncated = list_items(
        api, path, {"fieldSelector": field_selector} if field_selector else None, max_items=2000
    )
    viewed = [views.event_view(e) for e in items]
    viewed.sort(key=lambda e: e["last_seen"] or "", reverse=True)
    return viewed[:limit], truncated or len(viewed) > limit


def summary(api: ClusterAPI) -> Obj:
    """Full health summary. Raises ClusterUnreachableError/ClusterAuthError when the API can't be used."""
    api = HealthAPI(api)
    ver = version(api)  # fail fast if unreachable
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_ready = pool.submit(_optional, readyz, api)
        f_nodes = pool.submit(node_inventory, api)
        f_pods = pool.submit(pods, api)
        f_metrics = pool.submit(_optional, node_metrics, api)
        (ready, readiness_source), (node_list, nodes_truncated), (pod_list, truncated), (metrics, metrics_source) = (
            f_ready.result(),
            f_nodes.result(),
            f_pods.result(),
            f_metrics.result(),
        )
    result = views.summarize(ver, ready or (False, []), node_list, pod_list, metrics)
    if ready is None:
        result["api_ready"] = None
        result["alerts"] = [a for a in result["alerts"] if not a["message"].startswith("API server not ready:")]
        result["alerts"].append({"severity": "warning", "message": "API readiness could not be checked"})
    result["readyz_checks"] = ready[1] if ready else []
    result["pods_truncated"] = truncated
    result["nodes_truncated"] = nodes_truncated
    for resource in ("cpu", "memory"):
        result[resource]["requests_complete"] = not truncated and not nodes_truncated
    if nodes_truncated:
        result["cpu"]["used_m"] = result["memory"]["used_bytes"] = None
        result["metrics_available"] = False
    if metrics is not None and not result["metrics_available"]:
        measured = result["measurement_coverage"]
        metrics_source = {
            "state": "partial",
            "message": (
                f"Fresh CPU samples {measured['cpu_nodes']}/{measured['expected_nodes']}; "
                f"memory {measured['memory_nodes']}/{measured['expected_nodes']}; "
                f"stale nodes {measured['stale_nodes']}; missing {measured['missing_nodes']}; "
                f"invalid/incomplete {measured['incomplete_nodes']}. "
                "Aggregation requires complete node inventory and fresh samples."
            ),
        }
    result["sources"] = {"readiness": readiness_source, "metrics": metrics_source}
    result["partial"] = (
        nodes_truncated
        or truncated
        or readiness_source["state"] != "available"
        or metrics_source["state"] != "available"
    )
    return result


__all__ = [
    "ClusterAuthError",
    "ClusterUnreachableError",
    "events",
    "has_kubeadm_config",
    "namespaces",
    "node_metrics",
    "nodes",
    "pods",
    "readyz",
    "summary",
    "version",
]

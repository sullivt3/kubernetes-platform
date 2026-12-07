"""Phase 1 inventory coverage, resource identity, filters and safe detail fallbacks."""

import copy
import json

import pytest

from app.modules.kubernetes import client as kc
from app.modules.kubernetes import reads, views
from tests.test_kubernetes import import_cluster, kube  # noqa: F401
from tests.test_workloads import cluster_id, store  # noqa: F401


def capped_pages(monkeypatch, kube):
    original_request = kube.request

    def request(method, path, *, params=None, **kwargs):
        status, body = original_request(method, path, params=params, **kwargs)
        try:
            doc = json.loads(body)
        except ValueError:
            return status, body
        if status == 200 and isinstance(doc, dict) and isinstance(doc.get("items"), list):
            rows = doc["items"]
            start = int((params or {}).get("continue", 0))
            stop = start + int((params or {}).get("limit", 1))
            doc["items"] = rows[start:stop]
            doc["metadata"] = {"continue": str(stop)} if stop < len(rows) else {}
            body = json.dumps(doc).encode()
        return status, body

    monkeypatch.setattr(kube, "request", request)
    original_list = reads.list_items
    monkeypatch.setattr(
        reads,
        "list_items",
        lambda api, path, params=None, **kw: original_list(api, path, params, max_items=1, page_size=1),
    )


def test_truncation_propagates_to_rollups_and_legacy_headers(client, kube, monkeypatch):
    cid = import_cluster(client)["cluster_id"]
    capped_pages(monkeypatch, kube)
    for kind in ["nodes", "namespaces"]:
        result = client.get(f"/api/v1/clusters/{cid}/{kind}", params={"include_coverage": True}).json()
        assert len(result["items"]) == 1 and result["truncated"] and result["coverage"]["partial"]
        assert result["coverage"]["sources"][kind]["truncated"]
        assert result["coverage"]["sources"]["pods"]["truncated"]
        assert result["items"][0]["coverage"] == result["coverage"]
        legacy = client.get(f"/api/v1/clusters/{cid}/{kind}")
        assert isinstance(legacy.json(), list) and legacy.headers["X-Inventory-Truncated"] == "true"
        assert json.loads(legacy.headers["X-Inventory-Coverage"])["partial"]
    live = client.get(f"/api/v1/clusters/{cid}/health").json()
    assert live["nodes_truncated"] and live["pods_truncated"] and live["partial"]
    detail = client.get(f"/api/v1/clusters/{cid}/nodes/worker-1").json()
    assert detail["coverage"]["sources"]["pods"]["truncated"] and len(detail["pod_list"]) == 1


def test_topology_uses_one_pod_read_and_reports_unmapped_nodes(client, kube, monkeypatch):
    cid = import_cluster(client)["cluster_id"]
    capped_pages(monkeypatch, kube)
    # Cap only Nodes; the Pod snapshot must still include Pods on omitted nodes.
    calls = []

    def snapshot(api, namespace=None, node=None):
        calls.append(True)
        return copy.deepcopy(kube.pods), False

    monkeypatch.setattr(reads, "pods", snapshot)
    result = client.get(f"/api/v1/clusters/{cid}/topology").json()
    assert len(calls) == 1 and result["truncated"]
    assert len(result["nodes"]) == 1 and len(result["unmapped"]) == 2 and result["unscheduled"] == []
    assert result["coverage"]["sources"]["mapping"]["state"] == "partial"


@pytest.mark.parametrize("failure", ["forbidden", "missing"])
def test_node_views_remain_readable_without_metrics(client, kube, monkeypatch, failure):
    cid = import_cluster(client)["cluster_id"]
    original = kube.request

    def request(method, path, **kwargs):
        if path.startswith("/apis/metrics.k8s.io/") and failure == "forbidden":
            raise kc.ClusterAuthError("Metrics forbidden", details={"http_status": 403})
        return original(method, path, **kwargs)

    monkeypatch.setattr(kube, "request", request)
    for path in ["nodes?include_coverage=true", "nodes/worker-1"]:
        response = client.get(f"/api/v1/clusters/{cid}/{path}")
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        doc = response.json()
        assert doc["coverage"]["partial"]
        row = doc["items"][0] if "items" in doc else doc
        assert row["cpu"]["used_m"] is None and row["pods"]["count"] >= 1
        assert doc["coverage"]["sources"]["metrics"]["state"] in ["forbidden", "unavailable"]


def test_node_and_namespace_counts_explain_terminal_pods(client, kube):
    cid = import_cluster(client)["cluster_id"]
    done = copy.deepcopy(kube.pods[0])
    done["metadata"]["name"] = "completed"
    done["status"]["phase"] = "Succeeded"
    kube.pods.append(done)
    base = f"/api/v1/clusters/{cid}"
    node = client.get(base + "/nodes/cp-1").json()
    assert node["pods"]["count"] == 1 and len(node["pod_list"]) == 2
    ns = next(n for n in client.get(base + "/namespaces").json() if n["name"] == "kube-system")
    assert ns["pods"]["total"] == 2 and ns["pods"]["succeeded"] == 1
    assert client.get(base + "/nodes/gone").status_code == 404


def test_pod_filters_match_namespace_node_and_problem_identity(client, kube):
    cid = import_cluster(client)["cluster_id"]
    base = f"/api/v1/clusters/{cid}/pods"
    response = client.get(base, params={"namespace": "apps", "node": "worker-1", "problems": True})
    assert response.headers["Cache-Control"] == "no-store"
    result = response.json()
    assert [(p["namespace"], p["name"], p["node"]) for p in result["items"]] == [("apps", "web-2", "worker-1")]
    assert result["coverage"]["sources"]["pods"]["state"] == "complete"
    assert client.get(base, params={"namespace": "apps", "node": "cp-1"}).json()["items"] == []


@pytest.mark.parametrize(
    "params", [{"namespace": "../other"}, {"namespace": "x" * 64}, {"node": "x,type=other"}, {"node": "x" * 254}]
)
def test_invalid_filters_refuse_safely(client, kube, params):
    cid = import_cluster(client)["cluster_id"]
    assert client.get(f"/api/v1/clusters/{cid}/pods", params=params).status_code == 422
    assert client.get(f"/api/v1/clusters/{cid}/nodes/node,other").status_code == 422


def test_events_report_display_limit_and_node_event_failure(client, kube, monkeypatch):
    cid = import_cluster(client)["cluster_id"]
    kube.events *= 3
    response = client.get(f"/api/v1/clusters/{cid}/events", params={"limit": 1, "include_coverage": True})
    assert len(response.json()["items"]) == 1 and response.json()["truncated"]
    original = kube.request

    def request(method, path, **kwargs):
        if path.endswith("/events"):
            raise kc.ClusterAuthError("Events forbidden")
        return original(method, path, **kwargs)

    monkeypatch.setattr(kube, "request", request)
    result = client.get(f"/api/v1/clusters/{cid}/nodes/worker-1").json()
    assert result["name"] == "worker-1" and result["events"] == []
    assert result["coverage"]["sources"]["events"]["state"] == "unavailable"


def test_pod_detail_identity_events_and_reserved_boundary(client, store, cluster_id, monkeypatch):
    pod = store.put(
        {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {"name": "identity", "namespace": "default"},
            "spec": {"containers": [{"name": "c", "image": "test"}]},
            "status": {"phase": "Pending"},
        }
    )
    base = f"/api/v1/clusters/{cluster_id}"
    response = client.get(base + "/resources/pods/default/identity")
    assert response.status_code == 200
    assert response.json()["summary"]["name"] == "identity"
    selector = next(
        params["fieldSelector"] for method, path, params in reversed(store.requests) if path.endswith("/events")
    )
    assert "involvedObject.uid=" + pod["metadata"]["uid"] in selector
    assert client.get(base + "/pods", params={"namespace": "kp-shell-" + "a" * 32}).status_code == 403
    assert client.get(base + "/resources/pods/default/gone").status_code == 404


def test_unknown_ready_condition_is_not_reported_as_false():
    assert (
        views.node_view(
            {"metadata": {"name": "x"}, "status": {"conditions": [{"type": "Ready", "status": "Unknown"}]}}, [], None
        )["status"]
        == "Unknown"
    )

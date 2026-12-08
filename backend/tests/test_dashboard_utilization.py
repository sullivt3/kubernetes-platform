"""Measured utilization must not invent zeroes or sum incomplete node coverage."""

import copy
import json
from datetime import UTC, datetime, timedelta

import pytest

from app.modules.kubernetes import usage, views
from tests.fake_kube import FakeKube, kubeconfig_text
from tests.fake_store import FakeStore
from tests.test_kubernetes import import_cluster, kube  # noqa: F401


def metrics(names=("cp-1", "worker-1")):
    return {
        "items": [
            {
                "metadata": {"name": name},
                "timestamp": datetime.now(UTC).isoformat(),
                "window": "15s",
                "usage": {"cpu": "250m", "memory": "128Mi"},
            }
            for name in names
        ]
    }


@pytest.mark.parametrize("bad", [None, "", "NaN", "Infinity", "-1", "private-sentinel", True, "1e9999999", "1" * 65])
def test_invalid_quantities_are_unknown_not_zero(bad):
    assert usage.quantity(bad, cpu=True) is None and usage.quantity(bad, cpu=False) is None


def test_explicit_zero_is_valid_measured_usage():
    doc = metrics()
    for item in doc["items"]:
        item["usage"] = {"cpu": "0", "memory": "0"}
    fake = FakeKube()
    result = views.summarize(fake.version, (True, []), fake.nodes, fake.pods, doc)
    assert result["cpu"]["used_m"] == 0 and result["metrics_available"]


@pytest.mark.parametrize(
    "change",
    [
        "missing_timestamp",
        "future",
        "stale",
        "zero_window",
        "long_window",
        "invalid_window",
        "duplicate",
        "missing_node",
        "empty_items",
        "missing_usage",
    ],
)
def test_incomplete_or_stale_samples_cannot_produce_cluster_usage(change):
    doc = metrics()
    row = doc["items"][0]
    if change == "missing_timestamp":
        row.pop("timestamp")
    elif change == "future":
        row["timestamp"] = (datetime.now(UTC) + timedelta(seconds=60)).isoformat()
    elif change == "stale":
        row["timestamp"] = (datetime.now(UTC) - timedelta(seconds=181)).isoformat()
    elif change.endswith("window"):
        row["window"] = {"zero_window": "0s", "long_window": "1h", "invalid_window": "secret"}[change]
    elif change == "duplicate":
        doc["items"].append(copy.deepcopy(row))
    elif change == "missing_node":
        doc["items"].pop()
    elif change == "empty_items":
        doc["items"] = []
    else:
        row["usage"] = {}
    fake = FakeKube()
    result = views.summarize(fake.version, (True, []), fake.nodes, fake.pods, doc)
    assert result["cpu"]["used_m"] is None and result["memory"]["used_bytes"] is None
    assert not result["metrics_available"]


def test_cpu_and_memory_coverage_are_independent():
    doc = metrics()
    doc["items"][0]["usage"].pop("memory")
    fake = FakeKube()
    result = views.summarize(fake.version, (True, []), fake.nodes, fake.pods, doc)
    assert result["cpu"]["used_m"] == 500 and result["memory"]["used_bytes"] is None
    assert {k: result["measurement_coverage"][k] for k in ["expected_nodes", "cpu_nodes", "memory_nodes"]} == {
        "expected_nodes": 2,
        "cpu_nodes": 2,
        "memory_nodes": 1,
    }
    assert result["cpu"]["capacity_m"] >= result["cpu"]["allocatable_m"]


def test_partial_metric_source_is_explicit_in_live_and_saved_health(client, kube):
    kube.metrics = metrics(("cp-1",))
    cid = import_cluster(client)["cluster_id"]
    live = client.get(f"/api/v1/clusters/{cid}/health").json()
    assert live["sources"]["metrics"]["state"] == "partial" and live["partial"]
    assert live["cpu"]["used_m"] is None and live["cpu"]["requested_m"] > 0
    stored = client.get(f"/api/v1/clusters/{cid}").json()["health"]
    assert stored["measurement_coverage"]["cpu_nodes"] == 1 and stored["cpu"]["used_m"] is None


def test_dashboard_storage_requests_only_requested_fixed_metric(client, monkeypatch):
    fake = FakeStore()
    from app.modules.kubernetes import client as kc

    kc.set_client_factory(fake.factory)
    try:
        cid = client.post(
            "/api/v1/clusters/import", json={"name": "storage-test", "kubeconfig": kubeconfig_text()}
        ).json()["cluster_id"]
        base = f"/api/v1/clusters/{cid}/monitoring"
        assert (
            client.put(
                base + "/connection",
                json={"connection": {"namespace": "monitoring", "service": "prometheus", "port": "web"}},
            ).status_code
            == 200
        )
        calls = []

        def query(method, path, *, params, timeout):
            calls.append(params["query"])
            return 200, json.dumps({"status": "success", "data": {"resultType": "matrix", "result": []}}).encode()

        monkeypatch.setattr(fake, "request", query)
        report = client.get(base, params={"metric": "node_disk"}).json()
        assert list(report["panels"]) == ["node_disk"] and len(calls) == 1
        assert "container_fs_usage_bytes" in calls[0]
        assert "timestamp(container_fs_usage_bytes" in calls[0] and "<= 180" in calls[0]
        assert client.get(base, params={"metric": "arbitrary_promql"}).status_code == 422
    finally:
        kc.set_client_factory(None)

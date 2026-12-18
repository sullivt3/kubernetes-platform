"""The "Existing Kubernetes" check knows the platform's own clusters (follow-up to Phase 3 Step 7).

Kubernetes configuration on a node of a cluster the platform manages is expected and passes,
naming the cluster and role. Anywhere else it still warns: the machine belongs to a cluster the
platform does not manage and must be reset before joining one. A new cluster still refuses a
machine that already has Kubernetes configuration (unchanged).
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from app.modules.infrastructure.facts import CheckStatus, evaluate
from tests.fake_hosts import FakeCluster
from tests.test_cluster_lifecycle import API, spec
from tests.test_cluster_lifecycle import fleet as fleet
from tests.test_cluster_lifecycle import machines as machines
from tests.test_phase3_inspection import base_facts

CONTROL_PLANE = "control-plane node of cluster 'prod', which the platform manages"
WARNING = "this machine already belongs to a Kubernetes cluster; it must be reset before joining a new one"


def existing(**kwargs: Any) -> tuple[CheckStatus, str]:
    facts = kwargs.pop("facts")
    [check] = [c for c in evaluate(facts, sudo_ok=True, **kwargs) if c.key == "existing_cluster"]
    return check.status, check.message


def test_rule() -> None:
    joined = base_facts(has_kubelet_conf="yes")
    assert existing(facts=joined) == (CheckStatus.WARN, WARNING)
    assert existing(facts=base_facts(has_admin_conf="yes")) == (CheckStatus.WARN, WARNING)
    assert existing(facts=joined, platform_cluster=("prod", "control_plane")) == (
        CheckStatus.PASS,
        CONTROL_PLANE,
    )
    # Assigned but not (yet) joined: nothing to explain.
    assert existing(facts=base_facts(), platform_cluster=("prod", "worker")) == (
        CheckStatus.PASS,
        "no existing Kubernetes configuration",
    )


def check(client: TestClient, machine_id: str) -> dict[str, Any]:
    machine = client.get(f"{API}/machines/{machine_id}").json()
    return next(c for c in machine["checks"] if c["key"] == "existing_cluster")


def inspect(client: TestClient, machine_id: str) -> dict[str, Any]:
    op = client.post(f"{API}/machines/{machine_id}/inspect", json={}).json()
    assert op["status"] == "succeeded", op
    return dict(op)


def test_nodes_of_platform_clusters_pass_and_others_warn(
    client: TestClient, machines: dict[str, str], fleet: FakeCluster
) -> None:
    created = client.post(
        f"{API}/clusters",
        json={
            "spec": spec(
                machines,
                worker_pools=[
                    {
                        "name": "general",
                        "count": 1,
                        "existing_machine_ids": [machines["worker-1"]],
                    }
                ],
            )
        },
    ).json()
    assert created["operation"]["status"] == "succeeded", created["operation"]

    # A node of the platform's cluster: its Kubernetes configuration is expected.
    inspect(client, machines["worker-1"])
    assert check(client, machines["worker-1"]) == {
        "key": "existing_cluster",
        "label": "Existing Kubernetes",
        "status": "pass",
        "message": "worker node of cluster 'prod', which the platform manages",
    }
    inspect(client, machines["cp-1"])
    assert check(client, machines["cp-1"])["message"] == CONTROL_PLANE

    # worker-2 joined a cluster the platform does not manage: still a warning.
    fleet.hosts["10.0.0.13:22"].joined = True
    inspect(client, machines["worker-2"])
    assert check(client, machines["worker-2"]) == {
        "key": "existing_cluster",
        "label": "Existing Kubernetes",
        "status": "warn",
        "message": WARNING,
    }
    machine = client.get(f"{API}/machines/{machines['worker-2']}").json()
    assert machine["lifecycle_state"] == "ready"  # a warning, never a failure

    # A new cluster still refuses it until it is reset.
    other = client.post(
        f"{API}/clusters",
        json={
            "spec": spec(
                machines,
                name="other",
                control_plane={"count": 1, "existing_machine_ids": [machines["worker-2"]]},
                worker_pools=[],
            )
        },
    ).json()
    operation = other.get("operation") or {}
    assert operation.get("status") == "failed" or other.get("error"), other
    assert "already belongs to a Kubernetes cluster" in str(other)


def test_reinspection_explains_the_change(client: TestClient, machines: dict[str, str], fleet: FakeCluster) -> None:
    # An inspection before the cluster existed; then the machine joins the platform's cluster.
    assert check(client, machines["cp-1"])["status"] == "pass"
    created = client.post(f"{API}/clusters", json={"spec": spec(machines)}).json()
    assert created["operation"]["status"] == "succeeded"
    op = inspect(client, machines["cp-1"])
    # Configuration now exists, and the check still passes, saying why.
    machine = client.get(f"{API}/machines/{machines['cp-1']}").json()
    assert check(client, machines["cp-1"])["message"] == CONTROL_PLANE
    assert not [c for c in machine["inspection_changes"] if c["key"] == "existing_cluster"]
    assert op["status"] == "succeeded"

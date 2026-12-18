"""Phase 3 Step 9: the Local Docker provider.

- 09a: the host requirements are documented, and validation checks what Docker reports itself
  (Linux containers; warns on cgroup v1 and little memory).
- 09b: after a Docker or worker restart the machines keep their fixed address, ports and
  container, or the provider check reports what needs attention (a start failure, a changed
  address or endpoint, a missing container, an unreachable daemon); a retried provision reuses
  its container.
- 09c: a full disk, a port in use, an image that cannot be downloaded and a failed build give a
  coded, explained failure, and the operation can be retried once the cause is fixed.
- 09d: destroy removes the labelled container, its volume and, once unused, the network the
  platform created, and reports anything left behind; discovery lists inventory machines the
  provider no longer has.

Everything runs against the fake Docker engine and fake SSH hosts.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import docker.errors
import pytest
from fastapi.testclient import TestClient

from app.core.secrets import get_secret_store
from app.db.session import get_session_factory
from app.modules.infrastructure.provider_check import check_local_connections
from app.modules.providers.http import ProviderUnreachableError
from app.modules.providers.implementations import local as local_mod
from app.modules.providers.registry import provider_registry
from app.modules.providers.types import MachineSpecRequest, ProviderType
from tests.fake_docker import FakeDocker
from tests.fake_hosts import FakeCluster
from tests.test_provisioning_api import engine as engine
from tests.test_provisioning_api import fleet as fleet
from tests.test_provisioning_api import local_connection
from tests.test_provisioning_api import ssh_key_credential as ssh_key_credential

API = "/api/v1"
DOC = Path(__file__).resolve().parents[2] / "documentation" / "local-docker.md"


def provision(client: TestClient, connection: dict[str, Any], credential: str, *names: str) -> list[dict[str, Any]]:
    response = client.post(
        f"{API}/provider-connections/{connection['id']}/machines",
        json={"names": list(names), "cpu_cores": 2, "memory_mb": 2048, "disk_gb": 20, "credential_id": credential},
    )
    assert response.status_code == 202, response.text
    return list(response.json())


def machine(client: TestClient, machine_id: str) -> dict[str, Any]:
    return dict(client.get(f"{API}/machines/{machine_id}").json())


def check(client: TestClient, connection: dict[str, Any]) -> dict[str, Any]:
    response = client.post(f"{API}/provider-connections/{connection['id']}/check")
    assert response.status_code == 202, response.text
    return dict(response.json())


def codes(entry: dict[str, Any]) -> list[str]:
    return [p["code"] for p in entry["provider_problems"] or []]


# ---- 09a: host requirements ------------------------------------------------------------


def test_host_requirements_are_documented_and_match_the_code() -> None:
    text = DOC.read_text()
    for needed in ("Docker Engine", "Docker Desktop", "privileged", "cgroup v2", "/lib/modules", "127.0.0.1"):
        assert needed in text, needed
    # The address pool and the memory warning, as the provider uses them.
    assert "172.28.0.0/14" in text and "/24" in text
    dash = "\u2013"  # the page writes ranges with an en dash
    assert f".{local_mod.FIRST_HOST}{dash}.{local_mod.LAST_HOST}" in text and f".200{dash}.254" in text
    assert f"{local_mod.MIN_MEMORY_MB} MB" in text
    for code in ("disk_full", "port_in_use", "image_pull_failed", "image_build_failed"):
        assert f"`{code}`" in text, code


def test_validation_checks_what_docker_reports(engine: FakeDocker, monkeypatch: pytest.MonkeyPatch) -> None:
    provider = provider_registry.create(ProviderType.LOCAL, {}, None)
    result = provider.validate_connection()
    assert result.ok and "warnings" not in result.details and "warnings" not in result.message

    info = engine.info()
    monkeypatch.setattr(engine, "info", lambda: {**info, "CgroupVersion": "1", "MemTotal": 2 * 1024**3})
    warned = provider.validate_connection()
    assert warned.ok
    assert "cgroup v1: current Kubernetes versions need cgroup v2" in warned.message
    assert "2048 MB of memory for Docker" in warned.details["warnings"]

    monkeypatch.setattr(engine, "info", lambda: {**info, "OSType": "windows"})
    windows = provider.validate_connection()
    assert not windows.ok and "Switch to Linux containers" in windows.message


# ---- 09b: restarts -----------------------------------------------------------------------


def test_after_a_docker_restart_machines_keep_address_ports_and_container(
    client: TestClient, engine: FakeDocker, fleet: FakeCluster, ssh_key_credential: str
) -> None:
    connection = local_connection(client)
    created = provision(client, connection, ssh_key_credential, "dev-1", "dev-2")
    assert all(item["operation"]["status"] == "succeeded" for item in created)
    before = {c.name: (c.ip, c.kwargs["ports"], c.id) for c in engine.containers_by_name.values()}

    engine.restart_daemon()
    after = {c.name: (c.ip, c.kwargs["ports"], c.id) for c in engine.containers_by_name.values()}
    assert after == before

    result = check(client, connection)
    assert result["status"] == "succeeded" and result["result"]["attention"] == 0
    for item in created:
        entry = machine(client, item["machine"]["id"])
        assert entry["provider_problems"] == [] and entry["provider_checked_at"]
        assert entry["power_state"] == "running" and entry["lifecycle_state"] == "ready"
        assert entry["host_key_fingerprint"]  # pinned at provisioning; the SSH monitor keeps checking it


def test_a_port_taken_during_the_restart_is_reported_and_recovers(
    client: TestClient, engine: FakeDocker, fleet: FakeCluster, ssh_key_credential: str
) -> None:
    connection = local_connection(client)
    [created] = provision(client, connection, ssh_key_credential, "dev-1")
    container = engine.containers_by_name["kplatform-dev-1"]
    ssh_port = container.kwargs["ports"]["22/tcp"][1]
    engine.ports_in_use.add(ssh_port)  # another program took the port while Docker was down
    engine.restart_daemon()
    assert container.status == "exited" and "port is already allocated" in container.state_error

    check(client, connection)
    entry = machine(client, created["machine"]["id"])
    assert codes(entry) == ["port_in_use"] and entry["power_state"] == "stopped"
    assert "already in use by another program" in entry["provider_problems"][0]["message"]

    # Starting it while the port is still taken fails with the same explanation...
    start = client.post(f"{API}/machines/{created['machine']['id']}/power", json={"action": "start"}).json()
    assert start["status"] == "failed" and start["error"]["code"] == "port_in_use"
    # ...and works once the port is free; the machine keeps its ports and address.
    engine.ports_in_use.clear()
    retried = client.post(f"{API}/operations/{start['id']}/retry").json()
    assert retried["status"] == "succeeded", retried
    check(client, connection)
    entry = machine(client, created["machine"]["id"])
    assert entry["provider_problems"] == [] and entry["power_state"] == "running"
    assert container.kwargs["ports"]["22/tcp"][1] == ssh_port


def test_changed_address_endpoint_and_missing_container_need_attention(
    client: TestClient, engine: FakeDocker, fleet: FakeCluster, ssh_key_credential: str
) -> None:
    connection = local_connection(client)
    created = {
        i["machine"]["name"]: i["machine"]["id"]
        for i in provision(client, connection, ssh_key_credential, "dev-1", "dev-2")
    }
    one, two = engine.containers_by_name["kplatform-dev-1"], engine.containers_by_name["kplatform-dev-2"]
    one.actual_ip = "172.28.1.77"
    two.kwargs["ports"] = {**two.kwargs["ports"], "22/tcp": ("127.0.0.1", 41999)}
    check(client, connection)
    first, second = machine(client, created["dev-1"]), machine(client, created["dev-2"])
    assert (
        codes(first) == ["address_changed"]
        and "instead of its fixed address" in first["provider_problems"][0]["message"]
    )
    assert codes(second) == ["ssh_endpoint_changed"]
    assert "SSH is now at 127.0.0.1:41999" in second["provider_problems"][0]["message"]

    one.actual_ip, one.detached = None, True
    engine.containers_by_name.pop("kplatform-dev-2")
    check(client, connection)
    assert codes(machine(client, created["dev-1"])) == ["network_detached"]
    assert codes(machine(client, created["dev-2"])) == ["missing"]


def test_the_background_check_covers_local_connections_and_an_unreachable_daemon(
    client: TestClient, engine: FakeDocker, fleet: FakeCluster, ssh_key_credential: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = local_connection(client)
    [created] = provision(client, connection, ssh_key_credential, "dev-1")
    engine.containers_by_name["kplatform-dev-1"].actual_ip = "172.28.1.77"
    counts = check_local_connections(get_session_factory(), get_secret_store())
    assert counts == {"connections": 1, "machines": 1, "attention": 1, "unreachable": 0}
    assert codes(machine(client, created["machine"]["id"])) == ["address_changed"]

    def down(self: Any) -> Any:
        raise ProviderUnreachableError("Cannot reach the Docker daemon: connection refused")

    monkeypatch.setattr(local_mod.LocalProvider, "_docker", down)
    counts = check_local_connections(get_session_factory(), get_secret_store())
    assert counts["unreachable"] == 1
    entry = machine(client, created["machine"]["id"])
    assert (
        codes(entry) == ["provider_unreachable"]
        and "Check that Docker is running" in entry["provider_problems"][0]["message"]
    )
    assert entry["lifecycle_state"] == "ready"  # nothing else changes: the SSH monitor reports reachability


def test_a_provision_resumed_after_a_worker_restart_reuses_its_container(engine: FakeDocker) -> None:
    provider = provider_registry.create(ProviderType.LOCAL, {}, None)
    request = MachineSpecRequest(
        name="dev-1",
        cpu_cores=1,
        memory_mb=1024,
        disk_gb=10,
        ssh_username="platform",
        ssh_public_key="ssh-ed25519 AAAA k",
    )
    first = provider.provision(request)
    second = provider.provision(request)  # the step runs again after a worker crash
    assert first.external_id == second.external_id and len(engine.runs) == 1
    assert first.ssh_endpoint == second.ssh_endpoint and first.addresses == second.addresses


# ---- 09c: failures ------------------------------------------------------------------------


def test_a_full_disk_fails_clearly_and_the_operation_can_be_retried(
    client: TestClient, engine: FakeDocker, fleet: FakeCluster, ssh_key_credential: str
) -> None:
    connection = local_connection(client)
    engine.run_error = docker.errors.APIError(
        "500 Server Error", explanation="write /var/lib/docker/overlay2/x: no space left on device"
    )
    [created] = provision(client, connection, ssh_key_credential, "dev-1")
    op = created["operation"]
    assert op["status"] == "failed" and op["error"]["code"] == "disk_full"
    assert "out of disk space" in op["error"]["message"] and "docker system prune" in op["error"]["message"]
    entry = machine(client, created["machine"]["id"])
    assert entry["lifecycle_state"] == "error" and "out of disk space" in entry["last_error"]

    engine.run_error = None
    retried = client.post(f"{API}/operations/{op['id']}/retry").json()
    assert retried["status"] == "succeeded", retried
    assert machine(client, created["machine"]["id"])["lifecycle_state"] == "ready"


@pytest.mark.parametrize(
    ("error", "code", "words"),
    [
        (
            docker.errors.BuildError("pull access denied for ubuntu, repository does not exist", []),
            "image_pull_failed",
            "needs internet access",
        ),
        (
            docker.errors.BuildError("The command '/bin/sh -c apt-get install' returned a non-zero code: 100", []),
            "image_build_failed",
            "retry the operation",
        ),
        (
            docker.errors.APIError("500 Server Error", explanation="failed to register layer: no space left on device"),
            "disk_full",
            "out of disk space",
        ),
    ],
)
def test_image_failures_are_explained_and_retryable(
    client: TestClient,
    engine: FakeDocker,
    fleet: FakeCluster,
    ssh_key_credential: str,
    error: Exception,
    code: str,
    words: str,
) -> None:
    connection = local_connection(client)
    engine.build_error = error
    [created] = provision(client, connection, ssh_key_credential, "dev-1")
    op = created["operation"]
    assert op["status"] == "failed" and op["error"]["code"] == code, op["error"]
    assert words in op["error"]["message"]
    engine.build_error = None
    assert client.post(f"{API}/operations/{op['id']}/retry").json()["status"] == "succeeded"


def test_a_missing_image_is_built_again(engine: FakeDocker) -> None:
    provider = provider_registry.create(ProviderType.LOCAL, {}, None)
    tag = provider.ensure_image()
    engine.image_tags.discard(tag)  # removed by `docker image prune` or a reset
    assert provider.ensure_image() == tag and engine.builds == [tag, tag]


# ---- 09d: destroy and discovery ----------------------------------------------------------


def test_destroy_removes_container_volume_and_the_unused_network_and_reports_it(
    client: TestClient, engine: FakeDocker, fleet: FakeCluster, ssh_key_credential: str
) -> None:
    connection = local_connection(client)
    created = {
        i["machine"]["name"]: i["machine"]["id"]
        for i in provision(client, connection, ssh_key_credential, "dev-1", "dev-2")
    }
    assert {"kplatform-dev-1-var", "kplatform-dev-2-var"} <= engine.volume_names
    engine.add_container("someone-else", {}, network="kplatform-local")  # an unrelated container on the network

    first = client.post(f"{API}/machines/{created['dev-1']}/destroy", params={"confirm": "dev-1"}).json()
    assert first["status"] == "succeeded"
    assert first["result"]["cleanup"] == {
        "removed": ["container kplatform-dev-1", "volume kplatform-dev-1-var"],
        "left_behind": [],
    }
    assert "kplatform-local" in engine.network_map  # still in use

    engine.containers_by_name.pop("someone-else")
    engine.volumes_in_use.add("kplatform-dev-2-var")
    second = client.post(f"{API}/machines/{created['dev-2']}/destroy", params={"confirm": "dev-2"}).json()
    assert second["status"] == "succeeded"
    cleanup = second["result"]["cleanup"]
    assert cleanup["removed"] == ["container kplatform-dev-2", "network kplatform-local"]
    assert len(cleanup["left_behind"]) == 1 and cleanup["left_behind"][0].startswith("volume kplatform-dev-2-var:")
    logs = client.get(f"{API}/operations/{second['id']}/logs").json()
    assert any(
        log["level"] == "warning" and "Left behind: volume kplatform-dev-2-var" in log["message"] for log in logs
    )
    assert engine.removed_networks == ["kplatform-local"] and engine.containers_by_name == {}
    assert client.get(f"{API}/machines/{created['dev-2']}").status_code == 404


def test_destroy_never_removes_a_network_the_platform_did_not_create(
    client: TestClient, engine: FakeDocker, fleet: FakeCluster, ssh_key_credential: str
) -> None:
    engine.network_map["shared-lab"] = type(engine.network_map["kind"])(engine, "shared-lab", "172.29.5.0/24")
    response = client.post(
        f"{API}/provider-connections",
        json={"name": "Shared", "provider_type": "local", "config": {"network": "shared-lab"}},
    )
    connection = response.json()["connection"]
    [created] = provision(client, connection, ssh_key_credential, "dev-1")
    destroyed = client.post(f"{API}/machines/{created['machine']['id']}/destroy", params={"confirm": "dev-1"}).json()
    assert destroyed["status"] == "succeeded"
    assert "network shared-lab" not in destroyed["result"]["cleanup"]["removed"]
    assert "shared-lab" in engine.network_map and engine.removed_networks == []


def test_discovery_lists_inventory_machines_the_provider_no_longer_has(
    client: TestClient, engine: FakeDocker, fleet: FakeCluster, ssh_key_credential: str
) -> None:
    connection = local_connection(client)
    provision(client, connection, ssh_key_credential, "dev-1", "dev-2")
    engine.containers_by_name.pop("kplatform-dev-2")  # removed with `docker rm`, outside the platform
    result = client.post(f"{API}/provider-connections/{connection['id']}/discover").json()["result"]
    assert [(m["external_id"], m["inventory_machine"]) for m in result["machines"]] == [("kplatform-dev-1", "dev-1")]
    assert result["missing_from_provider"] == ["dev-2"]


def test_failure_codes_in_the_document_are_the_providers() -> None:
    documented = set(re.findall(r"`([a-z_]+)`", DOC.read_text()))
    produced = {code for _, code, _ in local_mod.FAILURES} | {"image_pull_failed", "image_build_failed"}
    assert produced <= documented


def test_the_background_check_is_scheduled_every_minute_and_never_queues_up() -> None:
    from app.orchestration.celery_app import celery_app

    entry = celery_app.conf.beat_schedule["check-provider-machines"]
    assert entry["task"] == "machines.provider_check"
    assert entry["schedule"] == 60.0 and entry["options"]["expires"] == 60.0

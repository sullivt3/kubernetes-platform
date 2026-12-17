"""Phase 3 Step 5: explainable inspection and prerequisites.

Covers the published OS matrix and check rules (04a), inspection outcome and fact age (04b),
re-inspection after an OS change (04c), and read-only inspection with the edge cases (04d).
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.modules.infrastructure import facts as facts_mod
from app.modules.infrastructure.facts import CheckStatus, evaluate, missing_facts, parse_facts
from app.modules.infrastructure.host_access import set_connector
from tests.fake_hosts import FakeCluster, FakeHost, host_key
from tests.test_cluster_lifecycle import API, register, ssh_credential

DOCS = Path(__file__).resolve().parents[2] / "documentation"


def base_facts(**overrides: str | None) -> dict[str, str]:
    """A healthy Fedora 44 server, as detect.sh reports it."""
    facts = {
        "detect_version": "2",
        "os_id": "fedora",
        "os_version_id": "44",
        "os_pretty_name": "Fedora Linux 44 (Server Edition)",
        "immutable_os": "no",
        "kernel": "6.17.1-300.fc44.x86_64",
        "arch": "x86_64",
        "cpu_cores": "4",
        "memory_mb": "7900",
        "swap_mb": "0",
        "primary_ip": "10.0.0.11",
        "systemd": "yes",
        "package_manager": "dnf5",
        "root_disk_free_gb": "80",
        "selinux": "Permissive",
        "nameservers": "10.0.0.2",
        "systemd_resolved": "inactive",
        "internet": "302",
        "has_admin_conf": "no",
        "has_kubelet_conf": "no",
        "inspection_complete": "yes",
    }
    for key, value in overrides.items():
        if value is None:
            facts.pop(key, None)
        else:
            facts[key] = value
    return facts


def status(facts: dict[str, str], key: str, *, sudo_ok: bool = True) -> tuple[str, str]:
    check = next(c for c in evaluate(facts, sudo_ok=sudo_ok) if c.key == key)
    return check.status.value, check.message


# ----------------------------------------------------------------------------- 04a: matrix and rules


# (os-release ID, VERSION_ID, PRETTY_NAME, expected) for every published family, plus near misses.
OS_RELEASES = [
    ("fedora", "43", "Fedora Linux 43 (Server Edition)", "pass"),
    ("fedora", "44", "Fedora Linux 44 (Cloud Edition)", "pass"),
    ("fedora", "45", "Fedora Linux 45 (Server Edition)", "pass"),
    ("fedora", "42", "Fedora Linux 42 (Server Edition)", "fail"),
    ("ubuntu", "22.04", "Ubuntu 22.04.5 LTS", "pass"),
    ("ubuntu", "24.04", "Ubuntu 24.04.3 LTS", "pass"),
    ("ubuntu", "25.04", "Ubuntu 25.04", "fail"),
    ("debian", "12", "Debian GNU/Linux 12 (bookworm)", "pass"),
    ("debian", "13", "Debian GNU/Linux 13 (trixie)", "pass"),
    ("debian", "11", "Debian GNU/Linux 11 (bullseye)", "fail"),
    ("rhel", "9.6", "Red Hat Enterprise Linux 9.6 (Plow)", "pass"),
    ("rhel", "8.10", "Red Hat Enterprise Linux 8.10 (Ootpa)", "pass"),
    ("rocky", "9.6", "Rocky Linux 9.6 (Blue Onyx)", "pass"),
    ("rocky", "8.10", "Rocky Linux 8.10 (Green Obsidian)", "pass"),
    ("almalinux", "9.6", "AlmaLinux 9.6 (Sage Margay)", "pass"),
    ("almalinux", "8.10", "AlmaLinux 8.10 (Cerulean Leopard)", "pass"),
    ("rhel", "7.9", "Red Hat Enterprise Linux Server 7.9 (Maipo)", "fail"),
    ("centos", "9", "CentOS Stream 9", "fail"),
    ("arch", "", "Arch Linux", "fail"),
]


@pytest.mark.parametrize(("os_id", "version", "pretty", "expected"), OS_RELEASES)
def test_each_family_is_evaluated_against_the_matrix(os_id: str, version: str, pretty: str, expected: str) -> None:
    result, message = status(base_facts(os_id=os_id, os_version_id=version, os_pretty_name=pretty), "os")
    assert result == expected
    assert pretty in message
    if expected == "fail":
        assert "not supported (supported: fedora 43/44/45" in message


def test_matrix_covers_every_family_and_version() -> None:
    listed = {(f["id"], v) for f in facts_mod.OS_FAMILIES for v in f["versions"]}
    tested = {(o, v.split(".")[0]) for o, v, _, e in OS_RELEASES if e == "pass"}
    tested |= {(o, v) for o, v, _, e in OS_RELEASES if e == "pass"}
    assert listed <= tested
    assert facts_mod.SUPPORTED_OS["fedora"] == {"43", "44", "45"}


def test_immutable_fedora_is_refused() -> None:
    result, message = status(base_facts(immutable_os="yes", os_pretty_name="Fedora CoreOS 44"), "os")
    assert result == "fail" and "immutable image" in message


def test_every_check_is_defined_and_always_reported() -> None:
    keys = [c.key for c in evaluate(base_facts(), sudo_ok=True)]
    assert keys == facts_mod.CHECK_KEYS
    assert all(c.status is CheckStatus.PASS for c in evaluate(base_facts(), sudo_ok=True))
    for definition in facts_mod.CHECKS:
        assert definition.meaning and definition.passes and definition.warns and definition.fails
        # Exactly one of warn/fail is "Never.": each check has a single non-pass outcome.
        assert (definition.warns == "Never.") != (definition.fails == "Never.")


def test_reference_endpoint_publishes_matrix_and_rules(client: TestClient) -> None:
    response = client.get(f"{API}/catalog/machine-inspection")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [f["id"] for f in body["supported_os"]] == ["fedora", "ubuntu", "debian", "rhel", "rocky", "almalinux"]
    assert body["supported_os"][0]["versions"] == ["43", "44", "45"]
    assert body["architectures"] == ["aarch64", "x86_64"]
    memory = next(c for c in body["checks"] if c["key"] == "memory")
    assert memory["fails"].startswith(f"Less than {facts_mod.MIN_MEMORY_MB} MB")
    assert [c["key"] for c in body["checks"]] == facts_mod.CHECK_KEYS


def test_published_document_matches_the_code() -> None:
    text = (DOCS / "machine-inspection.md").read_text()
    for family in facts_mod.OS_FAMILIES:
        assert f"| {family['name']} | `{family['id']}` | {', '.join(family['versions'])} |" in text, family["id"]
    for c in facts_mod.CHECKS:
        assert f"| {c.label} | {c.meaning} | {c.passes} | {c.warns} | {c.fails} |" in text, c.key


# ----------------------------------------------------------------------------- 04d: edge cases (unit)


def test_unknown_os() -> None:
    result, message = status(base_facts(os_id="unknown", os_version_id="", os_pretty_name=""), "os")
    assert result == "fail" and "could not be determined" in message


def test_missing_sudo() -> None:
    assert status(base_facts(), "sudo", sudo_ok=False)[0] == "fail"


def test_swap() -> None:
    assert status(base_facts(swap_mb="2048"), "swap") == (
        "warn",
        "2048 MB enabled; it is disabled during installation unless the cluster allows swap",
    )


def test_low_resources() -> None:
    low = base_facts(cpu_cores="1", memory_mb="1024", root_disk_free_gb="4")
    assert status(low, "cpu")[0] == "warn"
    assert status(low, "memory") == ("fail", "1024 MB; at least 1700 MB is required")
    assert status(low, "disk")[0] == "warn"
    assert status(base_facts(memory_mb="1700"), "memory")[0] == "pass"  # the threshold itself passes
    assert status(base_facts(root_disk_free_gb="10"), "disk")[0] == "pass"


def test_no_dns() -> None:
    result, message = status(base_facts(nameservers=""), "dns")
    assert result == "warn" and "no nameservers" in message
    assert status(base_facts(nameservers="127.0.0.53"), "dns")[0] == "warn"
    assert status(base_facts(nameservers="127.0.0.53", systemd_resolved="active"), "dns")[0] == "pass"


def test_unreadable_facts_are_never_read_as_zero() -> None:
    facts = base_facts(memory_mb="", cpu_cores=None, swap_mb=None, root_disk_free_gb="", arch=None, systemd=None)
    results = {c.key: (c.status.value, c.message) for c in evaluate(facts, sudo_ok=True)}
    assert results["memory"] == ("fail", "the amount of memory could not be determined")
    assert results["cpu"][0] == results["swap"][0] == results["disk"][0] == "warn"
    assert results["arch"][0] == results["systemd"][0] == "fail"
    assert "could not be determined" in results["swap"][1]


def test_missing_facts_and_truncated_output() -> None:
    assert missing_facts(base_facts()) == []
    assert missing_facts(base_facts(memory_mb="abc")) == ["memory_mb"]
    truncated = "\n".join(line for line in _render(base_facts()).splitlines()[:8])
    missing = missing_facts(parse_facts(truncated))
    assert "inspection_complete" in missing and "memory_mb" in missing
    assert facts_mod.describe_missing(["memory_mb", "inspection_complete"]) == (
        "Could not read memory_mb; the inspection output ended early"
    )


def _render(facts: dict[str, str]) -> str:
    return "\n".join(f"{k}={v}" for k, v in facts.items())


# ----------------------------------------------------------------------------- 04d: read-only

MUTATING = re.compile(
    r"\b(rm|mv|cp|tee|mkdir|touch|chmod|chown|ln|dd|truncate|install|useradd|swapoff|setenforce|modprobe|sysctl\s+-w|"
    r"(dnf5?|yum|apt-get|apt)\s+(install|remove|upgrade|update|erase)|rpm\s+-[iUe]|dpkg\s+-[ir]|"
    r"systemctl\s+(start|stop|restart|enable|disable|mask)|sed\s+-i|sudo)\b"
)


def test_detect_script_is_read_only() -> None:
    script = facts_mod.detect_script()
    body = [line.split("#", 1)[0] for line in script.splitlines() if not line.lstrip().startswith("#")]
    for line in body:
        assert not MUTATING.search(line), line
        # The only redirections are to /dev/null or between descriptors.
        for target in re.findall(r"(?<![0-9&])>{1,2}\s*([^\s;|)]+)", line):
            assert target in ("/dev/null", "&1", "&2"), line
    assert script.rstrip().endswith("kv inspection_complete yes")


# ----------------------------------------------------------------------------- through the API


@pytest.fixture
def server() -> Iterator[FakeHost]:
    fleet = FakeCluster()
    host = fleet.add("10.0.0.11:22", FakeHost("node-1", "10.0.0.11", host_key("n1"), os_id="fedora", os_version="44"))
    set_connector(fleet.connector())
    yield host
    set_connector(None)


@pytest.fixture
def machine_id(client: TestClient, server: FakeHost) -> str:
    return str(register(client, ssh_credential(client), "node-1", "10.0.0.11")["machine"]["id"])


def get(client: TestClient, machine_id: str) -> dict[str, Any]:
    return client.get(f"{API}/machines/{machine_id}").json()


def inspect(client: TestClient, machine_id: str) -> dict[str, Any]:
    return client.post(f"{API}/machines/{machine_id}/inspect", json={}).json()


def check(machine: dict[str, Any], key: str) -> dict[str, str]:
    return next(c for c in machine["checks"] if c["key"] == key)


def test_inspection_runs_only_read_only_commands(client: TestClient, server: FakeHost, machine_id: str) -> None:
    server.commands.clear()
    assert inspect(client, machine_id)["status"] == "succeeded"
    assert server.commands == ["true", "bash -s"]  # the sudo probe, then detect.sh without sudo
    assert server.calls == []  # no installer script ran


def test_successful_inspection_carries_its_time(client: TestClient, machine_id: str) -> None:
    machine = get(client, machine_id)
    assert machine["inspection_status"] == "succeeded"
    assert machine["inspected_at"] == machine["inspection_attempted_at"]
    assert machine["inspection_error"] is None and machine["inspection_changes"] == []


def test_partial_inspection_never_keeps_older_values(client: TestClient, server: FakeHost, machine_id: str) -> None:
    assert get(client, machine_id)["hardware"]["memory_mb"] == 4096
    server.facts_override = {"memory_mb": None, "inspection_complete": None}
    op = inspect(client, machine_id)
    assert op["status"] == "succeeded" and op["result"]["inspection"] == "partial"
    machine = get(client, machine_id)
    assert machine["inspection_status"] == "partial"
    assert machine["inspection_error"] == "Could not read memory_mb; the inspection output ended early"
    assert machine["hardware"]["memory_mb"] is None  # not the 4096 from the previous inspection
    assert check(machine, "memory") == {
        "key": "memory",
        "label": "Memory",
        "status": "fail",
        "message": "the amount of memory could not be determined",
    }
    assert machine["lifecycle_state"] == "error"


def test_failed_inspection_keeps_facts_but_marks_them_old(
    client: TestClient, server: FakeHost, machine_id: str
) -> None:
    good = get(client, machine_id)
    server.detect_error = "bash: /proc/meminfo: Input/output error"
    op = inspect(client, machine_id)
    assert op["status"] == "failed" and op["error"]["code"] == "inspection_failed"
    machine = get(client, machine_id)
    assert machine["inspection_status"] == "failed"
    assert "Input/output error" in machine["inspection_error"]
    assert machine["inspected_at"] == good["inspected_at"]  # facts are as old as they really are
    assert machine["inspection_attempted_at"] > good["inspected_at"]
    assert machine["hardware"] == good["hardware"]

    server.detect_error = None
    assert inspect(client, machine_id)["status"] == "succeeded"
    recovered = get(client, machine_id)
    assert recovered["inspection_status"] == "succeeded" and recovered["inspection_error"] is None
    assert recovered["inspected_at"] == recovered["inspection_attempted_at"] > good["inspected_at"]


def test_unreachable_inspection_is_marked_failed(client: TestClient, server: FakeHost, machine_id: str) -> None:
    server.reachable = False
    assert inspect(client, machine_id)["status"] == "failed"
    machine = get(client, machine_id)
    assert machine["inspection_status"] == "failed" and machine["inspected_at"] < machine["inspection_attempted_at"]


def test_os_upgrade_updates_support_and_explains_why(client: TestClient, server: FakeHost) -> None:
    server.os_version = "42"
    machine_id = str(register(client, ssh_credential(client), "node-1", "10.0.0.11")["machine"]["id"])
    before = get(client, machine_id)
    assert check(before, "os")["status"] == "fail" and before["lifecycle_state"] == "error"

    server.os_version = "44"
    server.facts_override = {"swap_mb": "2048"}
    op = inspect(client, machine_id)
    assert "Operating system: fedora 42 → fedora 44" in op["result"]["changes"]
    machine = get(client, machine_id)
    assert machine["lifecycle_state"] == "ready"
    assert check(machine, "os") == {
        "key": "os",
        "label": "Operating system",
        "status": "pass",
        "message": "fedora 44 is supported",
    }
    by_key = {(c["kind"], c["key"]): c for c in machine["inspection_changes"]}
    assert by_key[("fact", "pretty_name")] == {
        "kind": "fact",
        "key": "pretty_name",
        "label": "Operating system",
        "before": "fedora 42",
        "after": "fedora 44",
    }
    assert by_key[("check", "os")]["before"] == "fail" and by_key[("check", "os")]["after"] == "pass"
    assert by_key[("check", "os")]["reason"] == "fedora 44 is supported"
    assert by_key[("fact", "swap_mb")]["after"] == 2048 and by_key[("check", "swap")]["after"] == "warn"
    logs = "\n".join(e["message"] for e in client.get(f"{API}/operations/{op['id']}/logs").json())
    assert "Changed since the previous inspection: Operating system check: fail → pass" in logs

    # An unchanged re-inspection reports no changes.
    inspect(client, machine_id)
    assert get(client, machine_id)["inspection_changes"] == []


def test_checks_missing_from_older_records_count_as_passed() -> None:
    old_checks = [c for c in facts_mod.checks_to_json(evaluate(base_facts(), sudo_ok=True)) if c["key"] != "selinux"]
    current = facts_mod.checks_to_json(evaluate(base_facts(), sudo_ok=True))
    assert facts_mod.changes({"checks": old_checks}, {"checks": current}) == []
    warn = facts_mod.checks_to_json(evaluate(base_facts(selinux="Enforcing"), sudo_ok=True))
    found = facts_mod.changes({"checks": old_checks}, {"checks": warn})
    # Missing from the older record means it had passed: reported as pass -> warn, never "none".
    assert [(c["key"], c["before"], c["after"]) for c in found] == [("selinux", "pass", "warn")]
    # As on tsnode1 (live drill): a machine that joined a cluster since its pre-Step-5 inspection.
    joined = facts_mod.checks_to_json(evaluate(base_facts(has_kubelet_conf="yes"), sudo_ok=True))
    old_without = [c for c in old_checks if c["key"] != "existing_cluster"]
    found = facts_mod.changes({"checks": old_without}, {"checks": joined})
    assert [facts_mod.describe_change(c) for c in found] == [
        "Existing Kubernetes check: pass → warn (this machine already belongs to a Kubernetes cluster; "
        "it must be reset before joining a new one)"
    ]


def test_address_move_clears_facts_from_the_old_address(client: TestClient, server: FakeHost, machine_id: str) -> None:
    assert get(client, machine_id)["os_info"]["id"] == "fedora"
    response = client.patch(f"{API}/machines/{machine_id}/address", json={"host": "10.0.0.99"})
    assert response.status_code == 200 and response.json()["operation"]["status"] == "failed"
    machine = get(client, machine_id)
    assert machine["os_info"] == {} and machine["hardware"] == {} and machine["checks"] == []
    assert machine["inspected_at"] is None and machine["inspection_status"] == "failed"

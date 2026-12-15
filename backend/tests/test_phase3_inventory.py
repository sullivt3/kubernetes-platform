"""Phase 3 machine inventory: tenancy and cross-links, through real authorization.

Infrastructure follows the platform's tenant scope (kept unchanged by decision, December 15,
2026). Machines, provider connections and credentials carry an optional project. With a project
active, API reads see only that project's rows and new rows join it. The "entire organization"
context sees every row of the organization. Another organization sees nothing. Authentication,
memberships and API policies are real; only the identity provider's HTTP and the SSH hosts are
fixtures.
"""

from fastapi.testclient import TestClient

from app.db.session import get_session_factory
from app.modules.organizations.models import Organization, OrganizationMembership, Project
from tests.fake_hosts import FakeCluster
from tests.test_cluster_lifecycle import API, PRIVATE_KEY, spec
from tests.test_cluster_lifecycle import fleet as fleet
from tests.test_cluster_lifecycle import machines as machines
from tests.test_identity import identity  # noqa: F401


def _credential(identity, headers: dict[str, str], name: str) -> str:
    response = identity.client.post(
        f"{API}/credentials",
        headers=headers,
        json={"name": name, "kind": "ssh_private_key", "secret_value": PRIVATE_KEY},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _register(identity, headers: dict[str, str], credential_id: str) -> str:
    response = identity.client.post(
        f"{API}/machines",
        headers=headers,
        json={"name": "cp-1", "host": "10.0.0.11", "credential_id": credential_id},
    )
    assert response.status_code == 201, response.text
    return response.json()["machine"]["id"]


def test_infrastructure_follows_project_scope_and_is_hidden_from_other_organizations(
    identity, fleet: FakeCluster
) -> None:
    headers = {**identity.bearer(), "X-Organization-ID": str(identity.organization_id)}
    with get_session_factory()() as db:
        foreign = Organization(name="Phase 3 peer", slug="phase3-peer")
        peer_project = Project(organization_id=identity.organization_id, name="Phase 3 peer", slug="phase3-peer")
        db.add_all([foreign, peer_project])
        db.flush()
        db.add(OrganizationMembership(organization_id=foreign.id, user_id=identity.user_id, role="operator"))
        db.commit()
        foreign_id, peer_id = foreign.id, peer_project.id
    first = {**headers, "X-Project-ID": str(identity.project_id)}
    peer = {**headers, "X-Project-ID": str(peer_id)}
    whole = headers  # no project: the entire organization
    other = {**headers, "X-Organization-ID": str(foreign_id)}

    credential_id = _credential(identity, first, "fleet-key")
    machine_id = _register(identity, first, credential_id)

    # The registering project and the entire-organization view see the machine, its connection
    # and its credential.
    for context in (first, whole):
        listed = identity.client.get(f"{API}/machines", headers=context).json()
        assert [m["id"] for m in listed] == [machine_id]
        assert identity.client.get(f"{API}/machines/{machine_id}", headers=context).status_code == 200
        connections = identity.client.get(f"{API}/provider-connections", headers=context).json()
        assert any(c["provider_type"] == "ssh" and c["machine_count"] == 1 for c in connections)
        assert identity.client.get(f"{API}/credentials/{credential_id}", headers=context).status_code == 200

    # A sibling project and another organization see none of it; every machine route is 404.
    machine_routes = [
        ("GET", "", {}, None),
        ("POST", "/inspect", {}, {}),
        ("PATCH", "/address", {}, {"host": "10.0.0.21"}),
        ("DELETE", "", {"confirm": "cp-1"}, None),
        ("POST", "/power", {}, {"action": "start"}),
        ("POST", "/destroy", {"confirm": "cp-1"}, None),
    ]
    for label, context in (("sibling project", peer), ("other organization", other)):
        assert identity.client.get(f"{API}/machines", headers=context).json() == [], label
        for method, path, query, body in machine_routes:
            response = identity.client.request(
                method, f"{API}/machines/{machine_id}{path}", params=query, json=body, headers=context
            )
            assert response.status_code == 404, (label, method, path, response.status_code, response.text[:200])
        assert identity.client.get(f"{API}/credentials/{credential_id}", headers=context).status_code == 404, label
        connections = identity.client.get(f"{API}/provider-connections", headers=context).json()
        assert all(c["machine_count"] == 0 for c in connections), label

    # Names and addresses are unique per organization. A sibling project cannot reuse them: the
    # refusal is a clear conflict, not a server error.
    peer_credential = _credential(identity, peer, "peer-key")
    response = identity.client.post(
        f"{API}/machines",
        headers=peer,
        json={"name": "cp-1", "host": "10.0.0.11", "credential_id": peer_credential},
    )
    assert response.status_code == 409, (response.status_code, response.text[:300])

    # Another organization can register the same server separately (how the Phase 3 live run
    # isolates worker1 without touching its existing record).
    foreign_credential = _credential(identity, other, "fleet-key")
    foreign_machine = _register(identity, other, foreign_credential)
    assert foreign_machine != machine_id
    assert [m["id"] for m in identity.client.get(f"{API}/machines", headers=first).json()] == [machine_id]


def test_machine_responses_link_to_their_cluster_and_connection(
    client: TestClient,
    machines: dict[str, str],
) -> None:
    created = client.post(f"{API}/clusters", json={"spec": spec(machines)}).json()
    assert created["operation"]["status"] == "succeeded", created
    cluster_id = created["cluster"]["id"]
    listed = {m["name"]: m for m in client.get(f"{API}/machines").json()}
    for name, role in (("cp-1", "control_plane"), ("worker-1", "worker")):
        machine = listed[name]
        assert (machine["cluster_id"], machine["cluster_name"], machine["cluster_role"]) == (cluster_id, "prod", role)
        detail = client.get(f"{API}/machines/{machine['id']}").json()
        assert (detail["cluster_id"], detail["cluster_name"], detail["cluster_role"]) == (cluster_id, "prod", role)
        assert detail["provider_connection_id"] == machine["provider_connection_id"]
        assert detail["connection_name"] and detail["provider_type"] == "ssh"
    connection = client.get(f"{API}/provider-connections/{listed['cp-1']['provider_connection_id']}").json()
    assert connection["machine_count"] == 3


def test_unassigned_machines_have_no_cluster_link(
    client: TestClient,
    machines: dict[str, str],
) -> None:
    for machine in client.get(f"{API}/machines").json():
        assert machine["cluster_id"] is None and machine["cluster_name"] is None and machine["cluster_role"] is None
        # Registered servers have no provider power report, so no observation time.
        assert machine["power_state"] == "unknown" and machine["power_observed_at"] is None


def test_registering_in_a_project_uses_that_projects_own_ssh_connection(identity, fleet: FakeCluster) -> None:
    """Regression: with the built-in SSH connection at the organization level (as on the lab), a
    project registration used to fail with a server error on the organization-wide name rule."""
    whole = {**identity.bearer(), "X-Organization-ID": str(identity.organization_id)}
    project = {**whole, "X-Project-ID": str(identity.project_id)}
    org_credential = _credential(identity, whole, "org-key")
    response = identity.client.post(
        f"{API}/machines", headers=whole, json={"name": "cp-1", "host": "10.0.0.11", "credential_id": org_credential}
    )
    assert response.status_code == 201, response.text
    org_connection = response.json()["machine"]["provider_connection_id"]

    project_credential = _credential(identity, project, "project-key")
    response = identity.client.post(
        f"{API}/machines",
        headers=project,
        json={"name": "worker-1", "host": "10.0.0.12", "credential_id": project_credential},
    )
    assert response.status_code == 201, response.text
    project_connection = response.json()["machine"]["provider_connection_id"]
    assert project_connection != org_connection

    # Each scope sees its own built-in connection; the organization view sees both machines.
    project_ssh = [
        c
        for c in identity.client.get(f"{API}/provider-connections", headers=project).json()
        if c["provider_type"] == "ssh"
    ]
    assert [(c["id"], c["machine_count"]) for c in project_ssh] == [(project_connection, 1)]
    names = sorted(m["name"] for m in identity.client.get(f"{API}/machines", headers=whole).json())
    assert names == ["cp-1", "worker-1"]

    # A second registration in the project reuses its connection rather than creating another.
    response = identity.client.post(
        f"{API}/machines",
        headers=project,
        json={"name": "worker-2", "host": "10.0.0.13", "credential_id": project_credential},
    )
    assert response.status_code == 201, response.text
    assert response.json()["machine"]["provider_connection_id"] == project_connection

    # The organization-wide name and address rule still holds across scopes, as a clear conflict.
    for name, host in (("cp-1", "10.0.0.99"), ("other", "10.0.0.11")):
        response = identity.client.post(
            f"{API}/machines", headers=project, json={"name": name, "host": host, "credential_id": project_credential}
        )
        assert response.status_code == 409, (name, host, response.status_code, response.text[:200])
        assert "already registered in this organization" in response.json()["error"]["message"]

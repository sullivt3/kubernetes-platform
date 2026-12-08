"""Phase 1 acceptance boundaries through real OIDC, PostgreSQL and API routing."""

import uuid

import pytest

from app.db.session import get_session_factory
from app.modules.cluster_lifecycle.models import Cluster
from app.modules.infrastructure.models import Machine, ProviderConnection
from app.modules.organizations.models import Organization, OrganizationMembership, Project
from app.modules.providers.types import ProviderType
from tests.fake_kube import kubeconfig_text
from tests.test_identity import identity  # noqa: F401
from tests.test_workloads import store  # noqa: F401

API = "/api/v1"


def register(identity, name, headers):
    response = identity.client.post(
        API + "/clusters/import", headers=headers, json={"name": name, "kubeconfig": kubeconfig_text()}
    )
    assert response.status_code == 202
    return response.json()["cluster_id"]


def test_two_organizations_and_projects_isolate_inventory_search_and_direct_ids(identity, store):
    headers = {**identity.bearer(), "X-Organization-ID": str(identity.organization_id)}
    with get_session_factory()() as db:
        foreign = Organization(name="Acceptance peer", slug="acceptance-peer")
        second_project = Project(organization_id=identity.organization_id, name="Peer project", slug="acceptance-peer")
        db.add_all([foreign, second_project])
        db.flush()
        db.add(OrganizationMembership(organization_id=foreign.id, user_id=identity.user_id, role="operator"))
        db.commit()
        foreign_id, peer_project_id = foreign.id, second_project.id
    first = {**headers, "X-Project-ID": str(identity.project_id)}
    peer = {**headers, "X-Project-ID": str(peer_project_id)}
    other = {**headers, "X-Organization-ID": str(foreign_id)}
    # Identical names across organizations and metadata queries cannot bypass scope.
    a = register(identity, "acceptance-shared", first)
    b = register(identity, "acceptance-peer", peer)
    c = register(identity, "acceptance-shared", other)
    with get_session_factory()() as db:
        machine_ids = []
        for cid in (a, b, c):
            cluster = db.get(Cluster, uuid.UUID(cid))
            connection = ProviderConnection(
                organization_id=cluster.organization_id,
                project_id=cluster.project_id,
                name="acceptance-connection-" + cid,
                provider_type=ProviderType.SSH,
            )
            db.add(connection)
            db.flush()
            machine = Machine(
                organization_id=cluster.organization_id,
                project_id=cluster.project_id,
                provider_connection_id=connection.id,
                name="acceptance-machine",
                external_id=cid,
            )
            db.add(machine)
            db.flush()
            machine_ids.append(str(machine.id))
        db.commit()
    for context, allowed, excluded, machine in [
        (first, a, (b, c), machine_ids[0]),
        (peer, b, (a, c), machine_ids[1]),
        (other, c, (a, b), machine_ids[2]),
    ]:
        client = identity.client
        assert [row["id"] for row in client.get(API + "/clusters", headers=context).json()] == [allowed]
        assert [row["id"] for row in client.get(API + "/machines", headers=context).json()] == [machine]
        report = client.get(API + "/search/resources", headers=context, params={"q": "acceptance"}).json()
        assert {row["resource_id"] for row in report["items"] if row["kind"] == "cluster"} == {allowed}
        assert {row["resource_id"] for row in report["items"] if row["kind"] == "machine"} == {machine}
        assert {row["cluster_id"] for row in report["coverage"] if row["cluster_id"]} == {allowed}
        store.requests.clear()
        for hidden in excluded:
            paths = [
                f"/clusters/{hidden}",
                f"/clusters/{hidden}/health",
                f"/clusters/{hidden}/nodes",
                f"/clusters/{hidden}/namespaces",
                f"/clusters/{hidden}/pods",
                f"/clusters/{hidden}/resources/services/default/shared",
            ]
            for path in paths:
                assert client.get(API + path, headers=context).status_code == 404
            assert (
                client.get(
                    API + "/search/resources", headers=context, params={"q": "acceptance", "cluster_id": hidden}
                ).status_code
                == 404
            )
        for hidden_machine in set(machine_ids) - {machine}:
            assert client.get(API + f"/machines/{hidden_machine}", headers=context).status_code == 404
        assert store.requests == [], "An inaccessible direct ID reached the Kubernetes transport"
    # Returning to organization scope includes its two projects, never its peer organization.
    found = identity.client.get(
        API + "/search/resources", headers=headers, params={"q": "acceptance", "kind": "cluster"}
    ).json()
    assert {row["resource_id"] for row in found["items"]} == {a, b}


@pytest.mark.parametrize("role", ["viewer", "operator"])
def test_read_roles_preserve_search_but_enforce_mutation_permissions(identity, store, role):
    headers = identity.bearer()
    cid = register(identity, "acceptance-role", headers)
    service = store.put(
        {
            "apiVersion": "v1",
            "kind": "Service",
            "metadata": {"name": "acceptance-service"},
            "spec": {"type": "ClusterIP"},
        }
    )
    identity.role(role)
    assert (
        identity.client.get(
            API + f"/clusters/{cid}/resources/services/default/acceptance-service", headers=headers
        ).status_code
        == 200
    )
    result = identity.client.get(
        API + "/search/resources", headers=headers, params={"q": "acceptance-service", "cluster_id": cid}
    ).json()
    assert result["items"][0]["resource_id"] == service["metadata"]["uid"]
    store.requests.clear()
    response = identity.client.put(
        API + f"/clusters/{cid}/connection", headers=headers, json={"server_override": "https://127.0.0.1:16443"}
    )
    assert response.status_code == (403 if role == "viewer" else 202)
    if role == "viewer":
        assert not store.requests


def test_selected_namespace_search_distinguishes_same_names_and_recovers_from_refusal(identity, store, monkeypatch):
    headers = identity.bearer()
    cid = register(identity, "acceptance-recovery", headers)
    for ns in ("apps-one", "apps-two"):
        store.put_namespace(ns)
        store.put({"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "acceptance-shared", "namespace": ns}})
    params = {"q": "acceptance-shared", "kind": "pod", "cluster_id": cid, "namespace": "apps-one"}
    original = store.request
    refused = True

    def transport(method, path, **kwargs):
        if refused and path == "/api/v1/namespaces/apps-one/pods":
            return 403, b'{"message":"sensitive-upstream-sentinel"}'
        return original(method, path, **kwargs)

    monkeypatch.setattr(store, "request", transport)
    response = identity.client.get(API + "/search/resources", headers=headers, params=params)
    assert response.status_code == 200 and response.json()["partial"]
    assert response.json()["coverage"][0]["state"] == "forbidden"
    assert not response.json()["items"] and "sensitive-upstream-sentinel" not in response.text
    refused = False
    recovered = identity.client.get(API + "/search/resources", headers=headers, params=params).json()
    assert not recovered["partial"] and [h["namespace"] for h in recovered["items"]] == ["apps-one"]
    empty = identity.client.get(
        API + "/search/resources", headers=headers, params={**params, "q": "no-such-acceptance-pod"}
    ).json()
    assert not empty["partial"] and empty["items"] == []

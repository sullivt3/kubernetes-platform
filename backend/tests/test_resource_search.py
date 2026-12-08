"""Search scope, metadata allowlist, completeness and slow-peer isolation."""

import json
import threading
import time
import uuid
from dataclasses import replace

import pytest

from app.core.secrets import get_secret_store
from app.db.session import get_session_factory
from app.modules.cluster_lifecycle.models import Cluster
from app.modules.organizations.models import Organization, Project
from app.modules.organizations.scope import scope_session
from app.modules.resource_search import service as search
from tests.fake_kube import kubeconfig_text
from tests.test_identity import identity  # noqa: F401
from tests.test_workloads import cluster_id, store  # noqa: F401

URL = "/api/v1/search/resources"


def seed(store):
    for kind, version, name in [
        ("Node", "v1", "needle-node"),
        ("Pod", "v1", "needle-pod"),
        ("Deployment", "apps/v1", "needle-deploy"),
        ("Service", "v1", "needle-service"),
    ]:
        store.put(
            {
                "apiVersion": version,
                "kind": kind,
                "metadata": {
                    "name": name,
                    "namespace": "default",
                    "labels": {"team": "Needle-label"},
                    "annotations": {"private": "annotation-sentinel"},
                },
                "spec": {"replicas": 2, "type": "ClusterIP", "private": "spec-sentinel"},
                "status": {"phase": "Running", "readyReplicas": 1},
            }
        )
    store.put_namespace("needle-space")


def test_all_kinds_metadata_identity_and_no_contents(client, cluster_id, store):
    seed(store)
    response = client.get(URL, params={"q": "NEEDLE", "cluster_id": cluster_id})
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    assert client.get(URL, params={"q": "  NEEDLE  ", "kind": "pod"}).json()["query"] == "needle"
    report = response.json()
    assert report["query"] == "needle" and report["scope"] == "selected_cluster"
    assert {h["kind"] for h in report["items"]} == {"node", "pod", "deployment", "service", "namespace"}
    assert all(h["cluster_id"] == cluster_id and h["cluster_name"] == "prod" for h in report["items"])
    assert all(h["resource_id"] and h["observed_at"] for h in report["items"])
    assert all(c["state"] == "complete" for c in report["coverage"]) and not report["partial"]
    assert "spec-sentinel" not in response.text and "annotation-sentinel" not in response.text
    assert not any("/secrets" in path for _, path, _ in store.requests)


def test_label_namespace_matching_and_scoped_reads(client, cluster_id, store):
    seed(store)
    store.put_namespace("other")
    store.put({"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "elsewhere", "namespace": "other"}})
    result = client.get(URL, params={"q": "needle-label", "kind": "pod", "cluster_id": cluster_id}).json()
    assert [h["name"] for h in result["items"]] == ["needle-pod"]
    result = client.get(
        URL, params={"q": "default", "kind": "pod", "namespace": "default", "cluster_id": cluster_id}
    ).json()
    assert [h["name"] for h in result["items"]] == ["needle-pod"]
    assert any(path == "/api/v1/namespaces/default/pods" for _, path, _ in store.requests)


def test_reserved_sessions_hidden_even_without_kind(client, cluster_id, store):
    reserved = "kp-shell-" + "a" * 32
    store.put_namespace(reserved)
    store.put({"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "needle-private", "namespace": reserved}})
    assert not client.get(URL, params={"q": "needle", "kind": "pod"}).json()["items"]
    assert not client.get(URL, params={"q": "kp-shell", "kind": "namespace"}).json()["items"]
    assert client.get(URL, params={"q": "needle", "namespace": reserved}).status_code == 403


@pytest.mark.parametrize(
    "params",
    [
        {"q": "a"},
        {"q": "  "},
        {"q": "a" * 129},
        {"q": "ok", "kind": "secret"},
        {"q": "ok", "limit": 101},
        {"q": "ok", "namespace": "../secrets"},
        {"q": "ok", "cluster_id": "bad"},
    ],
)
def test_query_bounds(client, params):
    assert client.get(URL, params=params).status_code == 422


def test_ranking_and_result_limit_explicit(client, cluster_id, store):
    for name in ["xneedle", "needle-more", "needle"]:
        store.put({"apiVersion": "v1", "kind": "Pod", "metadata": {"name": name}})
    result = client.get(URL, params={"q": "needle", "kind": "pod", "limit": 2}).json()
    assert [h["name"] for h in result["items"]] == ["needle", "needle-more"]
    assert result["partial"] and result["results_truncated"]


def test_remote_failure_redacts_body_and_keeps_other_kinds(client, cluster_id, store, monkeypatch):
    seed(store)
    original = store.request

    def request(method, path, **kwargs):
        if path == "/api/v1/services":
            return 403, json.dumps({"message": "private-error-sentinel"}).encode()
        return original(method, path, **kwargs)

    monkeypatch.setattr(store, "request", request)
    response = client.get(URL, params={"q": "needle"})
    result = response.json()
    assert result["partial"] and "private-error-sentinel" not in response.text
    assert any(h["kind"] == "pod" for h in result["items"])
    assert next(c for c in result["coverage"] if c["kind"] == "service")["state"] == "forbidden"


def test_inventory_and_cluster_caps_are_explicit(client, cluster_id, store, monkeypatch):
    seed(store)
    monkeypatch.setattr(search, "MAX_SCAN", 1)
    result = client.get(URL, params={"q": "needle", "kind": "namespace"}).json()
    assert result["partial"] and result["coverage"][0]["state"] == "truncated"
    assert result["coverage"][0]["scanned"] == 1
    client.post("/api/v1/clusters/import", json={"name": "second", "kubeconfig": kubeconfig_text()})
    monkeypatch.setattr(search, "MAX_CLUSTERS", 1)
    result = client.get(URL, params={"q": "needle", "kind": "pod"}).json()
    assert result["clusters_truncated"] and result["partial"]


def test_repeated_continuation_is_bounded(client, cluster_id, store, monkeypatch):
    original = store.request

    def request(method, path, **kwargs):
        if path == "/api/v1/pods":
            return 200, json.dumps({"items": [], "metadata": {"continue": "again"}}).encode()
        return original(method, path, **kwargs)

    monkeypatch.setattr(store, "request", request)
    result = client.get(URL, params={"q": "needle", "kind": "pod"}).json()
    assert result["partial"] and result["coverage"][0]["state"] == "truncated"


def test_busy_pool_does_not_queue_or_hide_database_hits(client, cluster_id):
    for _ in range(8):
        assert search._SLOTS.acquire(blocking=False)
    try:
        result = client.get(URL, params={"q": "prod"}).json()
        assert any(h["kind"] == "cluster" for h in result["items"])
        assert result["partial"] and any(c["state"] == "busy" for c in result["coverage"])
    finally:
        for _ in range(8):
            search._SLOTS.release()


def test_slow_peer_returns_by_deadline_with_fast_peer_hits(client, cluster_id, store, monkeypatch):
    seed(store)
    second = client.post("/api/v1/clusters/import", json={"name": "second", "kubeconfig": kubeconfig_text()}).json()[
        "cluster_id"
    ]
    release, finished = threading.Event(), threading.Event()

    class Slow:
        def request(self, method, path, **kwargs):
            release.wait(5)
            finished.set()
            return 200, b'{"items": []}'

    monkeypatch.setattr(
        search, "api_for", lambda session, secrets, c: Slow() if str(c.id) == cluster_id else search_api
    )
    from app.modules.kubernetes.reserved import ReservedAPI

    search_api = ReservedAPI(store)
    monkeypatch.setattr(search, "DEADLINE_SECONDS", 0.3)
    start = time.monotonic()
    try:
        result = client.get(URL, params={"q": "needle"}).json()
        assert time.monotonic() - start < 1.5
        assert result["partial"] and any(c["state"] == "timeout" for c in result["coverage"])
        assert any(h["cluster_id"] == second for h in result["items"])
    finally:
        release.set()
        assert finished.wait(2)
        # Wait for all admitted slow calls to release process slots before the next test.
        for _ in range(100):
            if search._SLOTS._value == 8:
                break
            time.sleep(0.01)
        assert search._SLOTS._value == 8


def test_local_inventory_literal_matching_and_no_remote_reads(client, cluster_id, store, monkeypatch):
    monkeypatch.setattr(search, "api_for", lambda *args: pytest.fail("Database-only search opened a connection"))
    found = client.get(URL, params={"q": "prod", "kind": "cluster"}).json()
    assert [h["resource_id"] for h in found["items"]] == [cluster_id]
    assert not client.get(URL, params={"q": "p%", "kind": "cluster"}).json()["items"]
    assert not client.get(URL, params={"q": "p_", "kind": "cluster"}).json()["items"]
    assert client.get(URL, params={"q": "prod", "cluster_id": str(uuid.uuid4())}).status_code == 404


def test_project_and_organization_scopes(session, principal, client, cluster_id, store):
    source = session.get(Cluster, uuid.UUID(cluster_id))
    other_org = Organization(name="Other", slug="other-search")
    session.add(other_org)
    session.flush()
    project = Project(organization_id=principal.organization_id, name="Restricted", slug="restricted-search")
    session.add(project)
    session.flush()

    def cluster(name, org, project_id):
        return Cluster(
            name=name,
            organization_id=org,
            project_id=project_id,
            origin=source.origin,
            distribution=source.distribution,
        )

    foreign = cluster("foreign-needle", other_org.id, None)
    hidden = cluster("hidden-needle", principal.organization_id, project.id)
    session.add_all([foreign, hidden])
    session.commit()
    response = client.get(URL, params={"q": "needle", "kind": "cluster"})
    assert [h["name"] for h in response.json()["items"]] == ["hidden-needle"]
    assert client.get(URL, params={"q": "needle", "cluster_id": str(foreign.id)}).status_code == 404
    scoped_principal = replace(principal, project_id=source.project_id)
    # Use a distinct active project to exercise both explicit and ORM read constraints.
    scoped_principal = replace(scoped_principal, project_id=project.id)
    with scope_session(get_session_factory()(), scoped_principal) as db:
        report = search.search(
            db,
            get_secret_store(),
            scoped_principal,
            query="needle",
            cluster_id=None,
            kinds=["cluster"],
            namespace=None,
            limit=30,
        )
        assert [h.name for h in report.items] == ["hidden-needle"]
        with pytest.raises(Exception, match="Cluster not found"):
            search.search(
                db,
                get_secret_store(),
                scoped_principal,
                query="prod",
                cluster_id=source.id,
                kinds=["cluster"],
                namespace=None,
                limit=30,
            )


def test_oidc_roles_and_unauthenticated_access(identity, store):
    assert identity.client.get(URL, params={"q": "needle"}).status_code == 401
    for role in ["viewer", "operator", "org-admin"]:
        identity.role(role)
        assert identity.client.get(URL, params={"q": "needle"}, headers=identity.bearer()).status_code == 200
    identity.role("member")
    assert identity.client.get(URL, params={"q": "needle"}, headers=identity.bearer()).status_code == 403


def test_machine_name_address_and_selected_membership(client, cluster_id, session, principal):
    from app.modules.cluster_lifecycle.models import ClusterMachine, NodeRole
    from app.modules.infrastructure.models import Machine, ProviderConnection
    from app.modules.providers.types import ProviderType

    connection = ProviderConnection(
        organization_id=principal.organization_id, name="search-hosts", provider_type=ProviderType.SSH
    )
    session.add(connection)
    session.flush()
    machines = [
        Machine(
            organization_id=principal.organization_id,
            provider_connection_id=connection.id,
            external_id=name,
            name=name,
            ssh_host=host,
        )
        for name, host in [("needle-assigned", "192.0.2.11"), ("needle-unassigned", "192.0.2.12")]
    ]
    session.add_all(machines)
    session.flush()
    session.add(ClusterMachine(cluster_id=uuid.UUID(cluster_id), machine_id=machines[0].id, role=NodeRole.WORKER))
    session.commit()
    assert len(client.get(URL, params={"q": "needle", "kind": "machine"}).json()["items"]) == 2
    found = client.get(URL, params={"q": "needle", "kind": "machine", "cluster_id": cluster_id}).json()
    assert [h["name"] for h in found["items"]] == ["needle-assigned"]
    found = client.get(URL, params={"q": "192.0.2.12", "kind": "machine"}).json()
    assert [h["resource_id"] for h in found["items"]] == [str(machines[1].id)]


def test_database_match_cap_and_absent_connection(client, cluster_id, session, store, monkeypatch):
    source = session.get(Cluster, uuid.UUID(cluster_id))
    client.post("/api/v1/clusters/import", json={"name": "prod-other", "kubeconfig": kubeconfig_text()})
    monkeypatch.setattr(search, "MAX_DATABASE_MATCHES", 1)
    result = client.get(URL, params={"q": "prod", "kind": "cluster"}).json()
    assert len(result["items"]) == 1 and result["partial"]
    assert result["coverage"][0]["state"] == "truncated"
    source.access_credential_id = None
    session.commit()
    result = client.get(URL, params={"q": "needle", "kind": "pod", "cluster_id": cluster_id}).json()
    assert result["coverage"][0]["state"] == "skipped" and result["partial"]


def test_transport_bounds_and_annotations_not_searchable(client, cluster_id, store, monkeypatch):
    seed(store)
    from app.modules.kubernetes.reserved import ReservedAPI

    calls = []

    class Transport:
        def request(self, method, path, **kwargs):
            calls.append(kwargs)
            return store.request(method, path, params=kwargs.get("params"))

    monkeypatch.setattr(search, "api_for", lambda *args: ReservedAPI(Transport()))
    result = client.get(URL, params={"q": "annotation-sentinel", "kind": "pod"}).json()
    assert not result["items"] and not result["partial"]
    assert all(0 < c["timeout"] <= 2 for c in calls)
    # ReservedAPI enforces the byte cap even on legacy/custom transports.
    monkeypatch.setattr(Transport, "request", lambda *args, **kwargs: (200, b" " * (1024 * 1024 + 1)))
    result = client.get(URL, params={"q": "needle", "kind": "pod"}).json()
    assert result["partial"] and result["coverage"][0]["state"] == "unavailable"


def test_project_filter_over_real_oidc_dependencies(identity, store):
    headers = identity.bearer()
    cid = identity.client.post(
        "/api/v1/clusters/import", headers=headers, json={"name": "needle-org", "kubeconfig": kubeconfig_text()}
    ).json()["cluster_id"]
    selected = {**headers, "X-Project-ID": str(identity.project_id)}
    response = identity.client.get(URL, headers=selected, params={"q": "needle", "kind": "cluster"})
    assert response.status_code == 200 and response.json()["items"] == []
    assert identity.client.get(URL, headers=selected, params={"q": "needle", "cluster_id": cid}).status_code == 404
    assert (
        len(identity.client.get(URL, headers=headers, params={"q": "needle", "kind": "cluster"}).json()["items"]) == 1
    )


def test_search_targets_retain_uids_in_live_detail_views(client, cluster_id, store):
    seed(store)
    result = client.get(URL, params={"q": "needle", "cluster_id": cluster_id}).json()
    node = next(h for h in result["items"] if h["kind"] == "node")
    assert client.get(f"/api/v1/clusters/{cluster_id}/nodes/{node['name']}").json()["uid"] == node["resource_id"]
    namespace = next(h for h in result["items"] if h["kind"] == "namespace")
    rows = client.get(f"/api/v1/clusters/{cluster_id}/namespaces").json()
    assert next(n for n in rows if n["name"] == namespace["name"])["uid"] == namespace["resource_id"]
    for kind, plural in [("pod", "pods"), ("deployment", "deployments"), ("service", "services")]:
        hit = next(h for h in result["items"] if h["kind"] == kind)
        detail = client.get(f"/api/v1/clusters/{cluster_id}/resources/{plural}/{hit['namespace']}/{hit['name']}")
        assert detail.status_code == 200
        assert detail.json()["object"]["metadata"]["uid"] == hit["resource_id"]

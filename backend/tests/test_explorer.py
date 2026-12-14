"""Generic explorer: bounded catalog, scoped metadata reads, audited reveal and reviewed dynamic changes."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import yaml
from sqlalchemy import select

from app.db.session import get_session_factory
from app.modules.auditing.models import AuditEvent
from app.modules.kubernetes import client as kc
from app.modules.kubernetes import explorer as ex
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.modules.organizations.models import Organization, OrganizationMembership, Project
from tests import fake_store
from tests.fake_kube import kubeconfig_text
from tests.test_gitops import VersionedStore
from tests.test_identity import IdentityHarness, identity  # noqa: F401

GROUP = "validation.example.com"
SENTINEL = "test-only-explorer-value-sentinel"
VERBS = ["create", "delete", "get", "list", "patch", "update", "watch"]
WIDGETS = f"/apis/{GROUP}/v1/namespaces/default/widgets"
LEASES = "/apis/coordination.k8s.io/v1/namespaces/default/leases"


class ExplorerStore(VersionedStore):
    """FakeStore plus /api, /apis, /openapi/v3, verbs, subresources and injectable failures."""

    def __init__(self):
        super().__init__()
        self.failures: dict[str, int] = {}  # discovery path -> HTTP status
        self.bodies: dict[str, bytes] = {}  # path -> raw body override

    def groups(self):
        return sorted({gv for gv in fake_store.RESOURCES if gv != "v1"} | {"metrics.k8s.io/v1beta1"})

    def request(self, method, path, *, params=None, body=None, content_type="application/json", **kwargs):
        if path in self.failures:
            return self._err(self.failures[path], SENTINEL)
        if path in self.bodies:
            return 200, self.bodies[path]
        if method == "GET" and path == "/api":
            return self._ok({"versions": ["v1"]})
        if method == "GET" and path == "/apis":
            groups: dict[str, list[str]] = {}
            for gv in self.groups():
                group, version = gv.split("/")
                groups.setdefault(group, []).append(version)
            return self._ok(
                {
                    "groups": [
                        {
                            "name": g,
                            "versions": [{"groupVersion": f"{g}/{v}", "version": v} for v in vs],
                            "preferredVersion": {"version": vs[0]},
                        }
                        for g, vs in groups.items()
                    ]
                }
            )
        if method == "GET" and path == "/openapi/v3":
            return self._ok({"paths": {"api/v1": {}, "apis/apps/v1": {}, "apis/coordination.k8s.io/v1": {}}})
        if method == "GET" and path == "/apis/metrics.k8s.io/v1beta1":
            return self._err(503, SENTINEL)
        discovery = "v1" if path == "/api/v1" else path.removeprefix("/apis/")
        if method == "GET" and discovery in fake_store.RESOURCES and path.count("/") <= 3:
            resources = []
            for plural, kind, namespaced in fake_store.RESOURCES[discovery]:
                verbs = ["get", "list"] if kind == "Lease" and discovery.endswith("readonly/v1") else VERBS
                resources.append({"name": plural, "kind": kind, "namespaced": namespaced, "verbs": verbs})
                for sub in {"deployments": ["scale", "status"], "pods": ["exec", "log"], "widgets": ["status"]}.get(
                    plural, []
                ):
                    resources.append({"name": f"{plural}/{sub}", "kind": kind, "namespaced": namespaced})
            return self._ok({"resources": resources})
        return super().request(method, path, params=params, body=body, content_type=content_type, **kwargs)


def install_definition(store, *, served=True):
    return store.put(
        {
            "apiVersion": "apiextensions.k8s.io/v1",
            "kind": "CustomResourceDefinition",
            "metadata": {"name": "widgets." + GROUP},
            "spec": {
                "group": GROUP,
                "scope": "Namespaced",
                "names": {"kind": "Widget", "plural": "widgets"},
                "versions": [
                    {
                        "name": "v1",
                        "served": served,
                        "storage": True,
                        "schema": {"openAPIV3Schema": {"type": "object", "description": SENTINEL}},
                    }
                ],
            },
            "status": {
                "conditions": [{"type": "Established", "status": "True"}, {"type": "NamesAccepted", "status": "True"}]
            },
        }
    )


@pytest.fixture
def resources(monkeypatch):
    monkeypatch.setitem(
        fake_store.RESOURCES,
        "apiextensions.k8s.io/v1",
        [("customresourcedefinitions", "CustomResourceDefinition", False)],
    )
    monkeypatch.setitem(fake_store.RESOURCES, GROUP + "/v1", [("widgets", "Widget", True)])
    monkeypatch.setitem(fake_store.RESOURCES, "coordination.k8s.io/v1", [("leases", "Lease", True)])


@pytest.fixture
def env(client, resources):
    store = ExplorerStore()
    install_definition(store)
    kc.set_client_factory(store.factory)
    try:
        created = client.post(
            "/api/v1/clusters/import", json={"name": "explorer-test", "kubeconfig": kubeconfig_text()}
        )
        assert created.status_code == 202, created.text
        yield client, f"/api/v1/clusters/{created.json()['cluster_id']}/explorer", store
    finally:
        kc.set_client_factory(None)


def descriptors(client, base, **params):
    response = client.get(base + "/catalog", params=params)
    assert response.status_code == 200, response.text
    assert SENTINEL not in response.text
    return response.json(), {(d["group"], d["version"], d["resource"]): d for d in response.json()["descriptors"]}


def widget(name="proof", **spec):
    return {
        "apiVersion": GROUP + "/v1",
        "kind": "Widget",
        "metadata": {"name": name, "namespace": "default"},
        "spec": {"size": 1, "token": SENTINEL, **spec},
    }


def ident(resource="widgets", group=GROUP, version="v1", **extra):
    return {"group": group, "version": version, "resource": resource, **extra}


def review(client, base, action, *, status=200, **body):
    response = client.post(
        base + "/reviews", json={**ident(), "namespace": "default", "name": "proof", "action": action, **body}
    )
    assert response.status_code == status, response.text
    assert SENTINEL not in response.text
    return response.json()


def execute(client, base, reviewed, confirm=None, status=200):
    response = client.post(
        base + "/execute", json={"review_id": reviewed["id"], "confirm": confirm or reviewed["name"]}
    )
    assert response.status_code == status, response.text
    assert SENTINEL not in response.text
    return response.json()


def identity_of(store, path):
    meta = store.objects[path]["metadata"]
    return {"expected_uid": meta["uid"], "expected_resource_version": meta["resourceVersion"]}


def test_catalog_discovers_beyond_registry_with_policy_and_partial_sources(env):
    client, base, _store = env
    data, by = descriptors(client, base)
    lease = by[("coordination.k8s.io", "v1", "leases")]
    assert lease["source"] == "api" and lease["schema"] == "openapi_v3" and lease["namespaced"]
    assert lease["policy"]["registry_key"] is None and lease["policy"]["content"] == "withheld"
    assert lease["policy"]["mutations"] == {
        "mode": None,
        "enabled": False,
        "actions": [],
        "reason": "Not classified for generic changes; inspect only",
    }
    widgets = by[(GROUP, "v1", "widgets")]
    assert widgets["source"] == "crd" and widgets["schema"] == "structural" and widgets["subresources"] == ["status"]
    assert widgets["crd_definition"] == "widgets." + GROUP and widgets["preferred"]
    assert widgets["policy"]["mutations"]["mode"] == "custom_resource"
    assert widgets["policy"]["mutations"]["actions"] == ["create", "update", "merge_patch", "delete"]
    deployments = by[("apps", "v1", "deployments")]
    assert deployments["policy"]["registry_key"] == "deployments" and deployments["subresources"] == ["scale", "status"]
    assert deployments["policy"]["mutations"]["mode"] == "workload"
    secrets = by[("", "v1", "secrets")]
    assert secrets["policy"]["content"] == "secret_reveal" and not secrets["policy"]["mutations"]["enabled"]
    crds = by[("apiextensions.k8s.io", "v1", "customresourcedefinitions")]
    assert "definition lifecycle" in crds["policy"]["mutations"]["reason"]
    roles = by[("rbac.authorization.k8s.io", "v1", "roles")]
    assert "Security resource" in roles["policy"]["mutations"]["reason"]
    assert {"source": "metrics.k8s.io/v1beta1", "reason": "unavailable"} in data["partial"]
    assert ("", "v1", "pods/exec") not in by and by[("", "v1", "pods")]["subresources"] == ["exec", "log"]
    assert data["cache"]["source"] == "live" and data["limits"]["descriptors"] == 1024
    assert data["requests"] <= 64


def test_catalog_cache_age_refresh_and_stale_fallback(env, monkeypatch):
    client, base, store = env
    now = [1000.0]
    monkeypatch.setattr(ex, "clock", lambda: now[0])
    assert descriptors(client, base)[0]["cache"]["source"] == "live"
    now[0] += 30
    assert descriptors(client, base)[0]["cache"] == {"source": "cache", "age_seconds": 30.0}
    assert descriptors(client, base, refresh="true")[0]["cache"]["source"] == "live"
    # A credential or context change invalidates the cached capability metadata.
    monkeypatch.setattr(ex.reviews, "connection_stamp", lambda *_: "rotated-credential")
    assert descriptors(client, base)[0]["cache"]["source"] == "live"
    store.failures["/api"] = 503
    now[0] += 120
    stale = descriptors(client, base)[0]
    assert stale["cache"]["source"] == "stale" and stale["cache"]["refresh_error"] == "unavailable"
    now[0] += 600
    response = client.get(base + "/catalog")
    assert response.status_code == 409 and "no catalog is shown" in response.text
    assert SENTINEL not in response.text


def test_catalog_enforces_request_byte_deadline_and_descriptor_ceilings(env, monkeypatch):
    client, base, store = env
    many = {f"g{i}.example.com/v1": [("things", "Thing", True)] for i in range(70)}
    for gv, rows in many.items():
        monkeypatch.setitem(fake_store.RESOURCES, gv, rows)
    data, _ = descriptors(client, base, refresh="true")
    assert data["requests"] == 64 and any(p["reason"] == "request_limit" for p in data["partial"])
    for gv in many:
        monkeypatch.delitem(fake_store.RESOURCES, gv)
    store.bodies["/apis/coordination.k8s.io/v1"] = b'{"resources": [], "pad": "' + b"x" * (3 * ex.MiB) + b'"}'
    data, by = descriptors(client, base, refresh="true")
    assert {"source": "coordination.k8s.io/v1", "reason": "too_large"} in data["partial"]
    assert ("coordination.k8s.io", "v1", "leases") not in by
    store.bodies.clear()
    ticks = iter([0.0] * 4 + [100.0] * 500)  # age check, budget start, /api, /apis; then past deadline
    monkeypatch.setattr(ex, "clock", lambda: next(ticks))
    data, _ = descriptors(client, base, refresh="true")
    assert any(p["reason"] == "deadline" for p in data["partial"])
    monkeypatch.setattr(ex, "clock", lambda: 0.0)
    for i in range(3):
        monkeypatch.setitem(
            fake_store.RESOURCES, f"bulk{i}.example.com/v1", [(f"r{j}x", f"R{j}x", True) for j in range(400)]
        )
    data, by = descriptors(client, base, refresh="true")
    assert data["truncated"] and len(by) == 1024
    assert {"source": "catalog", "reason": "descriptor_limit"} in data["partial"]


def test_unreadable_crd_definitions_leave_custom_types_unverified(env):
    client, base, store = env
    store.failures["/apis/apiextensions.k8s.io/v1/customresourcedefinitions"] = 403
    data, by = descriptors(client, base, refresh="true")
    assert {"source": "customresourcedefinitions", "reason": "forbidden"} in data["partial"]
    widgets = by[(GROUP, "v1", "widgets")]
    assert widgets["source"] == "unverified" and not widgets["policy"]["mutations"]["enabled"]
    assert by[("apps", "v1", "deployments")]["policy"]["mutations"]["enabled"]


def test_listing_pages_bind_continuations_and_stop_at_the_logical_ceiling(env, monkeypatch):
    client, base, store = env
    for i in range(3):
        store.put(widget(f"w{i}"))
    original = store.request
    seen = []

    def paged(method, path, **kwargs):
        if method == "GET" and path == WIDGETS:
            seen.append(dict(kwargs.get("params") or {}))
            status, raw = original(method, path, **kwargs)
            page = json.loads(raw)
            page["metadata"] = {"continue": "next-page", "remainingItemCount": 7}
            return status, json.dumps(page).encode()
        return original(method, path, **kwargs)

    monkeypatch.setattr(store, "request", paged)
    first = client.get(base + "/resources", params={**ident(), "namespace": "default", "limit": 2})
    assert first.status_code == 200 and SENTINEL not in first.text
    body = first.json()
    assert [r["name"] for r in body["items"]] == ["w0", "w1"] and seen[-1]["limit"] == 2
    assert body["coverage"] == {
        "returned": 2,
        "seen": 2,
        "remaining_item_count": 7,
        "complete": False,
        "truncated": True,
        "logical_limit": 2000,
    }
    token = body["continue_token"]
    client.get(base + "/resources", params={**ident(), "namespace": "default", "continue_token": token})
    assert seen[-1]["continue"] == "next-page"
    other = client.get(base + "/resources", params={**ident(), "continue_token": token})
    assert other.status_code == 422 and "different list" in other.text
    assert client.get(base + "/resources", params={**ident(), "limit": 501}).status_code == 422
    # The 2,000-object logical ceiling ends continuation explicitly.
    binding = token and json.loads(ex.base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))["b"]
    near = ex.list_token(1999, "next-page", binding)
    last = client.get(base + "/resources", params={**ident(), "namespace": "default", "continue_token": near}).json()
    assert last["coverage"]["seen"] == 2000 and last["continue_token"] is None and last["coverage"]["truncated"]
    beyond = ex.list_token(2000, "next-page", binding)
    assert (
        client.get(
            base + "/resources", params={**ident(), "namespace": "default", "continue_token": beyond}
        ).status_code
        == 422
    )


def test_paths_are_validated_against_discovery_with_no_subresource_proxy(env):
    client, base, store = env
    for resource in ("pods/exec", "deployments/scale", "../secrets", "Widgets"):
        assert client.get(base + "/resources", params=ident(resource, group="apps")).status_code == 422
    assert client.get(base + "/resources", params=ident("gizmos")).status_code == 404
    assert client.get(base + "/resources", params=ident("nodes", group="", namespace="default")).status_code == 422
    bad = client.get(base + "/resource", params={**ident(), "namespace": "default", "name": "a/b"})
    assert bad.status_code == 422
    # A removed version is reported, and the catalog is invalidated.
    store.failures[WIDGETS.replace("/namespaces/default", "")] = 404
    gone = client.get(base + "/resources", params=ident())
    assert gone.status_code == 404 and "no longer served" in gone.text and SENTINEL not in gone.text
    cluster_id = uuid.UUID(base.split("/")[4])
    assert cluster_id not in ex._CACHE


def test_denied_oversized_and_unreachable_reads_are_explicit(env, monkeypatch):
    client, base, store = env
    store.failures[LEASES] = 403
    denied = client.get(
        base + "/resources", params={**ident("leases", group="coordination.k8s.io"), "namespace": "default"}
    )
    assert denied.status_code == 403 and SENTINEL not in denied.text
    store.failures.clear()
    store.bodies[LEASES] = b'{"items": [], "pad": "' + b"x" * (9 * ex.MiB) + b'"}'
    large = client.get(
        base + "/resources", params={**ident("leases", group="coordination.k8s.io"), "namespace": "default"}
    )
    assert large.status_code == 409 and "size or time limit" in large.text


def test_detail_withholds_unclassified_content_and_reveal_is_audited(env):
    client, base, store = env
    store.put(
        {
            "apiVersion": "coordination.k8s.io/v1",
            "kind": "Lease",
            "metadata": {"name": "lock"},
            "spec": {"holderIdentity": SENTINEL},
        }
    )
    store.put({"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "creds"}, "data": {"k": SENTINEL}})
    store.put({"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "web"}, "spec": {"replicas": 1}})
    lease = {**ident("leases", group="coordination.k8s.io"), "namespace": "default", "name": "lock"}
    detail = client.get(base + "/resource", params=lease)
    assert detail.status_code == 200 and SENTINEL not in detail.text and "yaml" not in detail.json()
    assert "withheld" in detail.json()["notice"]
    secret = client.get(
        base + "/resource", params={**ident("secrets", group=""), "namespace": "default", "name": "creds"}
    )
    assert secret.status_code == 200 and SENTINEL not in secret.text
    deployment = client.get(
        base + "/resource", params={**ident("deployments", group="apps"), "namespace": "default", "name": "web"}
    )
    assert "replicas: 1" in deployment.json()["yaml"]
    revealed = client.post(base + "/reveal", json=lease)
    assert revealed.status_code == 200 and SENTINEL in revealed.json()["yaml"]
    assert (
        client.post(
            base + "/reveal", json={**ident("secrets", group=""), "namespace": "default", "name": "creds"}
        ).status_code
        == 403
    )
    with get_session_factory()() as session:
        events = session.scalars(select(AuditEvent).where(AuditEvent.action == "explorer.reveal")).all()
        assert len(events) == 1 and SENTINEL not in json.dumps(events[0].details)


def test_custom_resource_create_patch_update_delete_through_reviews(env):
    client, base, store = env
    path = WIDGETS + "/proof"
    created = review(client, base, "create", manifest=yaml.safe_dump(widget()))
    assert created["confirm"] == "proof" and "add /spec" in created["fields"], created["fields"]
    assert execute(client, base, created, confirm="wrong", status=428)
    assert execute(client, base, created)["status"] == "created" and path in store.objects
    assert execute(client, base, created)["status"] == "created"  # idempotent result, no second write
    with get_session_factory()() as session:
        row = session.get(CustomResourceReview, created["id"])
        assert SENTINEL.encode() not in row.ciphertext and SENTINEL not in json.dumps(row.specification)
        assert row.expires_at - row.created_at <= timedelta(minutes=5, seconds=5)
    patched = review(client, base, "merge_patch", patch=json.dumps({"spec": {"size": 3}}), **identity_of(store, path))
    assert patched["fields"] == ["change /spec/size"], patched["fields"]
    assert execute(client, base, patched)["status"] == "patched" and store.objects[path]["spec"]["size"] == 3
    edit = client.post(base + "/reveal", json={**ident(), "namespace": "default", "name": "proof"}).json()["edit_yaml"]
    updated_manifest = yaml.safe_load(edit)
    updated_manifest["spec"]["size"] = 5
    store.objects[path]["status"] = {"phase": "Ready"}
    edit_identity = identity_of(store, path)
    updated = review(client, base, "update", manifest=yaml.safe_dump(updated_manifest), **edit_identity)
    assert execute(client, base, updated)["status"] == "updated" and store.objects[path]["spec"]["size"] == 5
    assert store.objects[path]["status"] == {"phase": "Ready"}
    stale = {**identity_of(store, path), "expected_resource_version": "1"}
    review(client, base, "merge_patch", patch='{"spec": {"size": 2}}', status=409, **stale)
    deleting = review(client, base, "delete", **identity_of(store, path))
    assert path in store.objects  # the review's dry-run delete must not delete (dryRun travels in the body)
    store.objects[path]["spec"]["size"] = 9  # changed after review, same version in this fake
    store.objects[path]["metadata"]["resourceVersion"] = "999"
    execute(client, base, deleting, status=409)
    deleting = review(client, base, "delete", **identity_of(store, path))
    assert execute(client, base, deleting)["status"] == "deletion_requested" and path not in store.objects
    with get_session_factory()() as session:
        actions = {e.action for e in session.scalars(select(AuditEvent)).all()}
        assert {
            "explorer.review",
            "explorer.create",
            "explorer.merge_patch",
            "explorer.update",
            "explorer.delete",
        } <= actions


def test_reviews_expire_bind_definition_and_refuse_retries(env):
    client, base, store = env
    created = review(client, base, "create", manifest=yaml.safe_dump(widget()))
    with get_session_factory()() as session:
        row = session.get(CustomResourceReview, created["id"])
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        session.commit()
    execute(client, base, created, status=409)
    created = review(client, base, "create", manifest=yaml.safe_dump(widget()))
    definition = store.objects[f"/apis/apiextensions.k8s.io/v1/customresourcedefinitions/widgets.{GROUP}"]
    definition["spec"]["versions"][0]["schema"]["openAPIV3Schema"]["required"] = ["spec"]
    execute(client, base, created, status=409)
    with get_session_factory()() as session:
        row = session.get(CustomResourceReview, created["id"])
        spec = dict(row.specification)
        spec["attempted"] = True
        row.specification = spec
        session.commit()
    execute(client, base, created, status=409)


@pytest.mark.parametrize(
    ("patch", "status"),
    [
        ({"status": {"ready": True}}, 422),
        ({"metadata": {"finalizers": ["x"]}}, 422),
        ({"metadata": {"labels": {"app.kubernetes.io/managed-by": "me"}}}, 403),
        ({"metadata": {"annotations": {"kplatform.io/owner": "me"}}}, 403),
        ({"kind": "Gadget"}, 422),
        ([1, 2], 422),
    ],
)
def test_merge_patch_refuses_status_server_metadata_and_ownership_markers(env, patch, status):
    client, base, store = env
    store.put(widget())
    review(
        client, base, "merge_patch", patch=json.dumps(patch), status=status, **identity_of(store, WIDGETS + "/proof")
    )


def test_inspect_only_secret_definition_and_reserved_targets_are_refused(env, monkeypatch):
    client, base, store = env
    store.put({"apiVersion": "coordination.k8s.io/v1", "kind": "Lease", "metadata": {"name": "lock"}})
    lease = {**ident("leases", group="coordination.k8s.io"), "name": "lock", **identity_of(store, LEASES + "/lock")}
    review(client, base, "merge_patch", patch='{"spec": {}}', status=403, **lease)
    store.put({"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "creds"}, "data": {"k": "dg=="}})
    secret = {
        **ident("secrets", group=""),
        "name": "creds",
        **identity_of(store, "/api/v1/namespaces/default/secrets/creds"),
    }
    review(client, base, "merge_patch", patch='{"data": {"k": null}}', status=403, **secret)
    definition = {
        **ident("customresourcedefinitions", group="apiextensions.k8s.io"),
        "namespace": None,
        "name": "widgets." + GROUP,
    }
    review(client, base, "delete", status=403, **definition)
    reserved = "kp-shell-" + "a" * 32
    store.put_namespace(reserved)
    response = client.post(
        base + "/reviews",
        json={
            **ident(),
            "namespace": reserved,
            "name": "proof",
            "action": "create",
            "manifest": yaml.safe_dump({**widget(), "metadata": {"name": "proof", "namespace": reserved}}),
        },
    )
    assert response.status_code == 403, response.text
    # Unserved CRD versions are not eligible.
    install_definition(store, served=False)
    _, by = descriptors(client, base, refresh="true")
    assert not by[(GROUP, "v1", "widgets")]["policy"]["mutations"]["enabled"]


def test_workload_kinds_keep_apply_policy_and_controller_acknowledgement(env):
    client, base, store = env
    store.put(
        {
            "apiVersion": "apps/v1",
            "kind": "ReplicaSet",
            "metadata": {
                "name": "web-1",
                "ownerReferences": [{"kind": "Deployment", "name": "web", "controller": True, "uid": "u"}],
            },
            "spec": {"replicas": 1},
        }
    )
    target = {
        **ident("replicasets", group="apps"),
        "name": "web-1",
        **identity_of(store, "/apis/apps/v1/namespaces/default/replicasets/web-1"),
    }
    response = review(client, base, "merge_patch", patch='{"spec": {"replicas": 2}}', status=428, **target)
    assert response["error"]["details"]["controller"] == {"kind": "Deployment", "name": "web"}
    acknowledged = review(
        client, base, "merge_patch", patch='{"spec": {"replicas": 2}}', acknowledge_controller=True, **target
    )
    assert execute(client, base, acknowledged)["status"] == "patched"
    bad = yaml.safe_dump({"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "proof"}, "status": {}})
    review(client, base, "create", status=422, manifest=bad, **ident("deployments", group="apps"))


def test_viewer_operator_and_project_scope(identity: IdentityHarness, resources):
    store = ExplorerStore()
    install_definition(store)
    store.put(widget())
    store.put(
        {
            "apiVersion": "coordination.k8s.io/v1",
            "kind": "Lease",
            "metadata": {"name": "lock"},
            "spec": {"holderIdentity": SENTINEL},
        }
    )
    kc.set_client_factory(store.factory)
    try:
        headers = {**identity.bearer(), "X-Project-ID": str(identity.project_id)}
        created = identity.client.post(
            "/api/v1/clusters/import", headers=headers, json={"name": "explorer-roles", "kubeconfig": kubeconfig_text()}
        )
        assert created.status_code == 202, created.text
        base = f"/api/v1/clusters/{created.json()['cluster_id']}/explorer"
        lease = {**ident("leases", group="coordination.k8s.io"), "namespace": "default", "name": "lock"}
        # Operators hold secrets.reveal: content is shown only through the audited reveal.
        revealed = identity.client.post(base + "/reveal", headers=headers, json=lease)
        assert revealed.status_code == 200 and SENTINEL in revealed.json()["yaml"]
        identity.role("viewer")
        catalog = identity.client.get(base + "/catalog", headers=headers)
        assert catalog.status_code == 200 and SENTINEL not in catalog.text
        widgets = next(d for d in catalog.json()["descriptors"] if d["resource"] == "widgets")
        assert widgets["policy"]["mutations"]["reason"] == "Changes require cluster write permission"
        assert identity.client.get(base + "/resource", headers=headers, params=lease).status_code == 200
        assert identity.client.post(base + "/reveal", headers=headers, json=lease).status_code == 403
        assert identity.client.post(base + "/schema", headers=headers, json=ident()).status_code == 403
        body = {**ident(), "namespace": "default", "name": "proof", "action": "delete"}
        assert identity.client.post(base + "/reviews", headers=headers, json=body).status_code == 403
        with get_session_factory()() as session:
            sibling = Project(organization_id=identity.organization_id, slug="explorer-sibling", name="Sibling")
            foreign = Organization(slug="explorer-foreign", name="Foreign")
            session.add_all([sibling, foreign])
            session.flush()
            session.add(OrganizationMembership(organization_id=foreign.id, user_id=identity.user_id, role="operator"))
            session.commit()
            sibling_id, foreign_id = sibling.id, foreign.id
        for scope in ({"X-Project-ID": str(sibling_id)}, {"X-Organization-ID": str(foreign_id)}):
            other = {**identity.bearer(), **scope}
            assert identity.client.get(base + "/catalog", headers=other).status_code == 404
            assert identity.client.get(base + "/resource", headers=other, params=lease).status_code == 404
    finally:
        kc.set_client_factory(None)


def test_discovery_concurrency_and_object_size_and_nesting_limits(env, monkeypatch):
    import threading
    import time

    client, base, store = env
    original = store.request
    state = {"now": 0, "max": 0}
    lock = threading.Lock()

    def slow(method, path, **kwargs):
        if method == "GET" and path.startswith(("/apis/", "/api/")) and path.count("/") <= 3:
            with lock:
                state["now"] += 1
                state["max"] = max(state["max"], state["now"])
            time.sleep(0.02)
            try:
                return original(method, path, **kwargs)
            finally:
                with lock:
                    state["now"] -= 1
        return original(method, path, **kwargs)

    monkeypatch.setattr(store, "request", slow)
    descriptors(client, base, refresh="true")
    assert 1 < state["max"] <= ex.DISCOVERY_CONCURRENCY
    monkeypatch.setattr(store, "request", original)
    lease = {**ident("leases", group="coordination.k8s.io"), "namespace": "default", "name": "big"}
    store.bodies[LEASES + "/big"] = json.dumps(
        {"kind": "Lease", "metadata": {"name": "big", "uid": "u"}, "spec": {"pad": "x" * (2 * ex.MiB)}}
    ).encode()
    large = client.get(base + "/resource", params=lease)
    assert large.status_code == 409 and "size" in large.text
    nested: dict = {}
    cursor = nested
    for _ in range(70):
        cursor["a"] = {}
        cursor = cursor["a"]
    store.bodies[LEASES + "/deep"] = json.dumps(
        {"kind": "Lease", "metadata": {"name": "deep"}, "spec": nested}
    ).encode()
    deep = client.get(base + "/resource", params={**lease, "name": "deep"})
    assert deep.status_code == 409 and "nested too deeply" in deep.text


# --------------------------------------------------------------------------- form schema


LEASE_DOCUMENT = {
    "components": {
        "schemas": {
            "io.k8s.api.coordination.v1.Lease": {
                "type": "object",
                "x-kubernetes-group-version-kind": [{"group": "coordination.k8s.io", "version": "v1", "kind": "Lease"}],
                "properties": {
                    "apiVersion": {"type": "string"},
                    "kind": {"type": "string"},
                    "metadata": {"allOf": [{"$ref": "#/components/schemas/io.k8s.meta.ObjectMeta"}]},
                    "spec": {"allOf": [{"$ref": "#/components/schemas/io.k8s.api.coordination.v1.LeaseSpec"}]},
                    "status": {"type": "object", "properties": {"noise": {"type": "string"}}},
                },
            },
            "io.k8s.api.coordination.v1.LeaseSpec": {
                "type": "object",
                "required": ["holderIdentity"],
                "properties": {
                    "holderIdentity": {"type": "string", "default": SENTINEL, "example": SENTINEL},
                    "leaseDurationSeconds": {"type": "integer", "format": "int32", "minimum": 1},
                    "strategy": {"type": "string", "enum": ["Fixed", "Rolling"]},
                    "port": {"x-kubernetes-int-or-string": True, "anyOf": [{"type": "integer"}, {"type": "string"}]},
                    "amount": {"oneOf": [{"type": "string"}, {"type": "number"}]},
                    "targetPort": {"type": "string", "format": "int-or-string"},
                    "raw": {"type": "object"},
                    "choice": {"oneOf": [{"type": "object", "properties": {"a": {"type": "string"}}}]},
                    "extra": {"type": "object", "x-kubernetes-preserve-unknown-fields": True},
                    "template": {"type": "object", "x-kubernetes-embedded-resource": True},
                    "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
                    "weights": {"type": "object", "additionalProperties": {"type": "integer"}},
                    "self": {"allOf": [{"$ref": "#/components/schemas/io.k8s.api.coordination.v1.LeaseSpec"}]},
                    "guarded": {
                        "type": "string",
                        "x-kubernetes-validations": [{"rule": f"self != '{SENTINEL}'", "message": SENTINEL}],
                    },
                },
            },
            "io.k8s.meta.ObjectMeta": {"type": "object", "properties": {"managedFields": {"type": "array"}}},
        }
    }
}


def test_form_schema_inlines_references_marks_unsupported_and_withholds_values():
    root = LEASE_DOCUMENT["components"]["schemas"]["io.k8s.api.coordination.v1.Lease"]
    out = ex.form_schema(root, LEASE_DOCUMENT["components"]["schemas"])
    schema, text = out["schema"], json.dumps(out)
    assert SENTINEL not in text  # defaults, examples and CEL rules/messages never leave the server
    assert out["withheld"] == {"defaults": 1, "examples": 1, "validation_rules": 1}
    props = schema["properties"]
    assert "status" not in props and props["metadata"] == ex.FORM_METADATA
    assert props["apiVersion"]["x-kplatform-fixed"] and "metadata" in schema["required"]
    spec = props["spec"]
    assert spec["required"] == ["holderIdentity"]
    fields = spec["properties"]
    assert fields["leaseDurationSeconds"] == {"type": "integer", "format": "int32", "minimum": 1}
    assert fields["strategy"]["enum"] == ["Fixed", "Rolling"]
    assert fields["port"] == {"x-kubernetes-int-or-string": True}
    assert fields["amount"]["x-kplatform-scalar-union"] == ["number", "string"]
    assert fields["targetPort"] == {"x-kubernetes-int-or-string": True}
    assert fields["tags"] == {"type": "array", "maxItems": 4, "items": {"type": "string"}}
    assert fields["weights"]["additionalProperties"] == {"type": "integer"}
    assert fields["guarded"]["x-kplatform-validation-rules"] == 1
    reasons = {u["path"]: u["reason"] for u in out["unsupported"]}
    assert reasons == {
        "$.spec.choice": "union",
        "$.spec.extra": "preserve_unknown",
        "$.spec.template": "embedded_resource",
        "$.spec.self": "recursive",
        "$.spec.raw": "free_form",
    }
    assert fields["self"] == {"x-kplatform-unsupported": "recursive"}


def test_form_schema_bounds_nodes_and_depth(monkeypatch):
    deep: dict = {"type": "string"}
    for _ in range(ex.SCHEMA_MAX_DEPTH + 3):
        deep = {"type": "object", "properties": {"x": deep}}
    out = ex.form_schema({"type": "object", "properties": {"spec": deep}})
    assert out["unsupported"] and out["unsupported"][0]["reason"] == "depth_limit"
    monkeypatch.setattr(ex, "SCHEMA_MAX_NODES", 10)
    wide = {"type": "object", "properties": {f"f{i}": {"type": "string"} for i in range(20)}}
    with pytest.raises(ex.SchemaTooLarge):
        ex.form_schema({"type": "object", "properties": {"spec": wide}})


def test_schema_endpoint_sources_states_and_audit(env):
    client, base, store = env
    lease = ident("leases", group="coordination.k8s.io")
    store.bodies["/openapi/v3/apis/coordination.k8s.io/v1"] = json.dumps(LEASE_DOCUMENT).encode()
    response = client.post(base + "/schema", json=lease)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["status"] == "available" and body["source"] == "openapi_v3" and SENTINEL not in response.text
    assert body["schema"]["properties"]["spec"]["required"] == ["holderIdentity"]
    assert {u["path"] for u in body["unsupported"]} >= {"$.spec.self", "$.spec.choice"}

    # The CRD schema comes from the definition; a schema-less version is missing, never a full form.
    crd = client.post(base + "/schema", json=ident())
    assert crd.json()["status"] == "available" and crd.json()["source"] == "crd"
    assert set(crd.json()["schema"]["properties"]) == {"apiVersion", "kind", "metadata"}
    definition = store.objects["/apis/apiextensions.k8s.io/v1/customresourcedefinitions/widgets." + GROUP]
    definition["spec"]["versions"][0].pop("schema")
    missing = client.post(base + "/schema", json=ident()).json()
    assert missing["status"] == "missing" and missing["schema"] is None

    # No published document, a denied read, an oversized document, a kind not described.
    apps = ident("deployments", group="apps")
    store.failures["/openapi/v3/apis/apps/v1"] = 404
    assert client.post(base + "/schema", json=apps).json()["status"] == "missing"
    store.failures["/openapi/v3/apis/apps/v1"] = 403
    denied = client.post(base + "/schema", json=apps).json()
    assert denied["status"] == "unavailable" and "denied" in denied["reason"] and SENTINEL not in json.dumps(denied)
    del store.failures["/openapi/v3/apis/apps/v1"]
    store.bodies["/openapi/v3/apis/apps/v1"] = json.dumps({"components": {"schemas": {}}}).encode()
    absent = client.post(base + "/schema", json=apps).json()
    assert absent["status"] == "missing" and "does not describe" in absent["reason"]
    store.bodies["/openapi/v3/apis/apps/v1"] = b" " * (ex.SCHEMA_DOCUMENT_BYTES + 1)
    assert client.post(base + "/schema", json=apps).json()["status"] == "unavailable"

    # Unknown descriptors are refused before any schema read.
    assert client.post(base + "/schema", json=ident("gadgets")).status_code == 404
    with get_session_factory()() as session:
        events = session.scalars(select(AuditEvent).where(AuditEvent.action == "explorer.schema")).all()
        assert len(events) == 7 and SENTINEL not in json.dumps([e.details for e in events])

"""External-controller scope proofs, reviewed patches and single-writer boundaries."""

import copy
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.db.session import get_session_factory
from app.modules.kubernetes import client as kc
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from tests.fake_store import RESOURCES
from tests.test_gitops import VersionedStore, env  # noqa: F401

SENTINEL = "inline-controller-value-must-stay-private"


class ControllerStore(VersionedStore):
    def request(self, method, path, *, params=None, body=None, content_type="application/json", **kwargs):
        if method == "PATCH" and content_type == "application/json-patch+json":
            self.requests.append((method, path, params or {}))
            if path not in self.objects:
                return self._err(404, "not found")
            obj = copy.deepcopy(self.objects[path])
            for change in body:
                parts = change["path"].strip("/").split("/")
                target = obj
                for part in parts[:-1]:
                    target = target[part]
                key = parts[-1]
                if change["op"] == "test":
                    if target.get(key) != change["value"]:
                        return self._err(409, "guard failed")
                else:
                    target[key] = change["value"]
            if not (params or {}).get("dryRun"):
                self.put(obj)
            return self._ok(obj)
        return super().request(method, path, params=params, body=body, content_type=content_type, **kwargs)


@pytest.fixture(params=["argocd", "flux"])
def controller(env, monkeypatch, request):
    for version, resources in {
        "argoproj.io/v1alpha1": [("applications", "Application", True), ("appprojects", "AppProject", True)],
        "kustomize.toolkit.fluxcd.io/v1": [("kustomizations", "Kustomization", True)],
        "source.toolkit.fluxcd.io/v1": [("gitrepositories", "GitRepository", True)],
    }.items():
        monkeypatch.setitem(RESOURCES, version, resources)
    store = ControllerStore()
    store.put_namespace("delivery")
    kc.set_client_factory(store.factory)
    engine = request.param
    controller_namespace = "argocd" if engine == "argocd" else "delivery"
    store.put_namespace(controller_namespace)
    if engine == "argocd":
        destination = {"server": "https://kubernetes.default.svc", "namespace": "delivery"}
        source = {
            "repoURL": "https://example.test/team/git",
            "path": ".",
            "targetRevision": "main",
            "helm": {"values": "secret: " + SENTINEL},
        }
        store.put(
            {
                "apiVersion": "argoproj.io/v1alpha1",
                "kind": "AppProject",
                "metadata": {"name": "scoped", "namespace": controller_namespace},
                "spec": {
                    "sourceRepos": [source["repoURL"]],
                    "destinations": [destination],
                    "namespaceResourceWhitelist": [{"group": "", "kind": "ConfigMap"}],
                },
            }
        )
        obj = store.put(
            {
                "apiVersion": "argoproj.io/v1alpha1",
                "kind": "Application",
                "metadata": {"name": "example", "namespace": controller_namespace},
                "spec": {
                    "source": source,
                    "destination": destination,
                    "project": "scoped",
                    "syncPolicy": {"syncOptions": ["FailOnSharedResource=true"], "automated": {"enabled": False}},
                },
                "status": {
                    "sync": {"revision": "a" * 40, "status": "OutOfSync", "comparedTo": {"source": source}},
                    "health": {"status": "Healthy"},
                },
            }
        )
    else:
        store.put(
            {"apiVersion": "v1", "kind": "ServiceAccount", "metadata": {"name": "delivery", "namespace": "delivery"}}
        )
        store.put(
            {
                "apiVersion": "rbac.authorization.k8s.io/v1",
                "kind": "Role",
                "metadata": {"name": "delivery", "namespace": "delivery"},
                "rules": [
                    {"apiGroups": [""], "resources": ["configmaps"], "verbs": ["get", "patch", "create", "delete"]}
                ],
            }
        )
        store.put(
            {
                "apiVersion": "rbac.authorization.k8s.io/v1",
                "kind": "RoleBinding",
                "metadata": {"name": "delivery", "namespace": "delivery"},
                "subjects": [{"kind": "ServiceAccount", "name": "delivery", "namespace": "delivery"}],
                "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": "delivery"},
            }
        )
        store.put(
            {
                "apiVersion": "source.toolkit.fluxcd.io/v1",
                "kind": "GitRepository",
                "metadata": {"name": "example", "namespace": "delivery"},
                "spec": {"url": "https://example.test/repo", "interval": "1m"},
            }
        )
        obj = store.put(
            {
                "apiVersion": "kustomize.toolkit.fluxcd.io/v1",
                "kind": "Kustomization",
                "metadata": {"name": "example", "namespace": "delivery"},
                "spec": {
                    "sourceRef": {"kind": "GitRepository", "name": "example"},
                    "targetNamespace": "delivery",
                    "serviceAccountName": "delivery",
                    "prune": False,
                    "suspend": False,
                },
                "status": {"lastAppliedRevision": "main@sha1:" + "a" * 40},
            }
        )
    base = env[1].removesuffix("/applications") + "/controllers"
    body = {
        "engine": engine,
        "namespace": controller_namespace,
        "name": "example",
        "target_namespace": "delivery",
        "confirm": "example",
    }
    return env[0], base, body, store, store.path_for(obj), env


def register(controller):
    client, base, body, *_ = controller
    response = client.post(base, json=body)
    assert response.status_code == 201, response.text
    assert SENTINEL not in response.text
    return base + "/" + response.json()["id"]


def test_discovery_registration_actions_and_status_are_private(controller):
    client, base, body, store, endpoint, env = controller
    assert client.get(base + "/discovery").json()[0]["name"] == "example"
    target = register(controller)
    assert SENTINEL not in client.get(target).text
    for action in ["refresh", "suspend", "resume", "suspend"]:
        review = client.post(target + "/review", json={"action": action})
        assert review.status_code == 200, review.text
        assert SENTINEL not in review.text
        confirm = {"review_id": review.json()["id"], "confirm": "example"}
        assert client.post(target + "/execute", json=confirm).status_code == 200
        assert client.post(target + "/execute", json=confirm).json()["accepted"]
    if body["engine"] == "flux":
        review = client.post(target + "/review", json={"action": "sync"})
        assert review.status_code == 409
        suspended = client.get(target).json()["suspended"]
        assert suspended
    else:
        review = client.post(target + "/review", json={"action": "sync"})
        assert review.json()["revision"] == "a" * 40
        assert (
            client.post(target + "/execute", json={"review_id": review.json()["id"], "confirm": "example"}).status_code
            == 200
        )
        assert store.objects[endpoint]["operation"]["sync"]["prune"] is False
    response = client.post(env[1], json={**env[3], "name": "collision", "namespace": "delivery"})
    assert response.status_code == 409
    assert client.post(target + "/release", json={"confirm": "example"}).status_code == 409
    del store.objects[endpoint]
    assert client.post(target + "/release", json={"confirm": "example"}).json()["removed"]


@pytest.mark.parametrize("change", ["authority", "specification", "replacement", "expiry"])
def test_review_guards_reject_changes_and_keep_payload_encrypted(controller, change):
    client, _, body, store, endpoint, _ = controller
    target = register(controller)
    reviewed = client.post(target + "/review", json={"action": "suspend"})
    assert reviewed.status_code == 200, reviewed.text
    review_id = reviewed.json()["id"]
    with get_session_factory()() as session:
        row = session.get(CustomResourceReview, uuid.UUID(review_id))
        assert SENTINEL.encode() not in row.ciphertext
        if change == "expiry":
            row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
            session.commit()
    if change == "authority":
        if body["engine"] == "argocd":
            project = next(o for o in store.objects.values() if o.get("kind") == "AppProject")
            project["spec"]["destinations"].append({"server": "*", "namespace": "*"})
        else:
            role = next(o for o in store.objects.values() if o.get("kind") == "Role")
            role["rules"][0]["resources"] = ["*"]
    elif change == "specification":
        store.objects[endpoint]["spec"]["interval"] = "99m"
    elif change == "replacement":
        store.objects[endpoint]["metadata"]["uid"] = "replaced"
    result = client.post(target + "/execute", json={"review_id": review_id, "confirm": "example"})
    assert result.status_code == 409, result.text


def test_wildcard_scope_and_native_reservations_are_refused(controller):
    client, base, body, store, endpoint, _env = controller
    if body["engine"] == "argocd":
        store.objects[endpoint]["spec"]["destination"]["namespace"] = "*"
    else:
        store.objects[endpoint]["spec"].pop("serviceAccountName")
    assert client.post(base, json=body).status_code == 409
    assert client.post(base, json={**body, "target_namespace": "default"}).status_code == 409


def test_status_only_version_updates_do_not_invalidate_review(controller):
    client, _, _, store, endpoint, _ = controller
    target = register(controller)
    reviewed = client.post(target + "/review", json={"action": "suspend"})
    store.objects[endpoint]["metadata"]["resourceVersion"] = "status-updated"
    store.objects[endpoint].setdefault("status", {})["observedGeneration"] = 9
    assert (
        client.post(target + "/execute", json={"review_id": reviewed.json()["id"], "confirm": "example"}).status_code
        == 200
    )


def test_controller_reviews_are_not_custom_resource_approvals(controller):
    client, base, _, _, _, _ = controller
    target = register(controller)
    reviewed = client.post(target + "/review", json={"action": "suspend"}).json()
    cluster_base = base.split("/gitops")[0]
    assert (
        client.post(
            cluster_base + "/custom-resources/execute", json={"review_id": reviewed["id"], "confirm": "example"}
        ).status_code
        == 404
    )


def test_flux_source_refresh_refuses_new_consumer_after_review(controller):
    client, _, body, store, _, _ = controller
    if body["engine"] != "flux":
        return
    target = register(controller)
    reviewed = client.post(target + "/review", json={"action": "refresh"})
    assert reviewed.status_code == 200, reviewed.text
    store.put(
        {
            "apiVersion": "kustomize.toolkit.fluxcd.io/v1",
            "kind": "Kustomization",
            "metadata": {"name": "other", "namespace": "delivery"},
            "spec": {"sourceRef": {"kind": "GitRepository", "name": "example"}},
        }
    )
    assert (
        client.post(target + "/execute", json={"review_id": reviewed.json()["id"], "confirm": "example"}).status_code
        == 409
    )

"""Real review/transaction/cleanup boundaries across a simulated endpoint outage."""

import copy
import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app.core.errors import PermissionDeniedError
from app.core.secrets import get_secret_store
from app.db.session import get_session_factory
from app.modules.cluster_lifecycle.models import Cluster
from app.modules.command_center import connection_recovery as recovery
from app.modules.command_center.session_models import CommandSession
from app.modules.kubernetes import client as kc
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.modules.kubernetes.service import KubernetesService
from tests.test_command_sessions import TOKEN, base, env, start  # noqa: F401

NEW = "https://192.0.2.99:6443"
BODY = {"server_override": NEW, "tls_server_name": "original-api.example.test"}


def root(env):
    return "/api/v1/clusters/" + env[1] + "/connection/recovery"


def closing(env):
    row = start(env)
    env[2].fail_cleanup = True
    assert env[0].post(base(env) + "/" + row["id"] + "/close").status_code == 202
    env[2].fail_cleanup = False
    return row


def review(env):
    response = env[0].post(root(env) + "/review", json=BODY)
    assert response.status_code == 200, response.text
    return response.json()


def apply(env, reviewed, **kwargs):
    return env[0].post(root(env) + "/apply", json={"review_id": reviewed["id"], "confirm": reviewed["name"], **kwargs})


def cluster(env):
    with get_session_factory()() as db:
        row = db.get(Cluster, uuid.UUID(env[1]))
        db.expunge(row)
        return row


def session_status(row):
    with get_session_factory()() as db:
        return db.get(CommandSession, uuid.UUID(row["id"])).status


def test_review_is_read_only_and_recovery_reaches_new_address_then_owned_cleanup(env):
    row = closing(env)
    calls = []

    class Connection:
        def __init__(self, target):
            self.target = target

        def request(self, method, path, **kwargs):
            calls.append((self.target.server, method, path))
            if self.target.server != NEW:
                raise kc.ClusterUnreachableError("old endpoint private detail")
            return env[2].request(method, path, **kwargs)

        def close(self):
            pass

    kc.set_client_factory(Connection)
    before = copy.deepcopy(env[2].objects)
    reviewed = review(env)
    assert before == env[2].objects and all(method == "GET" for _, method, _ in calls)
    assert cluster(env).api_server_override is None
    assert TOKEN not in json.dumps(reviewed)
    response = apply(env, reviewed)
    assert response.status_code == 200 and response.json()["cleanup_requested"]
    assert cluster(env).api_server_override == NEW
    assert cluster(env).tls_server_name == BODY["tls_server_name"]
    assert session_status(row) == "closed"
    assert all(server == NEW for server, _, _ in calls)
    assert any(method == "DELETE" for _, method, _ in calls)
    count = len(calls)
    assert apply(env, reviewed).json() == response.json()  # no repeated writes/probe
    assert len(calls) == count


@pytest.mark.parametrize("case", ["cluster", "namespace", "binding", "label", "missing_uid", "unreachable"])
def test_wrong_candidate_or_replaced_owned_resource_refused_without_changes(env, case):
    row = closing(env)
    store = env[2]
    if case == "cluster":
        store.objects["/api/v1/namespaces/kube-system"]["metadata"]["uid"] = "different-cluster"
    elif case in {"namespace", "label"}:
        meta = store.objects["/api/v1/namespaces/" + row["namespace"]]["metadata"]
        meta["uid" if case == "namespace" else "labels"] = "different" if case == "namespace" else {}
    elif case == "binding":
        path = "/apis/rbac.authorization.k8s.io/v1/clusterrolebindings/" + row["namespace"]
        store.objects[path]["metadata"]["uid"] = "replacement"
    elif case == "missing_uid":
        with get_session_factory()() as db:
            saved = db.get(CommandSession, uuid.UUID(row["id"]))
            spec = copy.deepcopy(saved.specification)
            spec["uids"].pop("namespace")
            saved.specification = spec
            db.commit()
    else:

        def fail(target):
            raise kc.ClusterUnreachableError("private-sentinel-response")

        kc.set_client_factory(fail)
    before = copy.deepcopy(store.objects)
    response = env[0].post(root(env) + "/review", json=BODY)
    assert response.status_code == 409
    assert "private-sentinel" not in response.text
    assert cluster(env).api_server_override is None and before == store.objects


@pytest.mark.parametrize(
    "case", ["expired", "connection", "credentials", "session", "new_session", "candidate_changed"]
)
def test_execute_rechecks_review_and_target_without_partial_save(env, case):
    row = closing(env)
    reviewed = review(env)
    with get_session_factory()() as db:
        saved = db.get(Cluster, uuid.UUID(env[1]))
        if case == "expired":
            db.get(CustomResourceReview, uuid.UUID(reviewed["id"])).expires_at = datetime.now(UTC) - timedelta(
                seconds=1
            )
        elif case == "connection":
            saved.tls_server_name = "changed.example.test"
        elif case == "credentials":
            from app.modules.credentials.models import Credential

            saved_credential = db.get(Credential, saved.access_credential_id)
            # Replace the encrypted credential with a different, valid kubeconfig.
            from app.modules.kubernetes.kubeconfig import dump, parse
            from tests.fake_kube import kubeconfig_text

            doc = parse(kubeconfig_text())
            doc["clusters"][0]["cluster"]["server"] = "https://changed.test:6443"
            sealed = get_secret_store().seal(dump(doc).encode())
            saved_credential.key_id, saved_credential.ciphertext = sealed.key_id, sealed.ciphertext
        elif case in {"session", "new_session"}:
            pending = db.get(CommandSession, uuid.UUID(row["id"]))
            pending.specification = {**pending.specification, "outcome": "changed"}
            if case == "new_session":
                pending.status = "ready"
        else:
            env[2].objects["/api/v1/namespaces/kube-system"]["metadata"]["uid"] = "changed-after-review"
        db.commit()
    before = copy.deepcopy(env[2].objects)
    response = apply(env, reviewed)
    assert response.status_code == 409, response.text
    assert cluster(env).api_server_override is None and env[2].objects == before


def test_confirmation_and_pending_cleanup_finalizers(env):
    row = closing(env)
    reviewed = review(env)
    assert apply(env, reviewed, confirm="wrong").status_code == 428
    env[2].stuck_namespace = True
    assert apply(env, reviewed).status_code == 200
    assert session_status(row) == "closing"
    # Ordinary connectivity updates still cannot bypass pending cleanup.
    assert env[0].put("/api/v1/clusters/" + env[1] + "/connection", json=BODY).status_code == 409
    env[2].stuck_namespace = False
    from app.modules.command_center import sessions

    assert sessions.cleanup(uuid.UUID(row["id"]))


def test_active_sessions_and_absent_recorded_cluster_identity_are_refused(env):
    row = start(env)
    assert env[0].post(root(env) + "/review", json=BODY).status_code == 409
    env[2].fail_cleanup = True
    env[0].post(base(env) + "/" + row["id"] + "/close")
    with get_session_factory()() as db:
        pending = db.get(CommandSession, uuid.UUID(row["id"]))
        spec = dict(pending.specification)
        spec.pop("cluster_uid")
        pending.specification = spec
        db.commit()
    assert env[0].post(root(env) + "/review", json=BODY).status_code == 409


@pytest.mark.parametrize("role", ["operator", "viewer", "org-admin"])
def test_only_platform_administrator_can_review_or_apply(env, principal, role):
    closing(env)
    with get_session_factory()() as db:
        service = KubernetesService(db, get_secret_store(), None)
        actor = replace(principal, roles=frozenset({role}))
        with pytest.raises(PermissionDeniedError):
            recovery.review(service, actor, uuid.UUID(env[1]), recovery.Candidate(**BODY))
        with pytest.raises(PermissionDeniedError):
            recovery.apply(
                service, actor, uuid.UUID(env[1]), recovery.Apply(review_id=uuid.uuid4(), confirm="anything")
            )


def test_author_and_organization_isolation(env, principal):
    closing(env)
    reviewed = review(env)
    with get_session_factory()() as db:
        from app.core.errors import NotFoundError

        service = KubernetesService(db, get_secret_store(), None)
        with pytest.raises(NotFoundError):
            recovery.apply(
                service,
                replace(principal, subject="someone-else"),
                uuid.UUID(env[1]),
                recovery.Apply(review_id=uuid.UUID(reviewed["id"]), confirm=reviewed["name"]),
            )
        with pytest.raises(NotFoundError):
            recovery.review(
                service, replace(principal, organization_id=uuid.uuid4()), uuid.UUID(env[1]), recovery.Candidate(**BODY)
            )


@pytest.mark.parametrize("case", ["valid", "namespace_replaced", "role_replaced", "already_absent"])
def test_scoped_cleanup_keeps_namespace_and_grant_identity_checks(env, principal, monkeypatch, case):
    store = env[2]
    store.put_namespace("application")
    assigned = env[0].post(
        base(env) + "/namespace-assignments",
        json={
            "user_id": str(principal.user_id),
            "namespace": "application",
        },
    )
    assert assigned.status_code == 201, assigned.text
    response = env[0].post(
        base(env),
        json={
            "confirm": "session-test",
            "profile": "namespace-readonly",
            "target_namespace": "application",
        },
    )
    assert response.status_code == 202 and response.json()["status"] == "ready"
    row = response.json()
    original = store.request

    def blocked(method, path, **kwargs):
        return (503, b"private-error") if "/rolebindings/" in path else original(method, path, **kwargs)

    monkeypatch.setattr(store, "request", blocked)
    assert env[0].post(base(env) + "/" + row["id"] + "/close").status_code == 202
    monkeypatch.setattr(store, "request", original)
    role = "/apis/rbac.authorization.k8s.io/v1/namespaces/application/roles/" + row["namespace"]
    if case == "namespace_replaced":
        store.objects["/api/v1/namespaces/application"]["metadata"]["uid"] = "replacement"
    elif case == "role_replaced":
        store.objects[role]["metadata"]["uid"] = "replacement"
    elif case == "already_absent":
        del store.objects[role]
        del store.objects[role.replace("/roles/", "/rolebindings/")]
        store.objects["/api/v1/namespaces/application"]["metadata"]["uid"] = "replacement"
    before = copy.deepcopy(store.objects)
    if case in {"namespace_replaced", "role_replaced"}:
        assert env[0].post(root(env) + "/review", json=BODY).status_code == 409
        assert store.objects == before and cluster(env).api_server_override is None
    else:
        assert apply(env, review(env)).status_code == 200
        assert session_status(row) == "closed"
        assert "/api/v1/namespaces/application" in store.objects


def test_no_pending_sessions_and_unsafe_candidate_inputs_are_rejected(env):
    assert env[0].post(root(env) + "/review", json=BODY).status_code == 409
    for server in [
        "http://plain:6443",
        "https://user:password@host:6443",
        "https://host/path",
        "https://host?token=secret",
    ]:
        assert env[0].post(root(env) + "/review", json={**BODY, "server_override": server}).status_code == 422
    assert env[0].post(root(env) + "/review", json={**BODY, "kubeconfig": "replacement"}).status_code == 422


def test_disagreeing_recorded_cluster_identities_and_replay_do_not_repoint(env):
    row = closing(env)
    reviewed = review(env)
    with get_session_factory()() as db:
        pending = db.get(CommandSession, uuid.UUID(row["id"]))
        extra = CommandSession(
            organization_id=pending.organization_id,
            project_id=pending.project_id,
            cluster_id=pending.cluster_id,
            created_by="other-user",
            status="closing",
            expires_at=pending.expires_at,
            specification={**pending.specification, "cluster_uid": "another-cluster"},
        )
        db.add(extra)
        db.commit()
        extra_id = extra.id
    assert env[0].post(root(env) + "/review", json=BODY).status_code == 409
    assert apply(env, reviewed).status_code == 409
    with get_session_factory()() as db:
        db.get(CommandSession, extra_id).status = "closed"
        db.commit()
    reviewed = review(env)
    assert apply(env, reviewed).status_code == 200
    with get_session_factory()() as db:
        db.get(Cluster, uuid.UUID(env[1])).api_server_override = "https://later.example.test:6443"
        db.commit()
    assert apply(env, reviewed).status_code == 200
    assert cluster(env).api_server_override == "https://later.example.test:6443"

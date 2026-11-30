"""Provider signatures, tenant-owned encrypted secrets and replay-safe scheduling."""

import hashlib
import hmac
import json
import time
import uuid
from datetime import UTC, datetime

import pytest

from app.db.session import get_session_factory
from app.modules.gitops.models import GitOpsApplication, GitOpsWebhook
from tests.test_gitops import env  # noqa: F401
from tests.test_identity import identity  # noqa: F401

SECRET = "random-test-only-webhook-secret-0123456789"


def configure(env, provider="github"):
    client, base, app, *_ = env
    response = client.put(base + "/" + app["id"] + "/webhook", json={"provider": provider, "secret": SECRET})
    assert response.status_code == 200, response.text
    assert SECRET not in response.text
    return response.json()["path"]


def payload(env, **overrides):
    return json.dumps({"ref": "refs/heads/main", "repository": {"clone_url": env[3]["url"]}, **overrides}).encode()


def headers(raw, provider="github", delivery="delivery-1"):
    signature = "sha256=" + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
    if provider == "github":
        return {"x-github-delivery": delivery, "x-github-event": "push", "x-hub-signature-256": signature}
    if provider == "gitlab":
        return {"x-gitlab-token": SECRET, "x-gitlab-event": "Push Hook", "x-gitlab-event-uuid": delivery}
    stamp = str(int(time.time()))
    return {
        "x-kplatform-timestamp": stamp,
        "x-kplatform-delivery": delivery,
        "x-kplatform-signature": "sha256="
        + hmac.new(SECRET.encode(), stamp.encode() + b"." + raw, hashlib.sha256).hexdigest(),
    }


def enable(env):
    with get_session_factory()() as session:
        row = session.get(GitOpsApplication, uuid.UUID(env[2]["id"]))
        row.automation = {"enabled": True, "approved_generation": row.generation}
        row.next_reconcile_at = None
        session.commit()


@pytest.mark.parametrize("provider", ["github", "gitlab", "generic"])
def test_authenticated_delivery_only_schedules_approved_policy(env, provider):
    endpoint = configure(env, provider)
    enable(env)
    raw = payload(env, **({"project": {"git_http_url": env[3]["url"]}} if provider == "gitlab" else {}))
    response = env[0].post(endpoint, content=raw, headers=headers(raw, provider))
    assert response.status_code == 202, response.text
    assert response.json()["scheduled"]
    with get_session_factory()() as session:
        row = session.get(GitOpsApplication, uuid.UUID(env[2]["id"]))
        assert row.next_reconcile_at <= datetime.now(UTC)
        hook = session.query(GitOpsWebhook).one()
        assert SECRET.encode() not in hook.ciphertext
    assert (
        env[0].post(endpoint, content=raw, headers=headers(raw, provider, "different-id")).json()["status"]
        == "duplicate"
    )


@pytest.mark.parametrize(
    "change", [{"ref": "refs/heads/other"}, {"repository": {"clone_url": "https://evil.test/other"}}, {"deleted": True}]
)
def test_wrong_repository_branch_and_delete_never_schedule(env, change):
    endpoint = configure(env)
    enable(env)
    raw = payload(env, **change)
    assert not env[0].post(endpoint, content=raw, headers=headers(raw)).json()["scheduled"]


def test_paused_replay_signature_rotation_and_limits(env):
    endpoint = configure(env)
    raw = payload(env)
    assert env[0].post(endpoint, content=raw, headers=headers(raw)).json()["status"] == "ignored"
    enable(env)
    assert env[0].post(endpoint, content=raw, headers=headers(raw)).json()["status"] == "duplicate"
    assert env[0].post(endpoint, content=raw + b" ", headers=headers(raw)).status_code == 403
    assert env[0].post(endpoint, content=b"x" * (1024 * 1024 + 1)).status_code == 409
    response = env[0].put(
        env[1] + "/" + env[2]["id"] + "/webhook",
        json={"provider": "github", "secret": "new-random-test-secret-value-123456789"},
    )
    assert response.status_code == 200
    assert env[0].post(endpoint, content=raw, headers=headers(raw)).status_code == 403


def test_oidc_roles_public_ingress_and_revocation(identity):
    from app.modules.kubernetes import client as kc
    from tests.fake_kube import kubeconfig_text
    from tests.test_gitops import VersionedStore

    kc.set_client_factory(VersionedStore().factory)
    try:
        client = identity.client
        auth = identity.bearer()
        cluster = client.post(
            "/api/v1/clusters/import", headers=auth, json={"name": "webhook-identity", "kubeconfig": kubeconfig_text()}
        ).json()["cluster_id"]
        base = f"/api/v1/clusters/{cluster}/gitops"
        app = client.post(
            base + "/applications",
            headers=auth,
            json={"name": "roles", "url": "https://example.test/repo", "namespace": "default"},
        ).json()
        endpoint = base + "/applications/" + app["id"] + "/webhook"
        assert client.put(endpoint, headers=auth, json={"provider": "github", "secret": SECRET}).status_code == 403
        assert (
            client.post(
                base + "/controllers",
                headers=auth,
                json={
                    "engine": "argocd",
                    "name": "example",
                    "namespace": "argocd",
                    "target_namespace": "delivery",
                    "confirm": "example",
                },
            ).status_code
            == 403
        )
        identity.role("org-admin")
        hook = client.put(endpoint, headers=auth, json={"provider": "github", "secret": SECRET}).json()
        raw = json.dumps({"repository": {"clone_url": "https://example.test/repo"}, "ref": "refs/heads/main"}).encode()
        # No browser cookie, CSRF or bearer token: only a valid provider signature grants ingress.
        assert client.post(hook["path"], content=raw, headers=headers(raw)).status_code == 202
        assert client.post(hook["path"], content=raw).status_code == 403
        identity.role("viewer")
        assert client.get(endpoint, headers=auth).status_code == 200
        assert client.put(endpoint, headers=auth, json={"provider": "github", "enabled": False}).status_code == 403
        assert (
            client.post(
                base + "/controllers/" + str(uuid.uuid4()) + "/review", headers=auth, json={"action": "resume"}
            ).status_code
            == 403
        )
    finally:
        kc.set_client_factory(None)


def test_scheduler_expires_receipts_even_without_new_deliveries(env):
    from datetime import timedelta

    from app.modules.gitops import automation
    from app.modules.gitops.models import GitOpsWebhookReceipt

    endpoint = configure(env)
    raw = payload(env)
    assert env[0].post(endpoint, content=raw, headers=headers(raw)).status_code == 202
    with get_session_factory()() as session:
        receipt = session.query(GitOpsWebhookReceipt).one()
        receipt.created_at = datetime.now(UTC) - timedelta(days=8)
        session.commit()
    automation.tick(get_session_factory())
    with get_session_factory()() as session:
        assert session.query(GitOpsWebhookReceipt).count() == 0

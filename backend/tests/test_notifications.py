"""Tenant boundaries, durable outbox semantics, network pinning and redaction."""

import json
import socket
import uuid
from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core.errors import (
    ConfirmationRequiredError,
    InvalidStateError,
    NotFoundError,
    PermissionDeniedError,
    ValidationFailedError,
)
from app.core.secrets import get_secret_store
from app.db.session import get_session_factory
from app.modules.credentials.models import CredentialKind
from app.modules.credentials.service import CredentialService
from app.modules.kubernetes import client as kc
from app.modules.kubernetes.service import KubernetesService
from app.modules.notifications import service as ns
from app.modules.notifications import transport
from app.modules.notifications.models import NotificationDelivery, NotificationDestination
from app.modules.notifications.schema import DestinationInput
from tests.fake_kube import kubeconfig_text
from tests.fake_store import FakeStore


@pytest.fixture
def setup(client, session, principal, monkeypatch):
    fake = FakeStore()
    kc.set_client_factory(fake.factory)
    result = client.post("/api/v1/clusters/import", json={"name": "notification-test", "kubeconfig": kubeconfig_text()})
    assert result.status_code == 202, result.text
    cluster_id = uuid.UUID(result.json()["cluster_id"])
    monkeypatch.setattr(transport, "resolve", lambda *_: ["93.184.216.34"])
    monkeypatch.setattr(transport, "verify", lambda *_: None)
    store = get_secret_store()
    service = KubernetesService(session, store, None)
    yield client, session, principal, service, cluster_id
    kc.set_client_factory(None)


def create(setup, **patch):
    _client, _session, principal, service, cid = setup
    body = DestinationInput(
        name="ops-email",
        kind="email",
        host="smtp.example.com",
        sender="platform@example.com",
        recipient="admin@example.com",
        sustain_seconds=0,
        enabled=True,
        **patch,
    )
    review = ns.review(service, principal, cid, body)
    dest = ns.approve(service, principal, cid, review["id"], body.name)
    return dest


def finding(**patch):
    return {
        "source": "pods",
        "namespace": "private-namespace",
        "name": "private-pod",
        "title": "CrashLoopBackOff",
        "severity": "warning",
        "evidence": "secret-token",
        "guidance": "private-info",
        **patch,
    }


def report(rows, coverage="ok"):
    return {"findings": rows, "coverage": {"pods": coverage}, "rules": []}


def test_review_api_confirmation_redaction_and_paused_test(setup, monkeypatch):
    client, session, principal, _service, cid = setup
    secret = "smtp-secret-value"
    credential = CredentialService(session, get_secret_store()).create(
        principal,
        name="smtp-auth",
        kind=CredentialKind.GENERIC_TOKEN,
        secret_value=json.dumps({"username": "test", "password": secret}),
    )
    base = f"/api/v1/clusters/{cid}/notifications"
    value = client.post(
        base + "/review",
        json={
            "name": "approved",
            "kind": "email",
            "host": "smtp.example.com",
            "sender": "sender@example.com",
            "recipient": "recipient@example.com",
            "credential_id": str(credential.id),
        },
    )
    assert value.status_code == 201, value.text
    assert secret not in value.text
    rid = value.json()["id"]
    assert client.post(base + f"/reviews/{rid}/approve", json={"confirm": "wrong"}).status_code == 428
    created = client.post(base + f"/reviews/{rid}/approve", json={"confirm": "approved"})
    assert created.status_code == 200, created.text
    did = created.json()["id"]
    assert client.post(base + f"/reviews/{rid}/approve", json={"confirm": "approved"}).json()["id"] == did
    assert secret not in client.get(base).text
    dest = session.get(NotificationDestination, uuid.UUID(did))
    assert secret.encode() not in dest.ciphertext
    assert not dest.enabled
    assert client.post(base + f"/{did}/test", json={"confirm": "approved"}).status_code == 202
    sent = []
    monkeypatch.setattr(
        transport, "deliver", lambda config, payload, message_id: sent.append((config, payload, message_id))
    )
    ns.dispatch(get_session_factory(), get_secret_store())
    assert len(sent) == 1 and sent[0][0]["auth"]["password"] == secret
    assert sent[0][1]["status"] == "test"
    data = client.get(base).json()
    assert data["deliveries"][0]["status"] == "sent"
    assert client.delete(base + f"/{did}", params={"confirm": "approved"}).status_code == 204


def test_episodes_resolution_missing_coverage_and_payload_limits(setup):
    _, session, _, _, _ = setup
    dest = create(setup)
    for _ in range(2):
        ns.observe(session, get_secret_store(), dest, report([finding()]))
    session.commit()
    rows = list(session.scalars(select(NotificationDelivery)))
    assert len(rows) == 1
    payload = ns.unpack(get_secret_store(), rows[0])
    assert "secret-token" not in json.dumps(payload) and "private-pod" not in json.dumps(payload)
    ns.observe(session, get_secret_store(), dest, report([], coverage="unavailable"))
    session.commit()
    assert len(list(session.scalars(select(NotificationDelivery)))) == 1
    ns.observe(session, get_secret_store(), dest, report([]))
    session.commit()
    assert [
        r.kind for r in session.scalars(select(NotificationDelivery).order_by(NotificationDelivery.created_at))
    ] == ["firing", "resolved"]
    ns.observe(session, get_secret_store(), dest, report([finding()]))
    session.commit()
    assert len(list(session.scalars(select(NotificationDelivery)))) == 3


def test_sustain_routes_escalation_and_rule_health(setup):
    _, session, _, _, _ = setup
    dest = create(setup)
    config = ns.unpack(get_secret_store(), dest)
    config["sustain_seconds"] = 60
    sealed = ns.seal(get_secret_store(), config)
    dest.key_id, dest.ciphertext = sealed.key_id, sealed.ciphertext
    timestamp = ns.now()
    ns.observe(session, get_secret_store(), dest, report([finding()]), timestamp)
    session.flush()
    assert not list(session.scalars(select(NotificationDelivery)))
    ns.observe(session, get_secret_store(), dest, report([finding()]), timestamp + timedelta(seconds=61))
    session.commit()
    ns.observe(
        session, get_secret_store(), dest, report([finding(severity="critical")]), timestamp + timedelta(seconds=62)
    )
    session.commit()
    assert len(list(session.scalars(select(NotificationDelivery)))) == 2
    rule = {"name": "SensitiveRuleName", "state": "firing", "health": "ok", "labels": {"severity": "critical"}}
    ns.observe(
        session, get_secret_store(), dest, {"findings": [], "coverage": {"rules": "ok"}, "rules": [rule]}, timestamp
    )
    ns.observe(
        session,
        get_secret_store(),
        dest,
        {"findings": [], "coverage": {"rules": "ok"}, "rules": [rule]},
        timestamp + timedelta(seconds=61),
    )
    session.commit()
    count = len(list(session.scalars(select(NotificationDelivery))))
    rule["state"] = "inactive"
    rule["health"] = "err"
    ns.observe(
        session,
        get_secret_store(),
        dest,
        {"findings": [], "coverage": {"rules": "ok"}, "rules": [rule]},
        timestamp + timedelta(seconds=120),
    )
    session.commit()
    assert len(list(session.scalars(select(NotificationDelivery)))) == count


def test_retry_backoff_uncertain_manual_retry_and_revision_pause(setup, monkeypatch):
    _, session, principal, service, cid = setup
    dest = create(setup)
    ns.test(service, principal, cid, dest.id, dest.name)

    def fail(*_):
        raise transport.DeliveryError("connection_failed", retryable=True)

    monkeypatch.setattr(transport, "deliver", fail)
    ns.dispatch(get_session_factory(), get_secret_store())
    session.expire_all()
    row = session.scalar(select(NotificationDelivery))
    assert row.status == "pending" and row.attempts == 1 and row.available_at > ns.now()
    dest = session.get(NotificationDestination, dest.id)
    dest.last_attempt_at = None
    row.available_at = ns.now()
    session.commit()

    def unknown(*_):
        raise transport.DeliveryError("delivery_unconfirmed", uncertain=True)

    monkeypatch.setattr(transport, "deliver", unknown)
    ns.dispatch(get_session_factory(), get_secret_store())
    session.expire_all()
    row = session.get(NotificationDelivery, row.id)
    assert row.status == "uncertain"
    with pytest.raises(ConfirmationRequiredError):
        ns.retry(service, principal, cid, dest.id, row.id, "wrong")
    session.rollback()
    ns.retry(service, principal, cid, dest.id, row.id, dest.name)
    ns.pause(service, principal, cid, dest.id, dest.name)
    session.expire_all()
    assert session.get(NotificationDelivery, row.id).status == "cancelled"


def test_authorization_project_and_org_scope(setup):
    _, session, principal, service, cid = setup
    dest = create(setup)
    for role in ["operator", "viewer"]:
        with pytest.raises(PermissionDeniedError):
            ns.admin(service, replace(principal, roles=frozenset({role})), cid)
    with pytest.raises(NotFoundError):
        ns.admin(service, replace(principal, organization_id=uuid.uuid4()), cid)
    with pytest.raises(NotFoundError):
        ns.admin(service, replace(principal, project_id=uuid.uuid4()), cid)
    assert ns.authorized(session, dest).id == cid
    dest.project_id = uuid.uuid4()
    with pytest.raises(InvalidStateError):
        ns.authorized(session, dest)
    session.rollback()


def test_delivery_attempt_budget_and_stale_intent(setup, monkeypatch):
    _, session, principal, service, cid = setup
    dest = create(setup, max_per_hour=1)
    ns.test(service, principal, cid, dest.id, dest.name)
    ns.test(service, principal, cid, dest.id, dest.name)
    sent = []
    monkeypatch.setattr(transport, "deliver", lambda *_: sent.append(True))
    ns.dispatch(get_session_factory(), get_secret_store())
    session.expire_all()
    dest = session.get(NotificationDestination, dest.id)
    dest.last_attempt_at = None
    session.commit()
    ns.dispatch(get_session_factory(), get_secret_store())
    assert len(sent) == 1
    rows = list(session.scalars(select(NotificationDelivery)))
    pending = next(r for r in rows if r.status == "pending")
    pending.status = "sending"
    pending.claimed_at = ns.now() - timedelta(minutes=3)
    session.commit()
    ns.dispatch(get_session_factory(), get_secret_store())
    session.expire_all()
    assert session.get(NotificationDelivery, pending.id).status == "uncertain"


@pytest.mark.parametrize(
    "address", ["169.254.169.254", "127.0.0.1", "10.0.0.1", "::1", "::ffff:127.0.0.1", "224.0.0.1", "0.0.0.0"]
)
def test_network_deny_default(address, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(transport, "get_settings", lambda: SimpleNamespace(notification_allowed_cidrs=[]))
    assert not transport.permitted(address)


def test_network_pinning_rejects_mixed_answers(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_k: [(0, 0, 0, "", ("93.184.216.34", 443)), (0, 0, 0, "", ("169.254.169.254", 443))],
    )
    with pytest.raises(ValidationFailedError):
        transport.resolve("example.com", 443)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/hook",
        "https://user:password@example.com/hook",
        "https://example.com/hook?token=secret",
        "https://example.com/#fragment",
    ],
)
def test_webhook_url_validation(url):
    with pytest.raises(ValueError):
        DestinationInput(name="test", kind="webhook", url=url)


def test_expired_review_and_stale_revision(setup):
    from app.modules.kubernetes.custom_resource_models import CustomResourceReview

    _, session, principal, service, cid = setup
    dest = create(setup)
    body = DestinationInput(
        destination_id=dest.id,
        name=dest.name,
        kind="email",
        host="smtp.example.com",
        sender="p@example.com",
        recipient="a@example.com",
    )
    result = ns.review(service, principal, cid, body)
    row = session.get(CustomResourceReview, result["id"])
    row.expires_at = ns.now() - timedelta(seconds=1)
    session.commit()
    with pytest.raises(InvalidStateError):
        ns.approve(service, principal, cid, row.id, dest.name)
    session.rollback()
    first = ns.review(service, principal, cid, body)
    second = ns.review(service, principal, cid, body)
    ns.approve(service, principal, cid, first["id"], dest.name)
    with pytest.raises(InvalidStateError):
        ns.approve(service, principal, cid, second["id"], dest.name)
    session.rollback()


def test_credential_rotation_and_revoked_approver_stop_delivery(setup, monkeypatch):
    from app.modules.organizations.models import User

    _, session, principal, service, cid = setup
    cs = CredentialService(session, get_secret_store())
    key = cs.create(principal, name="notify-key", kind=CredentialKind.GENERIC_TOKEN, secret_value="dummy-token-v1")
    plan = ns.review(
        service,
        principal,
        cid,
        DestinationInput(name="hook", kind="webhook", url="https://receiver.example/secret-path", credential_id=key.id),
    )
    dest = ns.approve(service, principal, cid, plan["id"], "hook")
    ns.test(service, principal, cid, dest.id, "hook")
    sent = []
    monkeypatch.setattr(transport, "deliver", lambda *_: sent.append(True))
    cs.replace_secret(principal, key.id, secret_value="dummy-token-v2")
    ns.dispatch(get_session_factory(), get_secret_store())
    session.expire_all()
    assert not sent and session.scalar(select(NotificationDelivery)).status == "cancelled"
    user = session.get(User, principal.user_id)
    user.is_active = False
    session.commit()
    with pytest.raises(InvalidStateError):
        ns.authorized(session, dest)


def test_webhook_redirect_refused_and_body_not_logged(monkeypatch):
    import http.client

    class Reply:
        status = 302

    class Connection:
        def __init__(self, config):
            pass

        def request(self, *args):
            assert args[3]["Idempotency-Key"] == "stable-id"

        def getresponse(self):
            return Reply()

        def close(self):
            pass

    monkeypatch.setattr(transport, "PinnedHTTPSConnection", Connection)
    with pytest.raises(transport.DeliveryError) as error:
        transport.deliver(
            {
                "kind": "webhook",
                "url": "https://example.com/private",
                "host": "example.com",
                "port": 443,
                "auth": "private-token",
            },
            {"status": "firing"},
            "stable-id",
        )
    assert error.value.code == "webhook_rejected" and not error.value.retryable and "private" not in str(error.value)

    class Broken(Connection):
        def getresponse(self):
            raise http.client.RemoteDisconnected("secret receiver reply")

    monkeypatch.setattr(transport, "PinnedHTTPSConnection", Broken)
    with pytest.raises(transport.DeliveryError) as error:
        transport.deliver(
            {"kind": "webhook", "url": "https://example.com/private", "host": "example.com", "port": 443},
            {},
            "stable-id",
        )
    assert error.value.uncertain and "secret" not in str(error.value)


def test_private_network_policy_and_development_only_smtp(monkeypatch):
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "notification_allowed_cidrs", ["127.0.0.0/8", "10.0.0.0/8", "169.254.0.0/16"])
    assert transport.permitted("127.0.0.1") and transport.permitted("10.0.0.1")
    assert not transport.permitted("169.254.169.254")
    with pytest.raises(transport.DeliveryError):
        transport.smtp({"host": "127.0.0.1", "port": 1, "addresses": ["127.0.0.1"], "tls": "test_plain"})


def test_firing_and_resolved_share_opaque_alert_identity(setup):
    _, session, _, _, _ = setup
    dest = create(setup)
    ns.observe(session, get_secret_store(), dest, report([finding()]))
    ns.observe(session, get_secret_store(), dest, report([]))
    session.commit()
    rows = list(session.scalars(select(NotificationDelivery).order_by(NotificationDelivery.created_at)))
    payloads = [ns.unpack(get_secret_store(), row) for row in rows]
    assert len(payloads) == 2
    assert payloads[0]["alert_id"] == payloads[1]["alert_id"]
    assert payloads[0]["event_id"] != payloads[1]["event_id"]
    assert all(payload["schema_version"] == 1 for payload in payloads)

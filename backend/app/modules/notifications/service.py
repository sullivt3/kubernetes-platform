"""Reviewed configuration, source-aware alert episodes, and a durable outbox.

Unconfirmed deliveries are NOT silently retried. Administrators can explicitly
retry them with the same message ID after acknowledging possible duplication.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select

from app.core.errors import ConfirmationRequiredError, InvalidStateError, NotFoundError, ValidationFailedError
from app.core.secrets import SealedSecret
from app.modules.auditing import service as audit
from app.modules.cluster_lifecycle.models import Cluster, ClusterLifecycleState
from app.modules.credentials.models import Credential, CredentialKind
from app.modules.credentials.service import CredentialService
from app.modules.kubernetes import alerts, monitoring, reviewed_operations
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.modules.kubernetes.service import api_for, connection_target
from app.modules.notifications import transport
from app.modules.notifications.models import NotificationDelivery, NotificationDestination
from app.modules.notifications.schema import DestinationInput
from app.modules.organizations.identity import resolve_principal
from app.modules.organizations.models import User
from app.modules.organizations.policy import require

CATEGORY = "notification"
INACTIVE = {ClusterLifecycleState.DELETING, ClusterLifecycleState.DELETED}


def now():
    return datetime.now(UTC)


def unpack(store, row):
    return json.loads(store.unseal(SealedSecret(row.key_id, row.ciphertext)))


def seal(store, value):
    return store.seal(json.dumps(value, sort_keys=True).encode())


def admin(service, principal, cluster_id):
    require(principal, "organization.manage")
    cluster = service.cluster(principal, cluster_id)
    if principal.project_id is not None and cluster.project_id != principal.project_id:
        raise NotFoundError("Cluster not found")
    if cluster.lifecycle_state in INACTIVE:
        raise InvalidStateError("The cluster is being deleted")
    return cluster


def review(service, principal, cluster_id, body: DestinationInput):
    cluster = admin(service, principal, cluster_id)
    config = body.model_dump(mode="json")
    config["host"] = config["host"].encode("idna").decode("ascii").lower()
    config["addresses"] = transport.resolve(config["host"], config["port"])
    config["auth"] = None
    if body.credential_id:
        credential = service.session.get(Credential, body.credential_id)
        if (
            not credential
            or credential.organization_id != cluster.organization_id
            or credential.project_id not in {None, cluster.project_id}
            or credential.kind != CredentialKind.GENERIC_TOKEN
        ):
            raise NotFoundError("Notification credential not found in this scope")
        config["credential_fingerprint"] = hashlib.sha256(credential.ciphertext).hexdigest()
        secret = (
            CredentialService(service.session, service.secret_store)
            .reveal(cluster.organization_id, credential.id)
            .decode()
        )
        if body.kind == "email":
            try:
                auth = json.loads(secret)
                if set(auth) != {"username", "password"} or any(
                    not isinstance(v, str) or not v or len(v) > 4096 or "\r" in v or "\n" in v for v in auth.values()
                ):
                    raise ValueError
                config["auth"] = auth
            except (ValueError, TypeError):
                raise ValidationFailedError("SMTP credential must contain a username/password JSON object") from None
        else:
            if not secret or len(secret) > 4096 or any(ord(c) < 33 or ord(c) > 126 for c in secret):
                raise ValidationFailedError("Webhook credential must be a single bearer token")
            config["auth"] = secret
    transport.verify(config)
    old = service.session.get(NotificationDestination, body.destination_id) if body.destination_id else None
    if body.destination_id and (not old or old.cluster_id != cluster.id):
        raise NotFoundError("Notification destination not found")
    summary = {
        "kind": body.kind,
        "host": config["host"],
        "port": config["port"],
        "tls": body.tls if body.kind == "email" else "https",
        "sender": body.sender if body.kind == "email" else None,
        "recipient": body.recipient if body.kind == "email" else None,
        "approved_addresses": config["addresses"],
        "enabled": body.enabled,
        "severities": body.severities,
        "sources": body.sources,
        "send_resolved": body.send_resolved,
        "sustain_seconds": body.sustain_seconds,
        "max_per_hour": body.max_per_hour,
        "credential_configured": bool(body.credential_id),
        "payload_fields": [
            "schema_version",
            "event_id",
            "alert_id",
            "status",
            "severity",
            "source",
            "summary",
            "cluster",
            "observed_at",
        ],
        "notice": (
            "Payload excludes resource names, evidence, annotations and log contents. "
            "Transport verified; no message sent. Editing invalidates queued deliveries."
        ),
    }
    return reviewed_operations.persist(
        service,
        principal,
        cluster,
        CATEGORY,
        body.name,
        {"config": config, "previous_revision": str(old.revision) if old else None},
        summary,
    )


def approve(service, principal, cluster_id, review_id, confirm):
    cluster = admin(service, principal, cluster_id)
    service.session.scalar(select(Cluster).where(Cluster.id == cluster.id).with_for_update())
    row = service.session.scalar(
        select(CustomResourceReview)
        .where(CustomResourceReview.id == review_id, CustomResourceReview.cluster_id == cluster.id)
        .with_for_update()
    )
    if not row or row.created_by != principal.subject or row.specification.get("category") != CATEGORY:
        raise NotFoundError("Notification review not found")
    if confirm != row.specification["name"]:
        raise ConfirmationRequiredError("Repeat the destination name to approve delivery")
    if row.specification.get("destination_id"):
        return service.session.get(NotificationDestination, uuid.UUID(row.specification["destination_id"]))
    if row.expires_at < now():
        raise InvalidStateError("Notification review expired")
    payload = unpack(service.secret_store, row)
    config = payload["config"]
    destination_id = config.get("destination_id")
    dest = service.session.get(NotificationDestination, uuid.UUID(destination_id)) if destination_id else None
    if destination_id and (
        not dest or dest.cluster_id != cluster.id or str(dest.revision) != payload["previous_revision"]
    ):
        raise InvalidStateError("Destination changed; review again")
    # Trust may have narrowed since the handshake/review.
    if not all(transport.permitted(ip) for ip in config["addresses"]):
        raise InvalidStateError("Deployment network trust changed; review again")
    if not dest:
        if (
            service.session.scalar(
                select(func.count())
                .select_from(NotificationDestination)
                .where(NotificationDestination.cluster_id == cluster.id)
            )
            >= 20
        ):
            raise InvalidStateError("At most 20 destinations are allowed per cluster")
        if service.session.scalar(
            select(NotificationDestination.id).where(
                NotificationDestination.cluster_id == cluster.id, NotificationDestination.name == config["name"]
            )
        ):
            raise InvalidStateError("Destination name already exists")
        dest = NotificationDestination(
            organization_id=cluster.organization_id,
            project_id=cluster.project_id,
            cluster_id=cluster.id,
            name=config["name"],
        )
        service.session.add(dest)
    else:
        for delivery in service.session.scalars(
            select(NotificationDelivery).where(
                NotificationDelivery.destination_id == dest.id, NotificationDelivery.status.in_(["pending", "sending"])
            )
        ):
            delivery.status = "cancelled"
    sealed = seal(service.secret_store, config)
    dest.credential_id = uuid.UUID(config["credential_id"]) if config.get("credential_id") else None
    dest.credential_fingerprint = config.get("credential_fingerprint")
    dest.revision, dest.enabled = uuid.uuid4(), config["enabled"]
    dest.approved_by_id, dest.summary, dest.observation = principal.user_id, row.specification["summary"], {}
    dest.key_id, dest.ciphertext = sealed.key_id, sealed.ciphertext
    dest.scan_status = "not_checked"
    service.session.flush()
    row.specification = {**row.specification, "destination_id": str(dest.id), "approved": True}
    audit.record(
        service.session,
        principal=principal,
        action="notification.approve",
        resource_type="cluster",
        resource_id=cluster.id,
        details={"destination_id": str(dest.id), "enabled": dest.enabled},
    )
    service.session.commit()
    return dest


def destination(service, principal, cluster_id, destination_id):
    admin(service, principal, cluster_id)
    row = service.session.get(NotificationDestination, destination_id)
    if not row or row.cluster_id != cluster_id:
        raise NotFoundError("Notification destination not found")
    return row


def pause(service, principal, cluster_id, destination_id, confirm):
    dest = destination(service, principal, cluster_id, destination_id)
    if confirm != dest.name:
        raise ConfirmationRequiredError("Repeat the destination name")
    dest = service.session.scalar(
        select(NotificationDestination).where(NotificationDestination.id == dest.id).with_for_update()
    )
    dest.enabled = False
    for row in service.session.scalars(
        select(NotificationDelivery).where(
            NotificationDelivery.destination_id == dest.id, NotificationDelivery.status.in_(["pending", "sending"])
        )
    ):
        row.status = "cancelled"
    audit.record(
        service.session,
        principal=principal,
        action="notification.pause",
        resource_type="cluster",
        resource_id=cluster_id,
        details={"destination_id": str(dest.id)},
    )
    service.session.commit()


def queue(session, store, dest, key, kind, payload):
    if session.scalar(
        select(NotificationDelivery.id).where(
            NotificationDelivery.destination_id == dest.id,
            NotificationDelivery.revision == dest.revision,
            NotificationDelivery.event_key == key,
        )
    ):
        return
    if (
        session.scalar(
            select(func.count())
            .select_from(NotificationDelivery)
            .where(
                NotificationDelivery.destination_id == dest.id, NotificationDelivery.status.in_(["pending", "sending"])
            )
        )
        >= 500
    ):
        raise InvalidStateError("Notification outbox capacity reached")
    delivery_id = uuid.uuid4()
    sealed = seal(
        store,
        {
            **payload,
            "schema_version": 1,
            "event_id": str(delivery_id),
            "alert_id": key.split(":", 1)[0] if kind != "test" else None,
        },
    )
    session.add(
        NotificationDelivery(
            id=delivery_id,
            destination_id=dest.id,
            revision=dest.revision,
            event_key=key,
            kind=kind,
            status="pending",
            available_at=now(),
            key_id=sealed.key_id,
            ciphertext=sealed.ciphertext,
        )
    )


def test(service, principal, cluster_id, destination_id, confirm):
    dest = destination(service, principal, cluster_id, destination_id)
    if confirm != dest.name:
        raise ConfirmationRequiredError("Repeat the destination name to send a test")
    service.session.scalar(
        select(NotificationDestination).where(NotificationDestination.id == dest.id).with_for_update()
    )
    cluster = service.cluster(principal, cluster_id)
    queue(
        service.session,
        service.secret_store,
        dest,
        "test:" + str(uuid.uuid4()),
        "test",
        {
            "status": "test",
            "severity": "info",
            "source": "platform",
            "summary": "Notification delivery test",
            "cluster": cluster.name,
            "observed_at": now().isoformat(),
        },
    )
    audit.record(
        service.session,
        principal=principal,
        action="notification.test",
        resource_type="cluster",
        resource_id=cluster_id,
        details={"destination_id": str(dest.id)},
    )
    service.session.commit()


def authorized(session, dest):
    cluster = session.get(Cluster, dest.cluster_id, populate_existing=True)
    user = session.get(User, dest.approved_by_id, populate_existing=True) if dest.approved_by_id else None
    if not cluster or cluster.lifecycle_state in INACTIVE or not user or not user.is_active:
        raise InvalidStateError("Notification approval is no longer authorized")
    if cluster.organization_id != dest.organization_id or cluster.project_id != dest.project_id:
        raise InvalidStateError("Cluster scope changed; review notification delivery again")
    if dest.credential_fingerprint:
        credential = session.get(Credential, dest.credential_id, populate_existing=True) if dest.credential_id else None
        if (
            not credential
            or credential.organization_id != dest.organization_id
            or credential.project_id not in {None, dest.project_id}
            or hashlib.sha256(credential.ciphertext).hexdigest() != dest.credential_fingerprint
        ):
            raise InvalidStateError("Notification credential changed; review again")
    principal = resolve_principal(session, user, dest.organization_id, dest.project_id)
    require(principal, "organization.manage")
    # Reuse inventory scope enforcement rather than treating a stored cluster ID as authority.
    if principal.project_id is not None and cluster.project_id != principal.project_id:
        raise NotFoundError("Cluster not found")
    return cluster


def observe(session, store, dest, report, timestamp=None):
    timestamp = timestamp or now()
    config, states = unpack(store, dest), dict(dest.observation or {})
    cluster = authorized(session, dest)
    report = {**report, "coverage": dict(report["coverage"])}
    findings = list(report["findings"])
    for rule in report.get("rules", []):
        if rule.get("health") != "ok":
            report["coverage"]["rules"] = "unavailable"
        if rule.get("state") == "firing":
            severity = (rule.get("labels") or {}).get("severity", "warning")
            findings.append(
                {
                    "source": "rules",
                    "name": rule["name"],
                    "namespace": None,
                    "title": "Prometheus rule firing",
                    "severity": "critical" if severity == "critical" else "warning",
                }
            )
    seen = set()
    if len(findings) > 2000:
        raise InvalidStateError("Notification observation exceeds the bounded inventory")
    for finding in findings:
        if finding["severity"] not in config["severities"] or (
            config["sources"] and finding["source"] not in config["sources"]
        ):
            continue
        fingerprint = hashlib.sha256(
            json.dumps([finding[k] for k in ["source", "namespace", "name", "title"]]).encode()
        ).hexdigest()
        seen.add(fingerprint)
        state = dict(states.get(fingerprint) or {})
        if not state.get("active"):
            state = {
                "active": True,
                "episode": str(uuid.uuid4()),
                "since": timestamp.isoformat(),
                "source": finding["source"],
                "summary": finding["title"][:120],
                "severity": finding["severity"],
                "notified": False,
            }
        if (timestamp - datetime.fromisoformat(state["since"])).total_seconds() >= config["sustain_seconds"] and (
            not state["notified"] or state["severity"] != finding["severity"]
        ):
            state["severity"] = finding["severity"]
            queue(
                session,
                store,
                dest,
                state["episode"] + ":" + state["severity"],
                "firing",
                {
                    "status": "firing",
                    "severity": state["severity"],
                    "source": state["source"],
                    "summary": state["summary"],
                    "cluster": cluster.name,
                    "observed_at": timestamp.isoformat(),
                },
            )
            state["notified"] = True
        states[fingerprint] = state
    for fingerprint, state in list(states.items()):
        if fingerprint not in seen and report["coverage"].get(state["source"]) == "ok":
            if state.get("notified") and config["send_resolved"]:
                queue(
                    session,
                    store,
                    dest,
                    state["episode"] + ":resolved",
                    "resolved",
                    {
                        "status": "resolved",
                        "severity": state["severity"],
                        "source": state["source"],
                        "summary": state["summary"],
                        "cluster": cluster.name,
                        "observed_at": timestamp.isoformat(),
                    },
                )
            del states[fingerprint]
    dest.observation, dest.last_scan_at, dest.scan_status = states, timestamp, "ok"


def tick(session_factory, store):
    checked = failed = 0
    with session_factory() as session:
        ids = list(session.scalars(select(NotificationDestination.id).where(NotificationDestination.enabled.is_(True))))
    for dest_id in ids:
        with session_factory() as session:
            dest = session.scalar(
                select(NotificationDestination)
                .where(NotificationDestination.id == dest_id)
                .with_for_update(skip_locked=True)
            )
            if not dest or not dest.enabled:
                continue
            try:
                try:
                    cluster = authorized(session, dest)
                except Exception:
                    dest.enabled, dest.scan_status = False, "approval_revoked"
                    for queued in session.scalars(
                        select(NotificationDelivery).where(
                            NotificationDelivery.destination_id == dest.id, NotificationDelivery.status == "pending"
                        )
                    ):
                        queued.status, queued.error_code = "cancelled", "approval_revoked"
                    session.commit()
                    failed += 1
                    continue
                report: dict[str, Any] = {"findings": [], "coverage": {}}
                api = None
                try:
                    api = api_for(session, store, cluster)
                    connection = (
                        monitoring.PrometheusService.model_validate(cluster.prometheus_connection)
                        if cluster.prometheus_connection
                        else None
                    )
                    report = alerts.collect(api, connection)
                    alerts.collect_certificate(report, connection_target(session, store, cluster))
                except Exception:
                    # Backup failures must remain deliverable during a target API outage.
                    pass
                finally:
                    if api is not None:
                        api.close()
                try:
                    from app.modules.observability.scheduling import notification_report

                    backup_report = notification_report(session, store, cluster)
                    report["findings"] = [*report["findings"], *backup_report["findings"]]
                    report["coverage"] = {**report["coverage"], **backup_report["coverage"]}
                except Exception:
                    report["coverage"]["backups"] = "unavailable"
                observe(session, store, dest, report)
                session.commit()
                checked += 1
            except Exception:
                session.rollback()
                dest = session.get(NotificationDestination, dest_id)
                if dest:
                    dest.scan_status = "unavailable"
                    session.commit()
                failed += 1
    dispatch(session_factory, store)
    with session_factory() as session:
        session.execute(
            delete(NotificationDelivery).where(
                NotificationDelivery.created_at < now() - timedelta(days=30),
                NotificationDelivery.status.not_in(["pending", "sending"]),
            )
        )
        session.commit()
    return {"checked": checked, "failed": failed}


def dispatch(session_factory, store):
    # One destination lock serializes attempts across workers, pause and reconfiguration.
    with session_factory() as session:
        ids = list(session.scalars(select(NotificationDestination.id)))
    for dest_id in ids:
        with session_factory() as session:
            dest = session.scalar(
                select(NotificationDestination)
                .where(NotificationDestination.id == dest_id)
                .with_for_update(skip_locked=True)
            )
            if not dest:
                continue
            timestamp = now()
            for abandoned in session.scalars(
                select(NotificationDelivery).where(
                    NotificationDelivery.destination_id == dest.id,
                    NotificationDelivery.status == "sending",
                    NotificationDelivery.claimed_at < timestamp - timedelta(minutes=2),
                )
            ):
                abandoned.status, abandoned.error_code = "uncertain", "worker_interrupted"
            row = session.scalar(
                select(NotificationDelivery)
                .where(
                    NotificationDelivery.destination_id == dest.id,
                    NotificationDelivery.status == "pending",
                    NotificationDelivery.available_at <= timestamp,
                )
                .order_by(NotificationDelivery.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if not row:
                session.commit()
                continue
            config = unpack(store, dest)
            if (
                row.revision != dest.revision
                or (not dest.enabled and row.kind != "test")
                or row.created_at < timestamp - timedelta(days=1)
            ):
                row.status = "cancelled"
                session.commit()
                continue
            if dest.last_attempt_at and dest.last_attempt_at > timestamp - timedelta(seconds=30):
                session.commit()
                continue
            if not dest.rate_window_start or dest.rate_window_start <= timestamp - timedelta(hours=1):
                dest.rate_window_start, dest.rate_attempts = timestamp, 0
            if dest.rate_attempts >= config["max_per_hour"]:
                session.commit()
                continue
            try:
                authorized(session, dest)
            except Exception:
                dest.enabled, dest.scan_status = False, "approval_revoked"
                row.status, row.error_code = "cancelled", "approval_revoked"
                session.commit()
                continue
            row.status, row.claimed_at, row.attempts = "sending", timestamp, row.attempts + 1
            dest.last_attempt_at = timestamp
            dest.rate_attempts += 1
            # Keep durable intent before network I/O. Reacquire the destination lock
            # before the send; edits/pauses win if they happened during the gap.
            session.commit()
            session.expire_all()
            dest = session.scalar(
                select(NotificationDestination).where(NotificationDestination.id == dest_id).with_for_update()
            )
            session.refresh(row)
            if (
                not dest
                or row.revision != dest.revision
                or row.status != "sending"
                or (not dest.enabled and row.kind != "test")
            ):
                row.status = "cancelled"
                session.commit()
                continue
            try:
                authorized(session, dest)
                transport.deliver(unpack(store, dest), unpack(store, row), str(row.id))
                row.status, row.completed_at, row.error_code = "sent", now(), None
            except transport.DeliveryError as exc:
                row.error_code = exc.code
                row.status = (
                    "uncertain" if exc.uncertain else "pending" if exc.retryable and row.attempts < 5 else "failed"
                )
                row.available_at = now() + timedelta(seconds=min(3600, 60 * 2**row.attempts))
            except Exception:
                # Never include credential, receiver reply, URL path or exception text.
                row.status, row.error_code = "uncertain", "delivery_unconfirmed"
            session.commit()


def retry(service, principal, cluster_id, destination_id, delivery_id, confirm):
    dest = destination(service, principal, cluster_id, destination_id)
    service.session.scalar(
        select(NotificationDestination).where(NotificationDestination.id == dest.id).with_for_update()
    )
    row = service.session.get(NotificationDelivery, delivery_id)
    if not row or row.destination_id != dest.id:
        raise NotFoundError("Delivery not found")
    if confirm != dest.name:
        raise ConfirmationRequiredError("Repeat the destination name; retry may duplicate an unconfirmed delivery")
    if row.status not in {"uncertain", "failed"} or row.revision != dest.revision or row.attempts >= 5:
        raise InvalidStateError("Delivery cannot be retried; review its status/revision/attempt limit")
    row.status, row.available_at = "pending", now()
    audit.record(
        service.session,
        principal=principal,
        action="notification.retry",
        resource_type="cluster",
        resource_id=cluster_id,
        details={"delivery_id": str(row.id), "possible_duplicate": True},
    )
    service.session.commit()

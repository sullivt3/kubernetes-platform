"""Reviewed same-cluster endpoint recovery while owned session cleanup is pending.

Candidate checks use the existing CA and credentials, never a replacement
kubeconfig. All Kubernetes requests here are reads. Only the existing cleaner
revokes grants/deletes resources after the connection transaction commits.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import asdict, replace
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.core.errors import ConfirmationRequiredError, ConflictError, InvalidStateError, NotFoundError
from app.core.secrets import SealedSecret
from app.modules.auditing import service as audit
from app.modules.cluster_lifecycle.models import ClusterLifecycleState
from app.modules.command_center import sessions
from app.modules.command_center.session_models import CommandSession
from app.modules.credentials.models import Credential
from app.modules.infrastructure.models import ProviderConnection
from app.modules.kubernetes import client, reviewed_operations
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.modules.kubernetes.service import connection_target, validate_connection_settings
from app.modules.organizations.policy import require
from app.orchestration.models import Operation, OperationStatus

CATEGORY = "command_connection_recovery"


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    server_override: str = Field(min_length=1, max_length=512)
    tls_server_name: str | None = Field(default=None, max_length=253)


class Apply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    review_id: uuid.UUID
    confirm: str = Field(max_length=100)


def _authorize(service, principal, cluster_id):
    require(principal, "platform.manage")
    require(principal, "clusters.write")
    cluster = service.cluster(principal, cluster_id)
    service.session.refresh(cluster, with_for_update=True)
    if cluster.lifecycle_state in {ClusterLifecycleState.DELETED, ClusterLifecycleState.DELETING}:
        raise InvalidStateError("Cluster is being deleted")
    busy = service.session.scalar(
        select(Operation.id)
        .where(
            Operation.target_type == "cluster",
            Operation.target_id == str(cluster_id),
            Operation.status.in_(
                [OperationStatus.PENDING, OperationStatus.QUEUED, OperationStatus.RUNNING, OperationStatus.CANCELLING]
            ),
        )
        .limit(1)
    )
    if busy:
        raise InvalidStateError("Wait for active cluster operations to finish before recovering connectivity")
    # Prevent credential/provider rotation between proof and commit. Session
    # creation and normal connection updates already serialize on the cluster.
    credential_ids = {cluster.access_credential_id} - {None}
    if cluster.provider_connection_id:
        provider = service.session.scalar(
            select(ProviderConnection).where(ProviderConnection.id == cluster.provider_connection_id).with_for_update()
        )
        if provider and provider.credential_id:
            credential_ids.add(provider.credential_id)
    list(
        service.session.scalars(
            select(Credential).where(Credential.id.in_(credential_ids)).order_by(Credential.id).with_for_update()
        )
    )
    return cluster


def _pending(service, cluster):
    rows = list(
        service.session.scalars(
            select(CommandSession)
            .where(CommandSession.cluster_id == cluster.id, CommandSession.status != "closed")
            .order_by(CommandSession.id)
            .with_for_update()
        )
    )
    if not rows or len(rows) > 4 or any(row.status != "closing" for row in rows):
        raise InvalidStateError("Recovery requires only closing sessions; end active sessions first")
    identities = {row.specification.get("cluster_uid") for row in rows}
    if len(identities) != 1 or not next(iter(identities)):
        raise InvalidStateError("Pending sessions lack a consistent recorded cluster identity; investigate manually")
    return rows


def _digest(service, cluster, rows, target):
    # Credentials remain encrypted in the review. Store only a one-way binding,
    # not decrypted kubeconfig, tokens or private keys.
    provider = (
        service.session.get(ProviderConnection, cluster.provider_connection_id)
        if cluster.provider_connection_id
        else None
    )
    credential_ids = {cluster.access_credential_id, provider.credential_id if provider else None} - {None}
    credentials = list(service.session.scalars(select(Credential).where(Credential.id.in_(credential_ids))))
    value = {
        "cluster": str(cluster.id),
        "name": cluster.name,
        "organization": str(cluster.organization_id),
        "project": str(cluster.project_id),
        "credential": str(cluster.access_credential_id),
        "provider": str(cluster.provider_connection_id),
        "spec": cluster.spec,
        "provider_config": provider.config if provider else None,
        "credential_bindings": sorted(
            (str(credential.id), credential.key_id, hashlib.sha256(credential.ciphertext).hexdigest())
            for credential in credentials
        ),
        "target": {
            "kubeconfig": asdict(target.kubeconfig),
            "server": target.server_override,
            "tls": target.tls_server_name,
        },
        "sessions": [{"id": str(row.id), "spec": row.specification} for row in rows],
    }
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _verify(target, rows):
    api = None
    deadline = time.monotonic() + 20
    try:
        api = client.open_client(target)

        def read(path):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise InvalidStateError("Candidate verification timed out")
            status, raw = api.request("GET", path, timeout=min(5, remaining))
            if status == 404:
                return None
            if status != 200:
                raise InvalidStateError("Candidate resource cannot be inspected")
            obj = json.loads(raw)
            if not isinstance(obj, dict):
                raise InvalidStateError("Invalid candidate response")
            return obj

        system = read("/api/v1/namespaces/kube-system")
        if not system or system.get("metadata", {}).get("uid") != rows[0].specification["cluster_uid"]:
            raise InvalidStateError("Cluster identity differs")
        for row in rows:
            paths = [(sessions.ns_path(row), "namespace"), (sessions.binding_path(row), "binding")]
            if row.specification.get("profile", "admin") == "namespace-readonly":
                paths.append((sessions.binding_path(row).replace("/rolebindings/", "/roles/"), "role"))
            for path, key in paths:
                obj = read(path)
                if obj is not None:
                    if not row.specification.get("uids", {}).get(key):
                        raise InvalidStateError("Resource lacks a recorded identity")
                    sessions.owned(obj, row, key)
            if row.specification.get("profile", "admin") == "namespace-readonly":
                namespace = read("/api/v1/namespaces/" + row.specification["target_namespace"])
                # Match the cleaner: a recreated namespace is safe only when
                # both old scoped grant objects have already disappeared.
                if (
                    namespace
                    and namespace.get("metadata", {}).get("uid") != row.specification["target_namespace_uid"]
                    and any(read(path) is not None for path, _ in paths[1:])
                ):
                    raise InvalidStateError("Assigned namespace identity differs")
    except Exception:
        raise InvalidStateError(
            "Candidate verification failed. Check TLS trust, reachability, cluster identity and owned resource "
            "identities. No connection changes were saved; raw responses withheld."
        ) from None
    finally:
        if api is not None:
            api.close()


def review(service, principal, cluster_id, body):
    validate_connection_settings(body.server_override, body.tls_server_name)
    cluster = _authorize(service, principal, cluster_id)
    rows = _pending(service, cluster)
    target = connection_target(service.session, service.secret_store, cluster)
    candidate = replace(target, server_override=body.server_override, tls_server_name=body.tls_server_name)
    if candidate.server == target.server and candidate.verify_name == target.verify_name:
        raise InvalidStateError("The proposed connection is unchanged; retry normal session cleanup")
    _verify(candidate, rows)
    summary = {
        "cluster_uid": rows[0].specification["cluster_uid"],
        "previous_server": target.server,
        "server_override": body.server_override,
        "tls_server_name": body.tls_server_name,
        "sessions": [
            {
                "id": str(row.id),
                "namespace": sessions.namespace(row),
                "profile": row.specification.get("profile", "admin"),
            }
            for row in rows
        ],
    }
    return reviewed_operations.persist(
        service,
        principal,
        cluster,
        CATEGORY,
        "RECOVER " + cluster.name,
        {"baseline": _digest(service, cluster, rows, target), "candidate": body.model_dump()},
        summary,
    )


def apply(service, principal, cluster_id, body):
    cluster = _authorize(service, principal, cluster_id)
    row = service.session.scalar(
        select(CustomResourceReview)
        .where(CustomResourceReview.id == body.review_id, CustomResourceReview.cluster_id == cluster_id)
        .with_for_update()
    )
    if not row or row.created_by != principal.subject or row.specification.get("category") != CATEGORY:
        raise NotFoundError("Connection recovery review not found")
    if body.confirm != row.specification["name"]:
        raise ConfirmationRequiredError("Repeat the reviewed confirmation phrase")
    if row.result:
        # An accepted transaction is never applied again, even if the endpoint
        # was subsequently edited. Beat independently retries durable closing rows.
        return row.result
    if row.expires_at <= datetime.now(UTC):
        raise InvalidStateError("Connection recovery review expired")
    payload = json.loads(service.secret_store.unseal(SealedSecret(row.key_id, row.ciphertext)))
    rows = _pending(service, cluster)
    target = connection_target(service.session, service.secret_store, cluster)
    if payload["baseline"] != _digest(service, cluster, rows, target):
        raise ConflictError("Connection, credentials or pending sessions changed; create a new review")
    candidate = Candidate.model_validate(payload["candidate"])
    _verify(replace(target, **candidate.model_dump()), rows)
    cluster.api_server_override = candidate.server_override
    cluster.tls_server_name = candidate.tls_server_name or None
    ids = [row.id for row in rows]
    result = {"cluster_id": str(cluster.id), "session_ids": [str(i) for i in ids], "cleanup_requested": True}
    row.result = result
    audit.record(
        service.session,
        principal=principal,
        action="command_session.connection_recovered",
        resource_type="cluster",
        resource_id=cluster.id,
        resource_name=cluster.name,
        details={"review_id": str(row.id), **row.specification["summary"]},
    )
    service.session.commit()
    client.forget(cluster.id)
    for session_id in ids:
        sessions.enqueue_cleanup(session_id)
    return result

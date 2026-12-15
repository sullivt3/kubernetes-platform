"""Credential management.

Secret material flows in one direction: API -> SecretStore -> database. The only
way to obtain plaintext is :meth:`CredentialService.reveal`, which is intended for
orchestration workers and is never wired to an HTTP endpoint.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ConfirmationRequiredError, ConflictError, NotFoundError, ValidationFailedError
from app.core.principal import Principal
from app.core.secrets import SealedSecret, SecretStore
from app.modules.auditing import service as audit
from app.modules.cluster_lifecycle.models import Cluster, ClusterLifecycleState
from app.modules.credentials.models import Credential, CredentialKind

if TYPE_CHECKING:
    from app.modules.credentials.usage import Usage

MAX_SECRET_BYTES = 256 * 1024
_SENSITIVE_METADATA_KEY = re.compile(r"(pass|secret|token|private|key_material|credential)", re.I)


def _validate_payload(kind: CredentialKind, value: str) -> None:
    """Light structural checks so obvious mistakes fail early. Errors never echo the secret."""
    if not value.strip():
        raise ValidationFailedError("Secret value must not be empty")
    limit = 512 * 1024 if kind is CredentialKind.KUBECONFIG else MAX_SECRET_BYTES
    if len(value.encode()) > limit:
        raise ValidationFailedError(f"Secret value is too large (max {limit // 1024} KiB)")
    if kind is CredentialKind.SSH_PRIVATE_KEY and "PRIVATE KEY-----" not in value:
        raise ValidationFailedError("Value does not look like a PEM/OpenSSH private key")
    if kind is CredentialKind.KUBECONFIG and not ("clusters:" in value and "contexts:" in value):
        raise ValidationFailedError("Value does not look like a kubeconfig (missing clusters/contexts)")
    if kind is CredentialKind.GCP_SERVICE_ACCOUNT:
        try:
            document = json.loads(value)
        except json.JSONDecodeError:
            raise ValidationFailedError("GCP service account key must be JSON") from None
        if document.get("type") != "service_account":
            raise ValidationFailedError("JSON is not a GCP service account key")


def _validate_metadata(metadata: dict[str, str]) -> None:
    if len(metadata) > 20:
        raise ValidationFailedError("At most 20 metadata entries are allowed")
    for key, value in metadata.items():
        if _SENSITIVE_METADATA_KEY.search(key):
            raise ValidationFailedError(
                f"Metadata key '{key}' looks sensitive; metadata is stored unencrypted and shown in the UI"
            )
        if len(key) > 64 or len(value) > 256:
            raise ValidationFailedError("Metadata keys are limited to 64 and values to 256 characters")


class CredentialService:
    def __init__(self, session: Session, secret_store: SecretStore) -> None:
        self.session = session
        self.store = secret_store

    def create(
        self,
        principal: Principal,
        *,
        name: str,
        kind: CredentialKind,
        secret_value: str,
        description: str | None = None,
        public_metadata: dict[str, str] | None = None,
        project_id: uuid.UUID | None = None,
        commit: bool = True,
    ) -> Credential:
        _validate_payload(kind, secret_value)
        _validate_metadata(public_metadata or {})
        sealed = self.store.seal(secret_value.encode())
        credential = Credential(
            organization_id=principal.organization_id,
            project_id=project_id,
            name=name,
            kind=kind,
            description=description,
            public_metadata=public_metadata or {},
            secret_backend=self.store.backend_name,
            key_id=sealed.key_id,
            ciphertext=sealed.ciphertext,
            created_by_id=principal.user_id,
        )
        self.session.add(credential)
        try:
            self.session.flush()
        except IntegrityError as exc:
            self.session.rollback()
            raise ConflictError(f"A credential named '{name}' already exists") from exc
        audit.record(
            self.session,
            principal=principal,
            action="credential.create",
            resource_type="credential",
            resource_id=credential.id,
            resource_name=name,
            details={"kind": kind.value},
        )
        if commit:
            self.session.commit()
        return credential

    def replace_secret(self, principal: Principal, credential_id: uuid.UUID, secret_value: str) -> Credential:
        credential = self.get(principal, credential_id)
        _validate_payload(credential.kind, secret_value)
        clusters = list(
            self.session.scalars(
                select(Cluster)
                .where(Cluster.access_credential_id == credential_id)
                .order_by(Cluster.id)
                .with_for_update()
            )
        )
        if clusters:
            from app.modules.kubernetes.connection_guards import require_connection_idle
            from app.modules.organizations.policy import require

            require(principal, "clusters.write")
            for cluster in clusters:
                require_connection_idle(self.session, cluster.id)
        self.session.refresh(credential, with_for_update=True)
        if credential.kind is CredentialKind.KUBECONFIG and clusters:
            from app.modules.kubernetes import kubeconfig

            doc, context = kubeconfig.minify(kubeconfig.parse(secret_value), None)
            secret_value = kubeconfig.dump(doc)
            resolved = kubeconfig.resolve(secret_value)
            for cluster in clusters:
                cluster.api_endpoint = resolved.server
                cluster.kubeconfig_context = context
                detail = dict(cluster.status_detail or {})
                detail["connection_changed_at"] = datetime.now(UTC).isoformat()
                detail.pop("health", None)
                detail.pop("observed_at", None)
                detail["health_error"] = {
                    "code": "credentials_updated",
                    "message": "Credentials replaced; test the connection to refresh health",
                }
                cluster.status_detail = detail
                if cluster.lifecycle_state.value in {"active", "degraded", "unreachable"}:
                    cluster.lifecycle_state = ClusterLifecycleState.DEGRADED
        sealed = self.store.seal(secret_value.encode())
        credential.key_id = sealed.key_id
        credential.ciphertext = sealed.ciphertext
        credential.secret_backend = self.store.backend_name
        credential.rotated_at = datetime.now(UTC)
        audit.record(
            self.session,
            principal=principal,
            action="credential.rotate",
            resource_type="credential",
            resource_id=credential.id,
            resource_name=credential.name,
        )
        self.session.commit()
        from app.modules.kubernetes import client

        for cluster in clusters:
            client.forget(cluster.id)
        return credential

    def list_credentials(
        self,
        principal: Principal,
        *,
        kind: CredentialKind | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[Credential], int]:
        query = select(Credential).where(Credential.organization_id == principal.organization_id)
        if kind:
            query = query.where(Credential.kind == kind)
        total = self.session.scalar(select(func.count()).select_from(query.subquery())) or 0
        rows = self.session.scalars(query.order_by(Credential.name).limit(limit).offset(offset)).all()
        return list(rows), total

    def get(self, principal: Principal, credential_id: uuid.UUID) -> Credential:
        credential = self.session.scalar(
            select(Credential).where(
                Credential.id == credential_id, Credential.organization_id == principal.organization_id
            )
        )
        if credential is None:
            raise NotFoundError("Credential not found")
        return credential

    def usages(self, credential: Credential) -> list[Usage]:
        """Every user of the credential with its last check (machines, connections, clusters, notifications)."""
        from app.modules.credentials.usage import usages_for

        return usages_for(self.session, [credential])[credential.id]

    def usages_by_credential(self, credentials: list[Credential]) -> dict[uuid.UUID, list[Usage]]:
        from app.modules.credentials.usage import usages_for

        return usages_for(self.session, credentials)

    def delete(self, principal: Principal, credential_id: uuid.UUID, *, confirm: str | None) -> None:
        credential = self.get(principal, credential_id)
        if confirm != credential.name:
            raise ConfirmationRequiredError(
                "Deleting a credential is irreversible. Repeat its name to confirm.",
                details={"expected_confirmation": credential.name},
            )
        in_use = self.usages(credential)
        if in_use:
            raise ConflictError(
                "Credential is still in use and cannot be deleted",
                details={
                    "used_by": [u.label for u in in_use],
                    "usages": [{"kind": u.kind.value, "id": str(u.id), "name": u.name} for u in in_use],
                },
            )
        audit.record(
            self.session,
            principal=principal,
            action="credential.delete",
            resource_type="credential",
            resource_id=credential.id,
            resource_name=credential.name,
            details={"kind": credential.kind.value},
        )
        self.session.delete(credential)
        self.session.commit()

    def reveal(self, organization_id: uuid.UUID, credential_id: uuid.UUID) -> bytes:
        """Decrypt a credential for use by an orchestration step. NEVER expose via the API."""
        credential = self.session.scalar(
            select(Credential).where(Credential.id == credential_id, Credential.organization_id == organization_id)
        )
        if credential is None:
            raise NotFoundError("Credential not found")
        plaintext = self.store.unseal(SealedSecret(credential.key_id, credential.ciphertext))
        credential.last_used_at = datetime.now(UTC)
        self.session.commit()
        return plaintext

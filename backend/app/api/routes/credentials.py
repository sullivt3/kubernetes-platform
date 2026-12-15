"""Credentials API. Secret values are write-only: no endpoint ever returns them."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field, SecretStr

from app.api.auth import get_principal
from app.api.deps import (
    get_connection_service,
    get_credential_service,
    get_kubernetes_service,
    get_machine_service,
)
from app.api.schemas import ApiModel, Page
from app.core.principal import Principal
from app.modules.credentials.models import Credential, CredentialKind
from app.modules.credentials.revalidation import revalidate
from app.modules.credentials.service import CredentialService
from app.modules.credentials.usage import Usage, summarize
from app.modules.infrastructure.connections import ProviderConnectionService
from app.modules.infrastructure.service import MachineService
from app.modules.kubernetes.service import KubernetesService

router = APIRouter(prefix="/credentials", tags=["credentials"])

NAME_PATTERN = r"^[a-z0-9]([-a-z0-9_.]{0,126}[a-z0-9])?$"


class CredentialCreate(BaseModel):
    name: str = Field(pattern=NAME_PATTERN, description="Lowercase identifier, unique per organization")
    kind: CredentialKind
    secret_value: SecretStr = Field(description="Secret material. Encrypted at rest and never returned.")
    description: str | None = Field(default=None, max_length=1000)
    public_metadata: dict[str, str] = Field(
        default_factory=dict, description="Non-secret descriptive values (e.g. username, access key ID)"
    )
    project_id: uuid.UUID | None = None


class CredentialSecretReplace(BaseModel):
    secret_value: SecretStr


class UsageSummary(BaseModel):
    total: int = Field(description="Machines, provider connections, clusters and notification destinations using it")
    failing: int = Field(description="Users whose last check was refused because of this credential")
    needs_check: int = Field(description="Users not checked since the secret was replaced, or needing review")


class CredentialUsage(BaseModel):
    kind: str = Field(description="machine, provider_connection, cluster or notification_destination")
    id: uuid.UUID
    name: str
    project_id: uuid.UUID | None
    state: str = Field(description="ok, failing, needs_check, unchecked or other_issue")
    message: str | None
    checked_at: datetime | None
    revalidatable: bool
    cluster_id: uuid.UUID | None = None
    cluster_name: str | None = None


class RevalidationResult(BaseModel):
    kind: str
    id: uuid.UUID
    name: str
    status: str = Field(description="started or skipped")
    operation_id: uuid.UUID | None = None
    reason: str | None = None


class CredentialRevalidation(BaseModel):
    results: list[RevalidationResult]


class CredentialOut(ApiModel):
    id: uuid.UUID
    name: str
    kind: CredentialKind
    description: str | None
    public_metadata: dict[str, str]
    secret_backend: str
    key_id: str
    project_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    rotated_at: datetime | None
    last_used_at: datetime | None
    usage: UsageSummary | None = None


class CredentialDetail(CredentialOut):
    used_by: list[str]
    usages: list[CredentialUsage]


def _out(credential: Credential, usages: list[Usage]) -> CredentialOut:
    out = CredentialOut.model_validate(credential)
    out.usage = UsageSummary(**summarize(usages))
    return out


@router.post("", response_model=CredentialOut, status_code=201)
def create_credential(
    body: CredentialCreate,
    principal: Principal = Depends(get_principal),
    service: CredentialService = Depends(get_credential_service),
) -> CredentialOut:
    credential = service.create(
        principal,
        name=body.name,
        kind=body.kind,
        secret_value=body.secret_value.get_secret_value(),
        description=body.description,
        public_metadata=body.public_metadata,
        project_id=body.project_id,
    )
    return _out(credential, [])


@router.get("", response_model=Page[CredentialOut])
def list_credentials(
    kind: CredentialKind | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(get_principal),
    service: CredentialService = Depends(get_credential_service),
) -> Page[CredentialOut]:
    rows, total = service.list_credentials(principal, kind=kind, limit=limit, offset=offset)
    usages = service.usages_by_credential(rows)
    return Page(items=[_out(r, usages[r.id]) for r in rows], total=total, limit=limit, offset=offset)


@router.get("/{credential_id}", response_model=CredentialDetail)
def get_credential(
    credential_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    service: CredentialService = Depends(get_credential_service),
) -> CredentialDetail:
    credential = service.get(principal, credential_id)
    usages = service.usages(credential)
    return CredentialDetail(
        **_out(credential, usages).model_dump(),
        used_by=[u.label for u in usages],
        usages=[CredentialUsage(**u.as_dict()) for u in usages],
    )


@router.put("/{credential_id}/secret", response_model=CredentialOut)
def replace_secret(
    credential_id: uuid.UUID,
    body: CredentialSecretReplace,
    principal: Principal = Depends(get_principal),
    service: CredentialService = Depends(get_credential_service),
) -> CredentialOut:
    """Rotate the secret material. The new value is re-encrypted with the current primary key.

    Users checked before the rotation become ``needs_check``; re-check them with ``/revalidate``.
    """
    credential = service.replace_secret(principal, credential_id, body.secret_value.get_secret_value())
    return _out(credential, service.usages(credential))


@router.post("/{credential_id}/revalidate", response_model=CredentialRevalidation, status_code=202)
def revalidate_users(
    credential_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    service: CredentialService = Depends(get_credential_service),
    machines: MachineService = Depends(get_machine_service),
    connections: ProviderConnectionService = Depends(get_connection_service),
    kubernetes: KubernetesService = Depends(get_kubernetes_service),
) -> CredentialRevalidation:
    """Re-check every machine, provider connection and cluster using this credential.

    Each check is its own tracked operation; results appear in the credential's usages.
    """
    credential = service.get(principal, credential_id)
    results = revalidate(
        service.session,
        principal,
        credential,
        service.usages(credential),
        machines=machines,
        connections=connections,
        kubernetes=kubernetes,
    )
    return CredentialRevalidation(results=[RevalidationResult(**r) for r in results])


@router.delete("/{credential_id}", status_code=204, response_class=Response)
def delete_credential(
    credential_id: uuid.UUID,
    confirm: str | None = Query(default=None, description="Must equal the credential name"),
    principal: Principal = Depends(get_principal),
    service: CredentialService = Depends(get_credential_service),
) -> Response:
    service.delete(principal, credential_id, confirm=confirm)
    return Response(status_code=204)

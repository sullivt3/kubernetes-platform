"""Catalog of infrastructure providers, Kubernetes distributions and operation types."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.modules.cluster_lifecycle.distributions.registry import DistributionDescriptor, distribution_registry
from app.modules.cluster_lifecycle.versions import kubernetes_versions
from app.modules.infrastructure import facts as facts_mod
from app.modules.providers.registry import ProviderDescriptor, provider_registry
from app.orchestration.runtime import load_workflows
from app.orchestration.workflow import workflow_registry

router = APIRouter(prefix="/catalog", tags=["catalog"])


class OperationTypeDescriptor(BaseModel):
    type: str
    title: str
    description: str
    destructive: bool
    user_startable: bool


@router.get("/providers", response_model=list[ProviderDescriptor])
def list_providers() -> list[ProviderDescriptor]:
    return provider_registry.describe_all()


@router.get("/distributions", response_model=list[DistributionDescriptor])
def list_distributions() -> list[DistributionDescriptor]:
    return distribution_registry.describe_all()


class KubernetesVersions(BaseModel):
    available: bool
    latest: str | None
    versions: list[dict[str, str]]
    minimum_minor: str
    message: str | None


@router.get("/kubernetes-versions", response_model=KubernetesVersions)
def list_kubernetes_versions() -> KubernetesVersions:
    """Currently supported upstream minor versions (from dl.k8s.io, cached for an hour)."""
    catalog = kubernetes_versions()
    return KubernetesVersions(**catalog.__dict__)


@router.get("/operation-types", response_model=list[OperationTypeDescriptor])
def list_operation_types() -> list[OperationTypeDescriptor]:
    load_workflows()
    return [
        OperationTypeDescriptor(
            type=w.type,
            title=w.title,
            description=w.description,
            destructive=w.destructive,
            user_startable=w.user_startable,
        )
        for w in workflow_registry.all()
    ]


class OsFamily(BaseModel):
    id: str
    name: str
    versions: list[str]
    package_manager: str
    notes: str


class InspectionCheck(BaseModel):
    key: str
    label: str
    meaning: str
    passes: str
    warns: str
    fails: str


class MachineInspectionReference(BaseModel):
    supported_os: list[OsFamily]
    architectures: list[str]
    checks: list[InspectionCheck]
    required_facts: list[str]


@router.get("/machine-inspection", response_model=MachineInspectionReference)
def machine_inspection() -> MachineInspectionReference:
    """The supported OS matrix and what each prerequisite check means, with its pass/warn/fail rule."""
    return MachineInspectionReference(
        supported_os=[OsFamily(**f) for f in facts_mod.OS_FAMILIES],
        architectures=sorted(facts_mod.SUPPORTED_ARCH),
        checks=[InspectionCheck(**vars(c)) for c in facts_mod.CHECKS],
        required_facts=list(facts_mod.REQUIRED_FACTS),
    )

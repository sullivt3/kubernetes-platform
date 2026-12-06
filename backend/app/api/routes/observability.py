"""Encrypted off-host observability archive catalog and reviewed operations."""

import uuid
from types import SimpleNamespace

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy import select

from app.api.auth import get_principal
from app.api.deps import get_kubernetes_service
from app.core.principal import Principal
from app.modules.kubernetes import reviewed_operations as tasks
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.modules.kubernetes.service import KubernetesService
from app.modules.observability import scheduling
from app.modules.observability import service as recovery
from app.orchestration.models import Operation

router = APIRouter(prefix="/clusters/{cluster_id}/observability-recovery", tags=["observability-recovery"])


@router.get("/schedules")
def schedules(
    cluster_id: uuid.UUID,
    response: Response,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    response.headers["Cache-Control"] = "no-store"
    return scheduling.inventory(service, principal, cluster_id)


@router.post("/schedules")
def configure_schedule(
    cluster_id: uuid.UUID,
    body: scheduling.Approval,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    return scheduling.configure(service, principal, cluster_id, body)


@router.post("/schedules/{schedule_id}/pause")
def pause_schedule(
    cluster_id: uuid.UUID,
    schedule_id: uuid.UUID,
    body: scheduling.Pause,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    return scheduling.pause(service, principal, cluster_id, schedule_id, body)


class Approval(BaseModel):
    confirm: str


@router.get("")
def inventory(
    cluster_id: uuid.UUID,
    response: Response,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    cluster = recovery.admin(service, principal, cluster_id)
    response.headers["Cache-Control"] = "no-store"
    root, settings = recovery.configured()
    interrupted = []
    import json

    for stage in root.glob("working-*"):
        try:
            state = json.loads((stage / "pause-state.json").read_text())
            scope = state.get("scope", {})
            if scope.get("organization_id") == str(cluster.organization_id) and scope.get("project_id") == (
                str(cluster.project_id) if cluster.project_id else None
            ):
                interrupted.append({"id": state["token"], "namespace": state["plan"]["namespace"]})
        except (OSError, ValueError, KeyError):
            continue
    retained = []
    verified_operations: dict[str, dict[str, str | bool | None]] = {}
    for row in service.session.scalars(
        select(CustomResourceReview)
        .where(CustomResourceReview.cluster_id == cluster_id, CustomResourceReview.created_by == principal.subject)
        .order_by(CustomResourceReview.created_at.desc())
        .limit(100)
    ):
        specification = row.specification
        summary = specification.get("summary", {})
        if (
            specification.get("category") == recovery.CATEGORY
            and summary.get("action") == "verify"
            and specification.get("operation_id")
        ):
            verified = service.session.get(Operation, uuid.UUID(specification["operation_id"]))
            if (
                verified
                and verified.status.value == "succeeded"
                and verified.result
                and verified.result.get("status") == "verified"
            ):
                verified_operations.setdefault(
                    summary["original_operation"],
                    {
                        "operation_id": str(verified.id),
                        "rpo_target_met": verified.result.get("rpo_target_met"),
                        "rto_target_met": verified.result.get("rto_target_met"),
                    },
                )
        if (
            specification.get("category") != recovery.CATEGORY
            or summary.get("action") != "restore"
            or not specification.get("operation_id")
        ):
            continue
        operation = service.session.get(Operation, uuid.UUID(specification["operation_id"]))
        if operation:
            retained.append(
                {
                    "id": str(row.id),
                    "namespace": summary["namespace"],
                    "backup_id": summary["backup_id"],
                    "operation_id": str(operation.id),
                    "status": operation.status.value,
                    "verification": verified_operations.get(str(operation.id))
                    or (
                        {
                            "operation_id": str(operation.id),
                            "rpo_target_met": operation.result.get("rpo_target_met"),
                            "rto_target_met": operation.result.get("rto_target_met"),
                        }
                        if operation.status.value == "succeeded"
                        and operation.result
                        and operation.result.get("status") == "verified"
                        else None
                    ),
                    "phase": specification.get("progress", {}).get("phase"),
                    "diagnostics": specification.get("progress", {}).get("diagnostics"),
                }
            )
    return {
        "retained_restores": retained,
        "interrupted": interrupted,
        "backups": recovery.catalog(
            root, SimpleNamespace(organization_id=cluster.organization_id, project_id=cluster.project_id)
        ),
        "restore_configured": bool(settings.observability_identity_file),
        "recipient": settings.observability_recipient,
    }


@router.post("/review", status_code=201)
def review(
    cluster_id: uuid.UUID,
    body: recovery.RecoveryInput,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    return recovery.review(service, principal, cluster_id, body)


@router.post("/reviews/{review_id}/approve", status_code=202)
def approve(
    cluster_id: uuid.UUID,
    review_id: uuid.UUID,
    body: Approval,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    return tasks.submit(
        service, principal, cluster_id, review_id, body.confirm, recovery.CATEGORY, recovery.WORKFLOW, lambda _: 1
    )

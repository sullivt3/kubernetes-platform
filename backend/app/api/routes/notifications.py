"""Administrator-reviewed external notification destinations and delivery history."""

import uuid

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy import select

from app.api.auth import get_principal
from app.api.deps import get_kubernetes_service
from app.core.principal import Principal
from app.modules.auditing import service as audit
from app.modules.kubernetes.service import KubernetesService
from app.modules.notifications import service as notifications
from app.modules.notifications.models import NotificationDelivery, NotificationDestination
from app.modules.notifications.schema import DestinationInput

router = APIRouter(prefix="/clusters/{cluster_id}/notifications", tags=["notifications"])


class Confirmation(BaseModel):
    confirm: str


def public(dest):
    return {
        "id": dest.id,
        "name": dest.name,
        "revision": dest.revision,
        "enabled": dest.enabled,
        "configuration": dest.summary,
        "last_scan_at": dest.last_scan_at,
        "scan_status": dest.scan_status,
    }


@router.get("")
def inventory(
    cluster_id: uuid.UUID,
    response: Response,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    notifications.admin(service, principal, cluster_id)
    response.headers["Cache-Control"] = "no-store"
    rows = list(
        service.session.scalars(
            select(NotificationDestination)
            .where(NotificationDestination.cluster_id == cluster_id)
            .order_by(NotificationDestination.created_at)
        )
    )
    history = service.session.scalars(
        select(NotificationDelivery)
        .where(NotificationDelivery.destination_id.in_([d.id for d in rows]))
        .order_by(NotificationDelivery.created_at.desc())
        .limit(100)
    )
    return {
        "destinations": [public(row) for row in rows],
        "deliveries": [
            {
                "id": d.id,
                "destination_id": d.destination_id,
                "kind": d.kind,
                "status": d.status,
                "attempts": d.attempts,
                "available_at": d.available_at,
                "created_at": d.created_at,
                "completed_at": d.completed_at,
                "error_code": d.error_code,
            }
            for d in history
        ],
        "retention_days": 30,
    }


@router.post("/review", status_code=201)
def review(
    cluster_id: uuid.UUID,
    body: DestinationInput,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    return notifications.review(service, principal, cluster_id, body)


@router.post("/reviews/{review_id}/approve")
def approve(
    cluster_id: uuid.UUID,
    review_id: uuid.UUID,
    body: Confirmation,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    return public(notifications.approve(service, principal, cluster_id, review_id, body.confirm))


@router.post("/{destination_id}/pause", status_code=204)
def pause(
    cluster_id: uuid.UUID,
    destination_id: uuid.UUID,
    body: Confirmation,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    notifications.pause(service, principal, cluster_id, destination_id, body.confirm)


@router.post("/{destination_id}/test", status_code=202)
def test(
    cluster_id: uuid.UUID,
    destination_id: uuid.UUID,
    body: Confirmation,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    notifications.test(service, principal, cluster_id, destination_id, body.confirm)
    return {"status": "queued"}


@router.post("/{destination_id}/deliveries/{delivery_id}/retry", status_code=202)
def retry(
    cluster_id: uuid.UUID,
    destination_id: uuid.UUID,
    delivery_id: uuid.UUID,
    body: Confirmation,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    notifications.retry(service, principal, cluster_id, destination_id, delivery_id, body.confirm)
    return {"status": "queued"}


@router.delete("/{destination_id}", status_code=204)
def delete_destination(
    cluster_id: uuid.UUID,
    destination_id: uuid.UUID,
    confirm: str = "",
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    dest = notifications.destination(service, principal, cluster_id, destination_id)
    dest = service.session.scalar(
        select(NotificationDestination).where(NotificationDestination.id == dest.id).with_for_update()
    )
    assert dest is not None
    if confirm != dest.name:
        from app.core.errors import ConfirmationRequiredError

        raise ConfirmationRequiredError("Repeat the destination name to delete its configuration and delivery history")
    audit.record(
        service.session,
        principal=principal,
        action="notification.delete",
        resource_type="cluster",
        resource_id=cluster_id,
        details={"destination_id": str(dest.id)},
    )
    service.session.delete(dest)
    service.session.commit()

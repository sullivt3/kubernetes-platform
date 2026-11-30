"""Tenant-scoped reusable workflow definitions and reviewed runs."""

import uuid

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.auth import get_principal
from app.api.deps import get_kubernetes_service
from app.api.routes.operations import OperationDetail
from app.core.principal import Principal
from app.modules.custom_workflows import branching, images, jobs, rollout, scheduling
from app.modules.custom_workflows import service as workflows
from app.modules.custom_workflows.models import CustomWorkflow
from app.modules.kubernetes import reviewed_operations as tasks
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.modules.kubernetes.service import KubernetesService
from app.orchestration.models import Operation

router = APIRouter(prefix="/clusters/{cluster_id}/custom-workflows", tags=["custom workflows"])


class Confirmation(BaseModel):
    confirm: str


class Run(Confirmation):
    model_config = ConfigDict(extra="forbid")
    review_id: uuid.UUID


@router.get("")
def inventory(
    cluster_id: uuid.UUID,
    response: Response,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    service.cluster(principal, cluster_id)
    response.headers["Cache-Control"] = "no-store"
    return [
        workflows.public(row)
        for row in service.session.scalars(
            select(CustomWorkflow)
            .where(CustomWorkflow.cluster_id == cluster_id)
            .order_by(CustomWorkflow.name)
            .limit(100)
        )
    ]


@router.post("", status_code=201)
def create(
    cluster_id: uuid.UUID,
    body: workflows.WorkflowInput,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    return workflows.save(service, principal, cluster_id, body)


@router.put("/{workflow_id}")
def update(
    cluster_id: uuid.UUID,
    workflow_id: uuid.UUID,
    body: workflows.WorkflowInput,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    return workflows.save(service, principal, cluster_id, body, workflow_id)


@router.post("/{workflow_id}/reveal")
def reveal(
    cluster_id: uuid.UUID,
    workflow_id: uuid.UUID,
    response: Response,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    response.headers["Cache-Control"] = "no-store"
    return workflows.reveal(service, principal, cluster_id, workflow_id)


@router.post("/{workflow_id}/forget")
def forget(
    cluster_id: uuid.UUID,
    workflow_id: uuid.UUID,
    body: Confirmation,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    return workflows.forget(service, principal, cluster_id, workflow_id, body.confirm)


@router.post("/{workflow_id}/review")
def review(
    cluster_id: uuid.UUID,
    workflow_id: uuid.UUID,
    response: Response,
    body: workflows.ReviewInput | None = None,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    response.headers["Cache-Control"] = "no-store"
    return workflows.preview(service, principal, cluster_id, workflow_id, body)


@router.post("/{workflow_id}/run", status_code=202)
def run(
    cluster_id: uuid.UUID,
    workflow_id: uuid.UUID,
    body: Run,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    workflows.find(service, principal, cluster_id, workflow_id)
    row = service.session.get(CustomResourceReview, body.review_id)
    if not row or row.specification.get("summary", {}).get("workflow_id") != str(workflow_id):
        from app.core.errors import NotFoundError

        raise NotFoundError("Workflow review not found")
    return OperationDetail.model_validate(
        tasks.submit(
            service,
            principal,
            cluster_id,
            body.review_id,
            body.confirm,
            "custom_workflow",
            "cluster.custom_workflow",
            lambda r: len(r.specification["summary"]["steps"]),
        )
    )


@router.get("/{workflow_id}/history")
def history(
    cluster_id: uuid.UUID,
    workflow_id: uuid.UUID,
    response: Response,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    workflows.find(service, principal, cluster_id, workflow_id)
    response.headers["Cache-Control"] = "no-store"
    rows = service.session.scalars(
        select(CustomResourceReview)
        .where(
            CustomResourceReview.cluster_id == cluster_id,
            CustomResourceReview.specification["category"].as_string() == "custom_workflow",
            CustomResourceReview.specification["summary"]["workflow_id"].as_string() == str(workflow_id),
        )
        .order_by(CustomResourceReview.created_at.desc())
        .limit(20)
    )
    reviews = list(rows)
    identifiers = [uuid.UUID(r.specification["operation_id"]) for r in reviews if r.specification.get("operation_id")]
    statuses = (
        {str(o.id): o.status for o in service.session.scalars(select(Operation).where(Operation.id.in_(identifiers)))}
        if identifiers
        else {}
    )
    return [
        {
            "id": r.id,
            "created_at": r.created_at,
            "summary": r.specification["summary"],
            "operation_id": r.specification.get("operation_id"),
            "execution": branching.public_execution(r, statuses.get(str(r.specification.get("operation_id") or ""))),
        }
        for r in reviews
    ]


@router.post("/{workflow_id}/inputs")
def inputs(
    cluster_id: uuid.UUID,
    workflow_id: uuid.UUID,
    response: Response,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    response.headers["Cache-Control"] = "no-store"
    return workflows.input_schema(service, principal, cluster_id, workflow_id)


@router.get("/{workflow_id}/schedule")
def schedule_state(
    cluster_id: uuid.UUID,
    workflow_id: uuid.UUID,
    response: Response,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    response.headers["Cache-Control"] = "no-store"
    return scheduling.get(service, principal, cluster_id, workflow_id)


@router.post("/{workflow_id}/schedule")
def approve_schedule(
    cluster_id: uuid.UUID,
    workflow_id: uuid.UUID,
    body: scheduling.Approval,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    return scheduling.configure(service, principal, cluster_id, workflow_id, body)


@router.post("/{workflow_id}/schedule/pause")
def pause_schedule(
    cluster_id: uuid.UUID,
    workflow_id: uuid.UUID,
    body: scheduling.Pause,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    return scheduling.pause(service, principal, cluster_id, workflow_id, body)


class DeploymentHistoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    namespace: str = Field(pattern=workflows.DNS, max_length=63)
    name: str = Field(pattern=r"^[a-z0-9](?:[-a-z0-9.]*[a-z0-9])?$", max_length=253)


@router.post("/deployment-history")
def deployment_history(
    cluster_id: uuid.UUID,
    body: DeploymentHistoryInput,
    response: Response,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    from app.modules.auditing import service as audit
    from app.modules.kubernetes.custom_resources import request
    from app.modules.organizations.policy import require

    require(principal, "clusters.write")
    response.headers["Cache-Control"] = "no-store"
    cluster, api = service.api(principal, cluster_id)
    try:
        deployment = request(api, "GET", f"/apis/apps/v1/namespaces/{body.namespace}/deployments/{body.name}")
        result = rollout.public_history(api, deployment)
    finally:
        api.close()
    audit.record(
        service.session,
        principal=principal,
        action="custom_workflow.rollout_history",
        resource_type="cluster",
        resource_id=cluster.id,
        details={"namespace": body.namespace, "name": body.name},
    )
    service.session.commit()
    return result


@router.post("/deployment-containers")
def deployment_containers(
    cluster_id: uuid.UUID,
    body: DeploymentHistoryInput,
    response: Response,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    from app.modules.auditing import service as audit
    from app.modules.kubernetes.custom_resources import request
    from app.modules.organizations.policy import require

    require(principal, "clusters.write")
    response.headers["Cache-Control"] = "no-store"
    cluster, api = service.api(principal, cluster_id)
    try:
        deployment = request(api, "GET", f"/apis/apps/v1/namespaces/{body.namespace}/deployments/{body.name}")
        result = images.public_containers(deployment)
    finally:
        api.close()
    audit.record(
        service.session,
        principal=principal,
        action="custom_workflow.image_containers",
        resource_type="cluster",
        resource_id=cluster.id,
        details={"namespace": body.namespace, "name": body.name},
    )
    service.session.commit()
    return result


@router.post("/cronjob-template")
def cronjob_template(
    cluster_id: uuid.UUID,
    body: DeploymentHistoryInput,
    response: Response,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
):
    from app.modules.auditing import service as audit
    from app.modules.kubernetes.custom_resources import request
    from app.modules.organizations.policy import require

    require(principal, "clusters.write")
    response.headers["Cache-Control"] = "no-store"
    cluster, api = service.api(principal, cluster_id)
    try:
        source = request(api, "GET", f"/apis/batch/v1/namespaces/{body.namespace}/cronjobs/{body.name}")
        result = jobs.public_source(source)
    finally:
        api.close()
    audit.record(
        service.session,
        principal=principal,
        action="custom_workflow.job_template",
        resource_type="cluster",
        resource_id=cluster.id,
        details={"namespace": body.namespace, "name": body.name},
    )
    service.session.commit()
    return result

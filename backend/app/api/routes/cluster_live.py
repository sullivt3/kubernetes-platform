"""Cluster connectivity and live Kubernetes data.

Reads go to the cluster's API at request time (with timeouts). When a cluster is
unreachable these endpoints return 503 ``cluster_unreachable``; the rest of the
platform keeps working.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Path, Query, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, SecretStr

from app.api.auth import get_principal
from app.api.deps import get_kubernetes_service
from app.api.routes.operations import OperationDetail
from app.core.principal import Principal
from app.modules.command_center import connection_recovery
from app.modules.kubernetes.nodes import DrainOptions, TaintIn
from app.modules.kubernetes.security_report import SecurityReport
from app.modules.kubernetes.service import KubernetesService

router = APIRouter(prefix="/clusters", tags=["cluster connectivity"])


def inventory_response(response: Response, result: dict[str, Any], include_coverage: bool) -> Any:
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Inventory-Truncated"] = str(result["truncated"]).lower()
    response.headers["X-Inventory-Coverage"] = json.dumps(result["coverage"], separators=(",", ":"))
    return result if include_coverage else result["items"]


class KubeconfigInspect(BaseModel):
    kubeconfig: SecretStr


class ClusterImport(BaseModel):
    name: str = Field(description="Lowercase DNS label")
    kubeconfig: SecretStr = Field(description="Kubeconfig YAML; only the selected context is stored (encrypted)")
    context: str | None = None
    server_override: str | None = Field(default=None, description="Reach the API server through this https URL")
    tls_server_name: str | None = Field(default=None, description="Name/IP to verify in the API server certificate")
    description: str | None = Field(default=None, max_length=1000)


class ConnectionSettings(BaseModel):
    server_override: str | None = None
    tls_server_name: str | None = None


class ClusterImported(BaseModel):
    cluster_id: uuid.UUID
    operation: OperationDetail


class MetricsServerInstall(BaseModel):
    kubelet_insecure_tls: bool = False


@router.post("/import/inspect")
def inspect_kubeconfig(
    body: KubeconfigInspect, service: KubernetesService = Depends(get_kubernetes_service)
) -> dict[str, Any]:
    """List the contexts in a kubeconfig and whether each can be used. Nothing is stored."""
    return service.inspect_kubeconfig(body.kubeconfig.get_secret_value())


@router.post("/import", response_model=ClusterImported, status_code=202)
def import_cluster(
    body: ClusterImport,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> ClusterImported:
    cluster, operation = service.import_cluster(
        principal,
        name=body.name,
        kubeconfig_text=body.kubeconfig.get_secret_value(),
        context=body.context,
        server_override=body.server_override,
        tls_server_name=body.tls_server_name,
        description=body.description,
    )
    return ClusterImported(cluster_id=cluster.id, operation=OperationDetail.model_validate(operation))


@router.put("/{cluster_id}/connection", response_model=OperationDetail, status_code=202)
def update_connection(
    cluster_id: uuid.UUID,
    body: ConnectionSettings,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> OperationDetail:
    """Change how the platform reaches the API server, then re-verify the connection."""
    return OperationDetail.model_validate(
        service.update_connection(
            principal, cluster_id, server_override=body.server_override, tls_server_name=body.tls_server_name
        )
    )


@router.post("/{cluster_id}/connect", response_model=OperationDetail, status_code=202)
def reconnect(
    cluster_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> OperationDetail:
    return OperationDetail.model_validate(service.connect(principal, cluster_id))


@router.post("/{cluster_id}/connection/recovery/review")
def review_connection_recovery(
    cluster_id: uuid.UUID,
    body: connection_recovery.Candidate,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> dict[str, Any]:
    return connection_recovery.review(service, principal, cluster_id, body)


@router.post("/{cluster_id}/connection/recovery/apply")
def apply_connection_recovery(
    cluster_id: uuid.UUID,
    body: connection_recovery.Apply,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> dict[str, Any]:
    return connection_recovery.apply(service, principal, cluster_id, body)


@router.post("/{cluster_id}/unregister", status_code=204, response_class=Response)
def unregister(
    cluster_id: uuid.UUID,
    confirm: str | None = Query(default=None, description="Must equal the cluster name"),
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> Response:
    """Forget an imported cluster and its stored kubeconfig. The cluster itself is not changed."""
    service.unregister(principal, cluster_id, confirm=confirm)
    return Response(status_code=204)


@router.post("/{cluster_id}/addons/metrics-server", response_model=OperationDetail, status_code=202)
def install_metrics_server(
    cluster_id: uuid.UUID,
    body: MetricsServerInstall,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> OperationDetail:
    return OperationDetail.model_validate(
        service.install_metrics_server(principal, cluster_id, kubelet_insecure_tls=body.kubelet_insecure_tls)
    )


# ---------------------------------------------------------------------------- live reads


@router.get("/{cluster_id}/health")
def health(
    cluster_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> dict[str, Any]:
    return service.health(principal, cluster_id)


@router.get("/{cluster_id}/nodes")
def nodes(
    cluster_id: uuid.UUID,
    response: Response,
    include_coverage: bool = False,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> Any:
    return inventory_response(response, service.nodes(principal, cluster_id, include_coverage=True), include_coverage)


@router.get("/{cluster_id}/nodes/{node_name}")
def node(
    cluster_id: uuid.UUID,
    response: Response,
    node_name: str = Path(pattern=r"^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$", max_length=253),
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return service.node(principal, cluster_id, node_name)


class LabelsUpdate(BaseModel):
    set: dict[str, str] = Field(default_factory=dict)
    remove: list[str] = Field(default_factory=list)


class TaintsUpdate(BaseModel):
    taints: list[TaintIn] = Field(max_length=50)


@router.post("/{cluster_id}/nodes/{node_name}/cordon")
def cordon_node(
    cluster_id: uuid.UUID,
    node_name: str,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> dict[str, Any]:
    """Mark the node unschedulable (running pods stay)."""
    return service.cordon(principal, cluster_id, node_name, cordon=True)


@router.post("/{cluster_id}/nodes/{node_name}/uncordon")
def uncordon_node(
    cluster_id: uuid.UUID,
    node_name: str,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> dict[str, Any]:
    return service.cordon(principal, cluster_id, node_name, cordon=False)


@router.patch("/{cluster_id}/nodes/{node_name}/labels")
def update_node_labels(
    cluster_id: uuid.UUID,
    node_name: str,
    body: LabelsUpdate,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> dict[str, str]:
    """Set and remove labels. Labels maintained by Kubernetes (hostname, os, arch, topology) are protected."""
    return service.update_labels(principal, cluster_id, node_name, set_labels=body.set, remove=body.remove)


@router.put("/{cluster_id}/nodes/{node_name}/taints")
def replace_node_taints(
    cluster_id: uuid.UUID,
    node_name: str,
    body: TaintsUpdate,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> list[Any]:
    """Replace the taints of the node (taints managed by Kubernetes itself are kept)."""
    return service.replace_taints(principal, cluster_id, node_name, body.taints)


@router.post("/{cluster_id}/nodes/{node_name}/drain", response_model=OperationDetail, status_code=202)
def drain_node(
    cluster_id: uuid.UUID,
    node_name: str,
    body: DrainOptions,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> OperationDetail:
    """Cordon the node and evict its pods, respecting PodDisruptionBudgets (`cluster.node.drain`)."""
    return OperationDetail.model_validate(service.drain(principal, cluster_id, node_name, body.model_dump()))


@router.get("/{cluster_id}/nodes/{node_name}/logs", response_class=PlainTextResponse)
def node_logs(
    cluster_id: uuid.UUID,
    node_name: str,
    unit: str = Query(default="kubelet", pattern="^(kubelet|containerd)$"),
    lines: int = Query(default=300, ge=10, le=5000),
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> PlainTextResponse:
    """kubelet or containerd logs from the journal of the node (platform-installed clusters)."""
    return PlainTextResponse(service.node_logs(principal, cluster_id, node_name, unit=unit, lines=lines))


@router.get("/{cluster_id}/namespaces")
def namespaces(
    cluster_id: uuid.UUID,
    response: Response,
    include_coverage: bool = False,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> Any:
    return inventory_response(
        response, service.namespaces(principal, cluster_id, include_coverage=True), include_coverage
    )


@router.get("/{cluster_id}/security/pod-security")
def pod_security(
    cluster_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> dict[str, Any]:
    """Show explicit Pod Security Admission namespace labels."""
    return service.pod_security(principal, cluster_id)


@router.get("/{cluster_id}/security/report")
def security_report(
    cluster_id: uuid.UUID,
    response: Response,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> SecurityReport:
    """Review the selected cluster's declared security configuration."""
    response.headers["Cache-Control"] = "no-store"
    return service.security_report(principal, cluster_id)


@router.get("/{cluster_id}/pods")
def pods(
    cluster_id: uuid.UUID,
    response: Response,
    namespace: str | None = Query(default=None, pattern=r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$", max_length=63),
    node: str | None = Query(default=None, pattern=r"^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$", max_length=253),
    problems: bool = False,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return service.pods(principal, cluster_id, namespace=namespace, node=node, problems_only=problems)


@router.get("/{cluster_id}/events")
def events(
    cluster_id: uuid.UUID,
    response: Response,
    namespace: str | None = Query(default=None, pattern=r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$", max_length=63),
    warnings: bool = False,
    include_coverage: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> Any:
    result = service.events(
        principal, cluster_id, namespace=namespace, warnings_only=warnings, limit=limit, include_coverage=True
    )
    return inventory_response(response, result, include_coverage)


@router.get("/{cluster_id}/topology")
def topology(
    cluster_id: uuid.UUID,
    response: Response,
    principal: Principal = Depends(get_principal),
    service: KubernetesService = Depends(get_kubernetes_service),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return service.topology(principal, cluster_id)

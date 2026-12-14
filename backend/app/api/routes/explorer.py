"""Generic API-resource explorer: bounded catalog, metadata reads, audited reveal, reviewed changes.

Every path component is validated against discovered data; there is no URL or subresource proxy.
"""

import uuid

from fastapi import APIRouter, Depends, Query, Response

from app.api.auth import get_principal
from app.api.deps import get_kubernetes_service
from app.core.principal import Principal
from app.modules.kubernetes.explorer import (
    GROUP,
    NAMESPACE,
    OBJECT_NAME,
    PAGE_MAX,
    RESOURCE,
    VERSION,
    ExecuteInput,
    Explorer,
    Identity,
    ReviewInput,
    Target,
)
from app.modules.kubernetes.service import KubernetesService

router = APIRouter(prefix="/clusters/{cluster_id}/explorer", tags=["explorer"])


def explorer_service(kubernetes: KubernetesService = Depends(get_kubernetes_service)) -> Explorer:
    return Explorer(kubernetes)


def no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


@router.get("/catalog")
def catalog(
    cluster_id: uuid.UUID,
    response: Response,
    refresh: bool = False,
    principal: Principal = Depends(get_principal),
    service: Explorer = Depends(explorer_service),
):
    no_store(response)
    return service.catalog(principal, cluster_id, refresh)


@router.get("/resources")
def resources(
    cluster_id: uuid.UUID,
    response: Response,
    version: str = Query(pattern=VERSION),
    resource: str = Query(pattern=RESOURCE, max_length=63),
    group: str = Query(default="", pattern=GROUP, max_length=253),
    namespace: str | None = Query(default=None, pattern=NAMESPACE, max_length=63),
    limit: int = Query(default=100, ge=1, le=PAGE_MAX),
    continue_token: str | None = Query(default=None, max_length=12000),
    principal: Principal = Depends(get_principal),
    service: Explorer = Depends(explorer_service),
):
    no_store(response)
    ident = Identity(group=group, version=version, resource=resource)
    return service.listing(principal, cluster_id, ident, namespace, limit, continue_token)


@router.get("/resource")
def resource_detail(
    cluster_id: uuid.UUID,
    response: Response,
    version: str = Query(pattern=VERSION),
    resource: str = Query(pattern=RESOURCE, max_length=63),
    name: str = Query(pattern=OBJECT_NAME, max_length=253),
    group: str = Query(default="", pattern=GROUP, max_length=253),
    namespace: str | None = Query(default=None, pattern=NAMESPACE, max_length=63),
    expected_uid: str | None = Query(default=None, max_length=128),
    principal: Principal = Depends(get_principal),
    service: Explorer = Depends(explorer_service),
):
    no_store(response)
    target = Target(
        group=group, version=version, resource=resource, namespace=namespace, name=name, expected_uid=expected_uid
    )
    return service.detail(principal, cluster_id, target)


@router.post("/reveal")
def reveal(
    cluster_id: uuid.UUID,
    body: Target,
    response: Response,
    principal: Principal = Depends(get_principal),
    service: Explorer = Depends(explorer_service),
):
    no_store(response)
    return service.reveal(principal, cluster_id, body)


@router.post("/schema")
def schema(
    cluster_id: uuid.UUID,
    body: Identity,
    response: Response,
    principal: Principal = Depends(get_principal),
    service: Explorer = Depends(explorer_service),
):
    no_store(response)
    return service.schema(principal, cluster_id, body)


@router.post("/reviews")
def review(
    cluster_id: uuid.UUID,
    body: ReviewInput,
    response: Response,
    principal: Principal = Depends(get_principal),
    service: Explorer = Depends(explorer_service),
):
    no_store(response)
    return service.review(principal, cluster_id, body)


@router.post("/execute")
def execute(
    cluster_id: uuid.UUID,
    body: ExecuteInput,
    response: Response,
    principal: Principal = Depends(get_principal),
    service: Explorer = Depends(explorer_service),
):
    no_store(response)
    return service.execute(principal, cluster_id, body)

"""Workload management: resources, actions, YAML apply, logs and terminals."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import uuid
from collections.abc import Iterator
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field, SecretStr, StringConstraints
from starlette.concurrency import run_in_threadpool

from app.api.auth import get_principal
from app.api.deps import get_workload_service
from app.core.config import get_settings
from app.core.errors import ConfirmationRequiredError, PlatformError, ValidationFailedError
from app.core.principal import Principal
from app.core.secrets import get_secret_store
from app.db.session import get_session_factory
from app.modules.auditing import service as audit
from app.modules.kubernetes.service import connection_target
from app.modules.organizations.policy import require
from app.modules.organizations.scope import scope_session
from app.modules.workloads import terminal
from app.modules.workloads.service import WorkloadService

router = APIRouter(prefix="/clusters/{cluster_id}", tags=["workloads"])

NS = r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$"


class ExpectedTarget(BaseModel):
    uid: str = Field(min_length=1, max_length=128)
    resource_version: str = Field(min_length=1, max_length=128)


class GuardedBody(BaseModel):
    expected_target: ExpectedTarget | None = None


class ScaleBody(GuardedBody):
    replicas: int = Field(ge=0, le=1000)


class ScalingPolicyBody(GuardedBody):
    related_target: ExpectedTarget | None = None
    minimum: int = Field(ge=1, le=1000)
    maximum: int = Field(ge=1, le=1000)
    metric: str = Field(pattern=r"^(cpu|memory)$")
    target_utilization: int = Field(ge=1, le=100)
    scale_down_stabilization_seconds: int = Field(default=300, ge=0, le=3600)


class ScalingPolicyDeleteBody(GuardedBody):
    confirm: str = Field(default="", max_length=253)
    related_target: ExpectedTarget | None = None


class RollbackBody(GuardedBody):
    revision: int = Field(ge=1)


class SuspendBody(GuardedBody):
    suspend: bool


SECRET_KEY = r"^[-._a-zA-Z0-9]{1,253}$"


class SecretKeyChoices(BaseModel):
    """Explicit choices for an existing Secret's keys whose values the browser never holds."""

    keep: list[Annotated[str, StringConstraints(pattern=SECRET_KEY)]] = Field(default_factory=list, max_length=1000)
    remove: list[Annotated[str, StringConstraints(pattern=SECRET_KEY)]] = Field(default_factory=list, max_length=1000)


class ApplyBody(BaseModel):
    manifest: SecretStr = Field(max_length=2_000_000)
    namespace: str = Field(default="default", pattern=NS)
    dry_run: bool = True
    review_id: uuid.UUID | None = None
    confirm: str = Field(default="", max_length=32)
    force_conflicts: bool = False
    force_confirmation: str = Field(default="", max_length=32)
    expected_target: ExpectedTarget | None = None
    secret_keys: SecretKeyChoices | None = None
    edit_mode: Literal["apply", "replace"] = "apply"


def guard_action(
    service: WorkloadService,
    kind: str,
    namespace: str,
    name: str,
    expected: ExpectedTarget | None,
    *,
    capability: str | None = None,
    related: tuple[str, dict[str, Any] | None] | None = None,
) -> None:
    from app.modules.workloads.kinds import get_kind
    from app.modules.workloads.preconditions import require_expected

    selected = get_kind(kind)
    if capability and not getattr(selected, capability):
        raise ValidationFailedError(f"This resource does not support {capability}")
    service.action_guard = (
        selected.item(namespace, name),
        require_expected(expected.model_dump() if expected else None),
        related,
    )


def policy_path(namespace: str, name: str) -> str:
    import hashlib

    suffix = hashlib.sha256(f"{namespace}/{name}".encode()).hexdigest()[:8]
    hpa_name = f"kplatform-{name[:50].rstrip('-')}-{suffix}"
    return f"/apis/autoscaling/v2/namespaces/{namespace}/horizontalpodautoscalers/{hpa_name}"


@router.get("/resources/{kind}")
def list_resources(
    cluster_id: uuid.UUID,
    kind: str,
    namespace: str | None = Query(default=None, pattern=NS),
    principal: Principal = Depends(get_principal),
    service: WorkloadService = Depends(get_workload_service),
) -> dict[str, Any]:
    return service.list_resources(principal, cluster_id, kind, namespace)


@router.get("/resources/{kind}/{namespace}/{name}")
def get_resource(
    cluster_id: uuid.UUID,
    kind: str,
    namespace: str,
    name: str,
    principal: Principal = Depends(get_principal),
    service: WorkloadService = Depends(get_workload_service),
) -> dict[str, Any]:
    """Summary, object (Secret values redacted), edit-ready YAML, events and kind-specific detail."""
    return service.get(principal, cluster_id, kind, namespace, name)


@router.delete("/resources/{kind}/{namespace}/{name}", status_code=204, response_class=Response)
def delete_resource(
    cluster_id: uuid.UUID,
    kind: str,
    namespace: str,
    name: str,
    confirm: str | None = Query(default=None, description="Must equal the resource name"),
    expected_uid: str | None = Query(default=None, max_length=128),
    expected_resource_version: str | None = Query(default=None, max_length=128),
    principal: Principal = Depends(get_principal),
    service: WorkloadService = Depends(get_workload_service),
) -> Response:
    expected = (
        ExpectedTarget(uid=expected_uid, resource_version=expected_resource_version)
        if expected_uid and expected_resource_version
        else None
    )
    guard_action(service, kind, namespace, name, expected, capability="deletable")
    service.delete(principal, cluster_id, kind, namespace, name, confirm=confirm)
    return Response(status_code=204)


@router.post("/resources/{kind}/{namespace}/{name}/scale")
def scale(
    cluster_id: uuid.UUID,
    kind: str,
    namespace: str,
    name: str,
    body: ScaleBody,
    principal: Principal = Depends(get_principal),
    service: WorkloadService = Depends(get_workload_service),
) -> dict[str, Any]:
    guard_action(service, kind, namespace, name, body.expected_target, capability="scalable")
    return service.scale(principal, cluster_id, kind, namespace, name, body.replicas)


@router.put("/deployments/{namespace}/{name}/scaling-policy")
def set_scaling_policy(
    cluster_id: uuid.UUID,
    namespace: str,
    name: str,
    body: ScalingPolicyBody,
    principal: Principal = Depends(get_principal),
    service: WorkloadService = Depends(get_workload_service),
) -> dict[str, Any]:
    from app.modules.workloads.preconditions import require_expected

    related = require_expected(body.related_target.model_dump()) if body.related_target else None
    guard_action(
        service, "deployments", namespace, name, body.expected_target, related=(policy_path(namespace, name), related)
    )
    return service.set_scaling_policy(
        principal,
        cluster_id,
        namespace,
        name,
        minimum=body.minimum,
        maximum=body.maximum,
        metric=body.metric,
        target=body.target_utilization,
        scale_down_stabilization=body.scale_down_stabilization_seconds,
    )


@router.delete("/deployments/{namespace}/{name}/scaling-policy")
def delete_scaling_policy(
    cluster_id: uuid.UUID,
    namespace: str,
    name: str,
    body: ScalingPolicyDeleteBody,
    principal: Principal = Depends(get_principal),
    service: WorkloadService = Depends(get_workload_service),
) -> dict[str, Any]:
    from app.modules.workloads.preconditions import require_expected

    if body.confirm != name:
        raise ConfirmationRequiredError("Repeat the Deployment name to remove its scaling policy")
    related = require_expected(body.related_target.model_dump() if body.related_target else None)
    guard_action(
        service, "deployments", namespace, name, body.expected_target, related=(policy_path(namespace, name), related)
    )
    return service.delete_scaling_policy(principal, cluster_id, namespace, name)


@router.post("/resources/{kind}/{namespace}/{name}/restart")
def restart(
    cluster_id: uuid.UUID,
    kind: str,
    namespace: str,
    name: str,
    body: GuardedBody,
    principal: Principal = Depends(get_principal),
    service: WorkloadService = Depends(get_workload_service),
) -> dict[str, Any]:
    guard_action(service, kind, namespace, name, body.expected_target, capability="restartable")
    return service.restart(principal, cluster_id, kind, namespace, name)


@router.post("/deployments/{namespace}/{name}/rollback")
def rollback(
    cluster_id: uuid.UUID,
    namespace: str,
    name: str,
    body: RollbackBody,
    principal: Principal = Depends(get_principal),
    service: WorkloadService = Depends(get_workload_service),
) -> dict[str, Any]:
    guard_action(service, "deployments", namespace, name, body.expected_target)
    return service.rollback(principal, cluster_id, namespace, name, body.revision)


@router.post("/cronjobs/{namespace}/{name}/trigger")
def trigger_cronjob(
    cluster_id: uuid.UUID,
    namespace: str,
    name: str,
    body: GuardedBody,
    principal: Principal = Depends(get_principal),
    service: WorkloadService = Depends(get_workload_service),
) -> dict[str, Any]:
    guard_action(service, "cronjobs", namespace, name, body.expected_target)
    return service.cronjob_trigger(principal, cluster_id, namespace, name)


@router.post("/cronjobs/{namespace}/{name}/suspend")
def suspend_cronjob(
    cluster_id: uuid.UUID,
    namespace: str,
    name: str,
    body: SuspendBody,
    principal: Principal = Depends(get_principal),
    service: WorkloadService = Depends(get_workload_service),
) -> dict[str, Any]:
    guard_action(service, "cronjobs", namespace, name, body.expected_target)
    return service.cronjob_suspend(principal, cluster_id, namespace, name, body.suspend)


@router.post("/apply")
def apply_manifest(
    cluster_id: uuid.UUID,
    body: ApplyBody,
    principal: Principal = Depends(get_principal),
    service: WorkloadService = Depends(get_workload_service),
) -> dict[str, Any]:
    """Issue an expiring server-bound review, or execute its exact confirmed intent once."""
    return service.apply(
        principal,
        cluster_id,
        body.manifest.get_secret_value(),
        namespace=body.namespace,
        dry_run=body.dry_run,
        review_id=body.review_id,
        confirm=body.confirm,
        force_conflicts=body.force_conflicts,
        force_confirmation=body.force_confirmation,
        expected_target=body.expected_target.model_dump() if body.expected_target else None,
        secret_keys={"keep": sorted(set(body.secret_keys.keep)), "remove": sorted(set(body.secret_keys.remove))}
        if body.secret_keys
        else None,
        edit_mode=body.edit_mode,
    )


@router.post("/secrets/{namespace}/{name}/reveal")
def reveal_secret(
    cluster_id: uuid.UUID,
    namespace: str,
    name: str,
    principal: Principal = Depends(get_principal),
    service: WorkloadService = Depends(get_workload_service),
) -> dict[str, Any]:
    """Decode a Secret's values. Every reveal is recorded in the audit log."""
    return service.reveal_secret(principal, cluster_id, namespace, name)


@router.get("/pods/{namespace}/{name}/logs", response_class=PlainTextResponse)
def pod_logs(
    cluster_id: uuid.UUID,
    namespace: str,
    name: str,
    container: str | None = None,
    tail: int = Query(default=500, ge=1, le=10000),
    previous: bool = False,
    timestamps: bool = False,
    principal: Principal = Depends(get_principal),
    service: WorkloadService = Depends(get_workload_service),
) -> PlainTextResponse:
    text = service.logs(
        principal, cluster_id, namespace, name, container=container, tail=tail, previous=previous, timestamps=timestamps
    )
    return PlainTextResponse(text)


@router.get("/pods/{namespace}/{name}/logs/stream", response_class=StreamingResponse)
def stream_pod_logs(
    cluster_id: uuid.UUID,
    namespace: str,
    name: str,
    container: str | None = None,
    tail: int = Query(default=200, ge=0, le=5000),
    principal: Principal = Depends(get_principal),
    service: WorkloadService = Depends(get_workload_service),
) -> StreamingResponse:
    """Follow logs (Server-Sent Events: `line` events, then `end`). Sessions are capped at 15 minutes."""
    lines = service.follow_logs(principal, cluster_id, namespace, name, container=container, tail=tail)

    def events() -> Iterator[str]:
        try:
            for line in lines:
                yield f"event: line\ndata: {json.dumps(line)}\n\n"
        except PlatformError as exc:
            yield f"event: error\ndata: {json.dumps(exc.message)}\n\n"
        yield "event: end\ndata: {}\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------------------- terminal (WebSocket)


def _origin_allowed(websocket: WebSocket) -> bool:
    """Reject cross-site WebSocket hijacking: the Origin must be this host or an allowed origin."""
    origin = websocket.headers.get("origin")
    if origin is None:
        return True  # non-browser clients
    if origin in get_settings().cors_origins:
        return True
    host = websocket.headers.get("host", "")
    return urlsplit(origin).netloc == host


@router.websocket("/pods/{namespace}/{name}/exec")
async def pod_terminal(
    websocket: WebSocket, cluster_id: uuid.UUID, namespace: str, name: str, container: str | None = None
) -> None:
    import re

    if not _origin_allowed(websocket):
        await websocket.close(code=4403, reason="origin not allowed")
        return
    valid = re.compile(NS)
    if (
        not valid.match(namespace)
        or not re.match(r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$", name)
        or (container and not valid.match(container))
    ):
        await websocket.close(code=4400, reason="invalid pod reference")
        return
    from app.modules.kubernetes.reserved import is_reserved

    if is_reserved(namespace):
        await websocket.close(code=4403, reason="use Command Center session attachment")
        return
    principal = await run_in_threadpool(get_principal, websocket)

    def prepare() -> tuple[Any, Any]:
        from app.modules.kubernetes.service import KubernetesService

        with get_session_factory()() as session:
            scope_session(session, principal)
            kubernetes = KubernetesService(session, get_secret_store(), None)  # type: ignore[arg-type]
            cluster = kubernetes.cluster(principal, cluster_id)
            target = connection_target(session, get_secret_store(), cluster)
            audit.record(
                session,
                principal=principal,
                action="pod.exec",
                resource_type="kubernetes.pod",
                resource_id=f"{cluster.id}/{namespace}/{name}",
                resource_name=f"{cluster.name}:{namespace}/{name}",
                details={"cluster": cluster.name, "namespace": namespace, "container": container, "event": "start"},
            )
            session.commit()
            return cluster, target

    try:
        cluster, target = await run_in_threadpool(prepare)
    except PlatformError as exc:
        await websocket.close(code=4404, reason=exc.message[:120])
        return

    await websocket.accept()
    started = time.monotonic()
    outcome = "closed"
    try:
        bridge = asyncio.create_task(terminal.bridge(websocket, target, namespace, name, container))
        try:
            while not bridge.done():
                done, _ = await asyncio.wait({bridge}, timeout=10)
                if done:
                    break
                current = await run_in_threadpool(websocket.app.state.authenticator.authenticate, websocket)
                require(current, "terminal.exec")
            outcome = await bridge
        finally:
            if not bridge.done():
                bridge.cancel()
            await asyncio.gather(bridge, return_exceptions=True)
    except PlatformError:
        outcome = "access revoked"
        await websocket.close(code=4403, reason="session or permission changed")
    except WebSocketDisconnect:
        outcome = "browser disconnected"
    finally:

        def record_end() -> None:
            with get_session_factory()() as session:
                audit.record(
                    session,
                    principal=principal,
                    action="pod.exec.end",
                    resource_type="kubernetes.pod",
                    resource_id=f"{cluster.id}/{namespace}/{name}",
                    resource_name=f"{cluster.name}:{namespace}/{name}",
                    details={"container": container, "outcome": outcome, "seconds": round(time.monotonic() - started)},
                )
                session.commit()

        await run_in_threadpool(record_end)
        with contextlib.suppress(RuntimeError):
            await websocket.close()

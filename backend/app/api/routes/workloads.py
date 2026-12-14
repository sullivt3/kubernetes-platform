"""Workload management: resources, actions, YAML apply, logs and terminals."""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
import time
import uuid
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field, SecretStr, StringConstraints
from starlette.concurrency import run_in_threadpool
from starlette.requests import HTTPConnection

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
# The pod terminal authenticates inside its handler, after accepting a same-origin socket, so a
# refusal reaches the browser as a close code and reason (a refused handshake is only 1006).
# It is mounted outside the router-wide authentication dependency for that reason alone.
terminal_router = APIRouter(prefix="/clusters/{cluster_id}", tags=["workloads"])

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


class TriggerBody(GuardedBody):
    run_token: str | None = Field(default=None, pattern=r"^[a-z0-9]{8,16}$")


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
    body: TriggerBody,
    principal: Principal = Depends(get_principal),
    service: WorkloadService = Depends(get_workload_service),
) -> dict[str, Any]:
    guard_action(service, "cronjobs", namespace, name, body.expected_target)
    return service.cronjob_trigger(principal, cluster_id, namespace, name, run_token=body.run_token)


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


UID = r"^[A-Za-z0-9-]{1,128}$"
FOLLOW_SECONDS = 900
FOLLOW_MAX_BYTES = 16 * 1024 * 1024
FOLLOW_MAX_LINE = 16 * 1024
FOLLOW_SESSIONS = 16
FOLLOW_SESSIONS_PER_USER = 4
RECHECK_SECONDS = 30
TERMINAL_RECHECK_SECONDS = 10
_follow_lock = threading.Lock()
_follow_open: dict[str, tuple[str, float]] = {}  # slot id -> (user, expiry)


def acquire_follow(principal: Principal) -> str | None:
    """Bound concurrent follow sessions overall and per user (each holds an upstream stream).

    Slots expire after the longest possible session, so a response that never started
    cannot hold one forever."""
    user = str(principal.user_id or principal.subject)
    now = time.monotonic()
    with _follow_lock:
        for slot, (_, expiry) in list(_follow_open.items()):
            if expiry < now:
                del _follow_open[slot]
        mine = sum(1 for owner, _ in _follow_open.values() if owner == user)
        if len(_follow_open) >= FOLLOW_SESSIONS or mine >= FOLLOW_SESSIONS_PER_USER:
            return None
        slot = uuid.uuid4().hex
        _follow_open[slot] = (user, now + FOLLOW_SECONDS + 60)
        return slot


def release_follow(slot: str) -> None:
    with _follow_lock:
        _follow_open.pop(slot, None)


def still_allowed(connection: HTTPConnection, permission: str, cluster_id: uuid.UUID) -> bool:
    """Re-check a long-lived session: the login, the permission and access to the cluster."""
    from app.modules.kubernetes.service import KubernetesService

    try:
        current = connection.app.state.authenticator.authenticate(connection)
        require(current, permission)
        with get_session_factory()() as session:
            scope_session(session, current)
            KubernetesService(session, get_secret_store(), None).cluster(current, cluster_id)  # type: ignore[arg-type]
        return True
    except PlatformError:
        return False


def sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


SSE_HEADERS = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}


@router.get("/pods/{namespace}/{name}/logs", response_class=PlainTextResponse)
def pod_logs(
    cluster_id: uuid.UUID,
    namespace: str,
    name: str,
    container: str | None = None,
    tail: int = Query(default=500, ge=1, le=10000),
    previous: bool = False,
    timestamps: bool = False,
    uid: str | None = Query(default=None, pattern=UID),
    principal: Principal = Depends(get_principal),
    service: WorkloadService = Depends(get_workload_service),
) -> PlainTextResponse:
    """A bounded log snapshot of exactly the chosen container (never a default one)."""
    result = service.logs(
        principal,
        cluster_id,
        namespace,
        name,
        container=container,
        tail=tail,
        previous=previous,
        timestamps=timestamps,
        uid=uid,
    )
    return PlainTextResponse(
        result["text"],
        headers={
            "Cache-Control": "no-store",
            "X-Log-Container": result["container"],
            "X-Log-Truncated": "true" if result["truncated"] else "false",
        },
    )


@router.get("/pods/{namespace}/{name}/logs/stream", response_class=StreamingResponse)
def stream_pod_logs(
    request: Request,
    cluster_id: uuid.UUID,
    namespace: str,
    name: str,
    container: str | None = None,
    tail: int = Query(default=200, ge=0, le=5000),
    timestamps: bool = True,
    uid: str | None = Query(default=None, pattern=UID),
    principal: Principal = Depends(get_principal),
    service: WorkloadService = Depends(get_workload_service),
) -> StreamingResponse:
    """Follow one container's log as Server-Sent Events: ``open``, ``line``..., optional
    ``error``, then ``end`` with its reason. Bounded to 15 minutes, 16 MiB and 16 KiB
    per line; a disconnect closes the upstream stream, and the login, permission and
    cluster access are re-checked every 30 seconds while lines flow."""

    def refused(message: str, state: str) -> StreamingResponse:
        body = iter([sse("error", {"message": message, "log_state": state}), sse("end", {"reason": state})])
        return StreamingResponse(body, media_type="text/event-stream", headers=SSE_HEADERS)

    slot = acquire_follow(principal)
    if slot is None:
        return refused("Too many log streams are open; stop another one first", "limit")
    try:
        lines, chosen = service.follow_logs(
            principal, cluster_id, namespace, name, container=container, tail=tail, timestamps=timestamps, uid=uid
        )
    except PlatformError as exc:
        release_follow(slot)
        return refused(exc.message, str((exc.details or {}).get("log_state") or exc.code))

    async def events() -> Any:
        iterator = iter(lines)
        started = last_check = time.monotonic()
        sent = 0
        reason = "ended"
        try:
            yield sse("open", {"container": chosen["name"], "pod_uid": chosen["pod_uid"]})
            while True:
                line = await run_in_threadpool(next, iterator, None)
                if line is None:
                    reason = "time" if getattr(lines, "ended_by_time", False) else "ended"
                    break
                now = time.monotonic()
                if now - started > FOLLOW_SECONDS:
                    reason = "time"
                    break
                if now - last_check > RECHECK_SECONDS:
                    last_check = now
                    if not await run_in_threadpool(still_allowed, request, "clusters.read", cluster_id):
                        reason = "access"
                        break
                if len(line) > FOLLOW_MAX_LINE:
                    line = line[:FOLLOW_MAX_LINE] + " … [line truncated]"
                sent += len(line) + 1
                if sent > FOLLOW_MAX_BYTES:
                    reason = "limit"
                    break
                yield sse("line", line)
            yield sse("end", {"reason": reason})
        except PlatformError as exc:
            yield sse("error", {"message": exc.message, "log_state": "unavailable"})
            yield sse("end", {"reason": "error"})
        finally:
            close = getattr(lines, "close", None)
            if close:
                with contextlib.suppress(Exception):
                    close()
            release_follow(slot)

    return StreamingResponse(events(), media_type="text/event-stream", headers=SSE_HEADERS)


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


EXEC_CLOSE = {
    "not_found": 4404,
    "not_found_in_cluster": 4404,
    "conflict": 4409,
    "invalid_state": 4409,
    "permission_denied": 4403,
}


@terminal_router.websocket("/pods/{namespace}/{name}/exec")
async def pod_terminal(
    websocket: WebSocket,
    cluster_id: uuid.UUID,
    namespace: str,
    name: str,
    container: str | None = None,
    uid: str | None = None,
) -> None:
    """A shell in one running regular container of the exact Pod the user opened.

    A foreign origin is refused at the handshake. A same-origin socket is accepted first and
    every other refusal then closes it with a code and reason, because a browser cannot read
    why a handshake was refused (it only sees 1006). Input, reserved runtimes, login,
    ``terminal.exec``, the Pod (and UID when given) and the container are checked before any
    Kubernetes exec starts; the container is resolved from the Pod's status, never defaulted
    by Kubernetes. While open, the login, permission and cluster access are re-checked every
    10 seconds; the session ends at one hour."""
    import re

    from starlette.exceptions import WebSocketException

    if not _origin_allowed(websocket):
        await websocket.close(code=4403, reason="origin not allowed")
        return
    await websocket.accept()
    valid = re.compile(NS)
    if (
        not valid.match(namespace)
        or not re.match(r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$", name)
        or (container and not valid.match(container))
        or (uid and not re.match(UID, uid))
    ):
        await websocket.close(code=4400, reason="invalid pod reference")
        return
    from app.modules.kubernetes.reserved import is_reserved

    if is_reserved(namespace):
        await websocket.close(code=4403, reason="use Command Center session attachment")
        return
    try:
        principal = await run_in_threadpool(get_principal, websocket)
    except WebSocketException as exc:
        await websocket.close(code=exc.code, reason=(exc.reason or "")[:120])
        return

    def prepare() -> tuple[Any, Any, str]:
        from app.modules.kubernetes.service import KubernetesService

        with get_session_factory()() as session:
            scope_session(session, principal)
            kubernetes = KubernetesService(session, get_secret_store(), None)  # type: ignore[arg-type]
            cluster = kubernetes.cluster(principal, cluster_id)
            target = connection_target(session, get_secret_store(), cluster)
            details = {"cluster": cluster.name, "namespace": namespace, "container": container}
            try:
                _, api = kubernetes.api(principal, cluster_id)
                chosen = WorkloadService(kubernetes)._log_target(
                    api, namespace, name, container, uid, previous=False, exec_target=True
                )
            except PlatformError as exc:
                audit.record(
                    session,
                    principal=principal,
                    action="pod.exec.refused",
                    resource_type="kubernetes.pod",
                    resource_id=f"{cluster.id}/{namespace}/{name}",
                    resource_name=f"{cluster.name}:{namespace}/{name}",
                    details={**details, "reason": (exc.details or {}).get("log_state") or exc.code},
                )
                session.commit()
                raise
            audit.record(
                session,
                principal=principal,
                action="pod.exec",
                resource_type="kubernetes.pod",
                resource_id=f"{cluster.id}/{namespace}/{name}",
                resource_name=f"{cluster.name}:{namespace}/{name}",
                details={**details, "container": chosen["name"], "pod_uid": chosen["pod_uid"], "event": "start"},
            )
            session.commit()
            return cluster, target, chosen["name"]

    try:
        cluster, target, container = await run_in_threadpool(prepare)
    except PlatformError as exc:
        await websocket.close(code=EXEC_CLOSE.get(exc.code, 4422), reason=exc.message[:120])
        return

    started = time.monotonic()
    outcome = "closed"
    try:
        bridge = asyncio.create_task(terminal.bridge(websocket, target, namespace, name, container))
        try:
            while not bridge.done():
                done, _ = await asyncio.wait({bridge}, timeout=TERMINAL_RECHECK_SECONDS)
                if done:
                    break
                if not await run_in_threadpool(still_allowed, websocket, "terminal.exec", cluster_id):
                    raise PlatformError("access changed")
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
        # The browser may already have gone; closing then is a no-op, not an error.
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await websocket.close()

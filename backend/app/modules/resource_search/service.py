"""Read-only search; remote workers never receive ORM sessions or model objects."""

from __future__ import annotations

import threading
import time
import uuid
from collections import deque
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, PermissionDeniedError
from app.core.principal import Principal
from app.core.secrets import SecretStore
from app.modules.cluster_lifecycle.models import Cluster, ClusterLifecycleState, ClusterMachine
from app.modules.infrastructure.models import Machine
from app.modules.kubernetes import client as kc
from app.modules.kubernetes.reserved import is_reserved, protected_object
from app.modules.kubernetes.service import api_for
from app.modules.organizations.policy import require

Kind = Literal["cluster", "machine", "node", "pod", "deployment", "namespace", "service"]
KINDS: tuple[Kind, ...] = ("cluster", "machine", "node", "pod", "deployment", "namespace", "service")
PATHS = {
    "node": "/api/v1/nodes",
    "pod": "/api/v1/pods",
    "deployment": "/apis/apps/v1/deployments",
    "namespace": "/api/v1/namespaces",
    "service": "/api/v1/services",
}
DEADLINE_SECONDS = 6.0
MAX_CLUSTERS = 8
MAX_SCAN = 500
MAX_DATABASE_MATCHES = 200
MAX_IN_FLIGHT = 4
# Nonblocking admission prevents an unbounded executor queue across HTTP requests.
_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="resource-search")
_SLOTS = threading.BoundedSemaphore(8)


class Hit(BaseModel):
    kind: Kind
    name: str
    resource_id: str | None = None
    cluster_id: uuid.UUID | None = None
    cluster_name: str | None = None
    namespace: str | None = None
    status: str | None = None
    source: Literal["saved_inventory", "live_api"]
    observed_at: str


class Coverage(BaseModel):
    kind: Kind
    cluster_id: uuid.UUID | None = None
    state: Literal["complete", "truncated", "forbidden", "unavailable", "timeout", "busy", "skipped"]
    scanned: int = 0
    message: str | None = None


class Report(BaseModel):
    query: str
    scope: Literal["selected_cluster", "authorized_clusters"]
    cluster_id: uuid.UUID | None = None
    items: list[Hit]
    coverage: list[Coverage]
    partial: bool
    results_truncated: bool
    clusters_truncated: bool
    elapsed_ms: int
    limits: dict[str, int | float] = Field(
        default_factory=lambda: {
            "deadline_seconds": DEADLINE_SECONDS,
            "clusters": MAX_CLUSTERS,
            "scanned_per_source": MAX_SCAN,
            "database_matches_per_kind": MAX_DATABASE_MATCHES,
            "concurrent_per_request": MAX_IN_FLIGHT,
            "concurrent_per_process": 8,
        }
    )


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _matches(query: str, name: str, namespace: str | None, labels: Any) -> bool:
    values = [name, namespace or ""]
    if isinstance(labels, dict):
        values += [str(x) for pair in labels.items() for x in pair if isinstance(x, (str, int, float, bool))]
    return any(query in x.casefold() for x in values)


def _status(kind: Kind, obj: dict[str, Any]) -> str | None:
    status = obj.get("status") or {}
    if not isinstance(status, dict):
        return None
    if kind == "node":
        ready = next(
            (c.get("status") for c in status.get("conditions", []) if isinstance(c, dict) and c.get("type") == "Ready"),
            None,
        )
        return {"True": "Ready", "False": "NotReady", "Unknown": "Unknown"}.get(str(ready), "Unknown")
    if kind in ("pod", "namespace"):
        phase = status.get("phase")
        return (
            phase
            if phase in {"Pending", "Running", "Succeeded", "Failed", "Unknown", "Active", "Terminating"}
            else "Unknown"
        )
    if kind == "deployment":
        ready, desired = status.get("readyReplicas", 0), (obj.get("spec") or {}).get("replicas")
        return (
            f"{ready}/{desired} ready"
            if all(type(n) is int and 0 <= n <= 2**31 - 1 for n in (ready, desired))
            else None
        )
    if kind == "service":
        service_type = (obj.get("spec") or {}).get("type")
        return service_type if service_type in {"ClusterIP", "NodePort", "LoadBalancer", "ExternalName"} else None
    return None


class BudgetAPI:
    def __init__(self, api: kc.ClusterAPI, deadline: float):
        self.api, self.deadline = api, deadline

    def request(self, method: str, path: str, **kwargs: Any) -> tuple[int, bytes]:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        kwargs["timeout"] = min(2.0, remaining)
        kwargs["max_response_bytes"] = 1024 * 1024
        return self.api.request(method, path, **kwargs)

    def close(self) -> None:
        pass  # Transport is owned by the existing Kubernetes pool.


def _remote(
    api: kc.ClusterAPI, cid: uuid.UUID, cname: str, kind: Kind, query: str, namespace: str | None, deadline: float
) -> tuple[list[Hit], Coverage]:
    coverage = Coverage(kind=kind, cluster_id=cid, state="complete")
    hits = []
    try:
        path = PATHS[kind]
        if namespace and kind in ("pod", "deployment", "service"):
            base, plural = path.rsplit("/", 1)
            path = f"{base}/namespaces/{namespace}/{plural}"
        params: dict[str, Any] = {"limit": 200}
        tokens: set[str] = set()
        while True:
            doc = kc.get_json(BudgetAPI(api, deadline), path, params)
            if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
                raise ValueError("Invalid collection")
            rows = doc["items"]
            remaining = MAX_SCAN - coverage.scanned
            for obj in rows[:remaining]:
                coverage.scanned += 1
                if not isinstance(obj, dict) or protected_object(obj):
                    continue
                meta = obj.get("metadata") or {}
                name, ns = meta.get("name"), meta.get("namespace")
                if (
                    not isinstance(name, str)
                    or not name
                    or is_reserved(ns)
                    or (kind == "namespace" and is_reserved(name))
                ):
                    continue
                if namespace and kind == "namespace" and name != namespace:
                    continue
                if _matches(query, name, ns, meta.get("labels")):
                    hits.append(
                        Hit(
                            kind=kind,
                            name=name,
                            namespace=ns,
                            resource_id=meta.get("uid"),
                            cluster_id=cid,
                            cluster_name=cname,
                            status=_status(kind, obj),
                            source="live_api",
                            observed_at=_now(),
                        )
                    )
            token = (doc.get("metadata") or {}).get("continue")
            if len(rows) > remaining or (token and coverage.scanned >= MAX_SCAN):
                coverage.state = "truncated"
                break
            if not token:
                break
            if not isinstance(token, str) or token in tokens or len(tokens) >= 4:
                coverage.state = "truncated"
                break
            tokens.add(token)
            params["continue"] = token
        return hits, coverage
    except Exception as exc:
        # Never copy remote response bodies, addresses, credentials or exception text.
        http_status = getattr(exc, "http_status", None) or getattr(exc, "details", {}).get("http_status")
        coverage.state = (
            "forbidden"
            if http_status in (401, 403)
            else "timeout"
            if isinstance(exc, TimeoutError) or time.monotonic() >= deadline
            else "unavailable"
        )
        coverage.message = {
            "forbidden": "Cluster access was rejected for this source.",
            "timeout": "Search time budget exhausted.",
            "unavailable": "This inventory source could not be read.",
        }[coverage.state]
        return [], coverage


def _run(*args: Any) -> tuple[list[Hit], Coverage]:
    try:
        return _remote(*args)
    finally:
        _SLOTS.release()


def _scope(stmt: Any, model: Any, principal: Principal) -> Any:
    stmt = stmt.where(model.organization_id == principal.organization_id)
    return stmt.where(model.project_id == principal.project_id) if principal.project_id else stmt


def search(
    session: Session,
    secret_store: SecretStore,
    principal: Principal,
    *,
    query: str,
    cluster_id: uuid.UUID | None,
    kinds: list[Kind],
    namespace: str | None,
    limit: int,
) -> Report:
    require(principal, "clusters.read")
    if "machine" in kinds:
        require(principal, "infrastructure.read")
    if namespace and is_reserved(namespace):
        raise PermissionDeniedError("Interactive runtime namespaces are reserved")
    start = time.monotonic()
    deadline = start + DEADLINE_SECONDS
    query = query.strip().casefold()
    items: list[Hit] = []
    coverage: list[Coverage] = []
    clusters_truncated = False
    base = _scope(select(Cluster), Cluster, principal)
    selected = None
    if cluster_id:
        selected = session.scalar(base.where(Cluster.id == cluster_id))
        if selected is None:
            raise NotFoundError("Cluster not found")
        base = base.where(Cluster.id == cluster_id)
    if "cluster" in kinds:
        stmt = base.where(Cluster.name.icontains(query, autoescape=True)).order_by(Cluster.name, Cluster.id)
        rows = list(session.scalars(stmt.limit(MAX_DATABASE_MATCHES + 1)))
        coverage.append(
            Coverage(
                kind="cluster",
                state="truncated" if len(rows) > MAX_DATABASE_MATCHES else "complete",
                scanned=min(len(rows), MAX_DATABASE_MATCHES),
            )
        )
        items += [
            Hit(
                kind="cluster",
                name=c.name,
                resource_id=str(c.id),
                cluster_id=c.id,
                cluster_name=c.name,
                status=c.lifecycle_state.value,
                source="saved_inventory",
                observed_at=_now(),
            )
            for c in rows[:MAX_DATABASE_MATCHES]
        ]
    if "machine" in kinds:
        stmt = _scope(select(Machine), Machine, principal)
        if selected:
            stmt = stmt.join(ClusterMachine, ClusterMachine.machine_id == Machine.id).where(
                ClusterMachine.cluster_id == selected.id
            )
        stmt = stmt.where(
            or_(Machine.name.icontains(query, autoescape=True), Machine.ssh_host.icontains(query, autoescape=True))
        )
        rows_m = list(session.scalars(stmt.order_by(Machine.name, Machine.id).limit(MAX_DATABASE_MATCHES + 1)))
        coverage.append(
            Coverage(
                kind="machine",
                state="truncated" if len(rows_m) > MAX_DATABASE_MATCHES else "complete",
                scanned=min(len(rows_m), MAX_DATABASE_MATCHES),
            )
        )
        items += [
            Hit(
                kind="machine",
                name=m.name,
                resource_id=str(m.id),
                cluster_id=cluster_id,
                cluster_name=selected.name if selected else None,
                status=m.lifecycle_state.value,
                source="saved_inventory",
                observed_at=_now(),
            )
            for m in rows_m[:MAX_DATABASE_MATCHES]
        ]
    remote_kinds = [k for k in KINDS if k in kinds and k in PATHS]
    jobs: deque[tuple[Any, ...]] = deque()
    if remote_kinds:
        clusters = list(session.scalars(base.order_by(Cluster.name, Cluster.id).limit(MAX_CLUSTERS + 1)))
        clusters_truncated = len(clusters) > MAX_CLUSTERS
        connections = []
        for c in clusters[:MAX_CLUSTERS]:
            try:
                if (
                    c.lifecycle_state in (ClusterLifecycleState.DELETED, ClusterLifecycleState.DELETING)
                    or not c.access_credential_id
                ):
                    raise ValueError("No live access")
                api = api_for(session, secret_store, c)
            except Exception:
                coverage += [
                    Coverage(kind=k, cluster_id=c.id, state="skipped", message="No usable live connection.")
                    for k in remote_kinds
                ]
                continue
            connections.append((api, c.id, c.name))
        # Round robin across clusters before taking another kind from a peer.
        for kind in remote_kinds:
            for api, cid, cname in connections:
                jobs.append((api, cid, cname, kind, query, namespace, deadline))
    pending: dict[Future[tuple[list[Hit], Coverage]], tuple[Any, ...]] = {}
    while (jobs or pending) and time.monotonic() < deadline:
        while jobs and len(pending) < MAX_IN_FLIGHT:
            if not _SLOTS.acquire(blocking=False):
                break
            args = jobs.popleft()
            try:
                pending[_POOL.submit(_run, *args)] = args
            except BaseException:
                _SLOTS.release()
                raise
        if not pending:
            break
        done, _ = wait(pending, timeout=max(0, deadline - time.monotonic()), return_when=FIRST_COMPLETED)
        for future in done:
            pending.pop(future)
            found, detail = future.result()
            items += found
            coverage.append(detail)
    for future, args in pending.items():
        # Submitted work is admitted immediately, so normally running. A cancelled
        # future has not entered _run and its slot must be released here.
        if future.cancel():
            _SLOTS.release()
        coverage.append(
            Coverage(kind=args[3], cluster_id=args[1], state="timeout", message="Search time budget exhausted.")
        )
    for args in jobs:
        coverage.append(
            Coverage(
                kind=args[3],
                cluster_id=args[1],
                state="timeout" if time.monotonic() >= deadline else "busy",
                message="Search budget or worker capacity exhausted.",
            )
        )
    # Exact names precede prefixes, then substring/label matches; stable identity
    # ordering is independent of which remote source finishes first.
    items.sort(
        key=lambda h: (
            0 if h.name.casefold() == query else 1 if h.name.casefold().startswith(query) else 2,
            KINDS.index(h.kind),
            str(h.cluster_id or ""),
            h.namespace or "",
            h.name,
            h.resource_id or "",
        )
    )
    unique = {(h.kind, h.cluster_id, h.namespace, h.name, h.resource_id): h for h in items}
    items = list(unique.values())
    truncated = len(items) > limit
    coverage.sort(key=lambda c: (str(c.cluster_id or ""), KINDS.index(c.kind)))
    return Report(
        query=query,
        scope="selected_cluster" if cluster_id else "authorized_clusters",
        cluster_id=cluster_id,
        items=items[:limit],
        coverage=coverage,
        partial=truncated or clusters_truncated or any(c.state != "complete" for c in coverage),
        results_truncated=truncated,
        clusters_truncated=clusters_truncated,
        elapsed_ms=round((time.monotonic() - start) * 1000),
    )

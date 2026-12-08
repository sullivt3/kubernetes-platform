"""Cluster connectivity: import, connection settings, live reads and health observation."""

from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import (
    ConfirmationRequiredError,
    ConflictError,
    InvalidStateError,
    NotFoundError,
    PlatformError,
    ValidationFailedError,
)
from app.core.principal import Principal
from app.core.secrets import SecretStore
from app.modules.auditing import service as audit
from app.modules.cluster_lifecycle.distributions.types import DistributionType
from app.modules.cluster_lifecycle.models import Cluster, ClusterLifecycleState, ClusterOrigin
from app.modules.credentials.models import Credential, CredentialKind
from app.modules.credentials.service import CredentialService
from app.modules.infrastructure.models import ProviderConnection
from app.modules.kubernetes import client as kclient
from app.modules.kubernetes import inventory, kubeconfig, reads, security_report, views
from app.modules.kubernetes.connection_guards import require_connection_idle
from app.modules.kubernetes.health import observation
from app.modules.kubernetes.health import timestamp as health_timestamp
from app.modules.providers.registry import provider_registry
from app.orchestration.models import Operation
from app.orchestration.service import OperationService

NODE_LOG_UNITS = ("kubelet", "containerd")

logger = logging.getLogger(__name__)

NAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")
HOSTNAME_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.\-:]{0,251}[A-Za-z0-9])?$")
# States in which live observation (probe, connect) may change the lifecycle state.
OBSERVABLE = {
    ClusterLifecycleState.PENDING,
    ClusterLifecycleState.ACTIVE,
    ClusterLifecycleState.DEGRADED,
    ClusterLifecycleState.UNREACHABLE,
}


def _now() -> datetime:
    return datetime.now(UTC)


def validate_connection_settings(server_override: str | None, tls_server_name: str | None) -> None:
    if server_override and not re.match(r"^https://[A-Za-z0-9.\-\[\]:]+(:\d+)?/?$", server_override):
        raise ValidationFailedError("API server override must look like https://host:port")
    if tls_server_name and not HOSTNAME_RE.match(tls_server_name):
        raise ValidationFailedError("TLS server name must be a hostname or IP address")


def _managed_token_provider(session: Session, secret_store: SecretStore, cluster: Cluster) -> Any:
    """Build an in-memory token refresher for a provider-managed cluster API."""
    managed = ((cluster.spec or {}).get("options") or {}).get("managed") or {}
    if cluster.distribution not in {DistributionType.EKS, DistributionType.GKE} or not cluster.provider_connection_id:
        return None
    connection = session.get(ProviderConnection, cluster.provider_connection_id)
    if connection is None:
        raise InvalidStateError("The managed cluster's provider connection was deleted")
    credential: bytes | None = None
    if connection.credential_id:
        credential_record = session.get(Credential, connection.credential_id)
        if credential_record is None:
            raise InvalidStateError("The managed cluster's provider credential was deleted")
        credential = CredentialService(session, secret_store).reveal(cluster.organization_id, credential_record.id)
    provider_type, config = connection.provider_type, dict(connection.config or {})
    cluster_name = str(managed.get("cluster_name") or "")
    if cluster.distribution is DistributionType.EKS and not cluster_name:
        raise InvalidStateError("The managed EKS cluster name is missing")

    token_cache: tuple[str, float] | None = None
    token_lock = threading.Lock()

    def token() -> str:
        nonlocal token_cache
        with token_lock:
            if token_cache is not None and token_cache[1] > time.monotonic():
                return token_cache[0]
        provider = provider_registry.create(provider_type, config, credential)
        try:
            value = (
                provider.eks_bearer_token(cluster_name)  # type: ignore[attr-defined]
                if cluster.distribution is DistributionType.EKS
                else provider.gke_bearer_token()  # type: ignore[attr-defined]
            )
        finally:
            provider.close()
        with token_lock:
            token_cache = (value, time.monotonic() + 45)
        return value

    return token


def api_for(
    session: Session, secret_store: SecretStore, cluster: Cluster, *, allow_command_sessions: bool = False
) -> kclient.ClusterAPI:
    """Pooled API client for a cluster. Decrypts the kubeconfig only when (re)building."""
    if cluster.access_credential_id is None:
        raise InvalidStateError(
            "The platform has no credentials for this cluster yet"
            + (" (installation not finished)" if cluster.origin is ClusterOrigin.PROVISIONED else "")
        )
    credential = session.get(Credential, cluster.access_credential_id)
    if credential is None:
        raise InvalidStateError("The cluster's kubeconfig credential was deleted")
    provider_connection = (
        session.get(ProviderConnection, cluster.provider_connection_id) if cluster.provider_connection_id else None
    )
    provider_credential = (
        session.get(Credential, provider_connection.credential_id)
        if provider_connection is not None and provider_connection.credential_id
        else None
    )
    key = (
        cluster.id,
        credential.id,
        credential.updated_at,
        credential.key_id,
        cluster.api_server_override,
        cluster.tls_server_name,
        cluster.updated_at,
        provider_connection.updated_at if provider_connection else None,
        provider_credential.updated_at if provider_credential else None,
    )

    def target() -> kclient.ConnectionTarget:
        text = CredentialService(session, secret_store).reveal(cluster.organization_id, credential.id).decode()
        return kclient.ConnectionTarget(
            kubeconfig=kubeconfig.resolve(text),
            server_override=cluster.api_server_override,
            tls_server_name=cluster.tls_server_name,
            token_provider=_managed_token_provider(session, secret_store, cluster),
        )

    from app.modules.kubernetes.reserved import ReservedAPI

    api = kclient.client_for(key, target)
    return api if allow_command_sessions else ReservedAPI(api)


def connection_target(session: Session, secret_store: SecretStore, cluster: Cluster) -> kclient.ConnectionTarget:
    """Decrypted connection material for non-pooled transports (exec WebSockets)."""
    if cluster.access_credential_id is None:
        raise InvalidStateError("The platform has no credentials for this cluster yet")
    text = (
        CredentialService(session, secret_store).reveal(cluster.organization_id, cluster.access_credential_id).decode()
    )
    return kclient.ConnectionTarget(
        kubeconfig=kubeconfig.resolve(text),
        server_override=cluster.api_server_override,
        tls_server_name=cluster.tls_server_name,
        token_provider=_managed_token_provider(session, secret_store, cluster),
    )


def record_observation(cluster: Cluster, summary: dict[str, Any] | None, error: PlatformError | None) -> None:
    detail = dict(cluster.status_detail or {})
    detail["attempted_at"] = _now().isoformat()
    if summary is not None:
        trimmed = {k: v for k, v in summary.items() if k != "readyz_checks"}
        detail["health"] = trimmed
        detail["observed_at"] = _now().isoformat()
        detail.pop("health_error", None)
        cluster.last_contact_at = _now()
        if summary.get("version") and cluster.lifecycle_state is not ClusterLifecycleState.UPGRADING:
            cluster.kubernetes_version = summary["version"]
        if cluster.lifecycle_state in OBSERVABLE:
            cluster.lifecycle_state = ClusterLifecycleState(views.health_state(summary))
    elif error is not None:
        detail["health_error"] = {
            "code": error.code,
            "message": error.message,
            "observed_at": _now().isoformat(),
            "category": error.details.get("category")
            or (
                "authentication"
                if error.code == "cluster_auth_failed"
                else "network"
                if error.code == "cluster_unreachable"
                else "error"
            ),
        }
        if cluster.lifecycle_state in OBSERVABLE:
            cluster.lifecycle_state = ClusterLifecycleState.UNREACHABLE
    cluster.status_detail = detail


def save_observation(
    session: Session,
    cluster: Cluster,
    summary: dict[str, Any] | None,
    error: PlatformError | None,
    started: datetime,
    connection: tuple[Any, ...],
) -> None:
    # Lock only after remote work; preserve concurrent lifecycle transitions and
    # refuse results obtained with superseded connection material.
    session.refresh(cluster, with_for_update=True)
    changed = health_timestamp((cluster.status_detail or {}).get("connection_changed_at"))
    current = (cluster.access_credential_id, cluster.api_server_override, cluster.tls_server_name)
    if current != connection or (changed is not None and changed > started):
        session.rollback()
        raise InvalidStateError("The cluster connection changed during this health read; retry")
    record_observation(cluster, summary, error)
    session.commit()


class KubernetesService:
    def __init__(self, session: Session, secret_store: SecretStore, operations: OperationService) -> None:
        self.session = session
        self.secret_store = secret_store
        self.operations = operations

    # ------------------------------------------------------------------ helpers

    def cluster(self, principal: Principal, cluster_id: uuid.UUID) -> Cluster:
        cluster = self.session.get(Cluster, cluster_id, populate_existing=True)
        if cluster is None or cluster.organization_id != principal.organization_id:
            raise NotFoundError("Cluster not found")
        return cluster

    def api(self, principal: Principal, cluster_id: uuid.UUID) -> tuple[Cluster, kclient.ClusterAPI]:
        cluster = self.cluster(principal, cluster_id)
        if cluster.lifecycle_state in (ClusterLifecycleState.DELETING, ClusterLifecycleState.DELETED):
            raise InvalidStateError("The cluster is being deleted")
        return cluster, api_for(self.session, self.secret_store, cluster)

    # ------------------------------------------------------------------ node management

    def cordon(self, principal: Principal, cluster_id: uuid.UUID, name: str, *, cordon: bool) -> dict[str, Any]:
        from app.modules.kubernetes import nodes as knodes

        cluster, api = self.api(principal, cluster_id)
        knodes.set_unschedulable(api, name, cordon)
        knodes.record(self.session, principal, cluster, "cordon" if cordon else "uncordon", name)
        self.session.commit()
        return self.node(principal, cluster_id, name)

    def update_labels(
        self, principal: Principal, cluster_id: uuid.UUID, name: str, *, set_labels: dict[str, str], remove: list[str]
    ) -> dict[str, str]:
        from app.modules.kubernetes import nodes as knodes

        cluster, api = self.api(principal, cluster_id)
        labels = knodes.update_labels(api, name, set_labels=set_labels, remove=remove)
        knodes.record(self.session, principal, cluster, "labels", name, {"set": set_labels, "removed": remove})
        self.session.commit()
        return labels

    def replace_taints(self, principal: Principal, cluster_id: uuid.UUID, name: str, taints: list[Any]) -> list[Any]:
        from app.modules.kubernetes import nodes as knodes

        cluster, api = self.api(principal, cluster_id)
        result = knodes.replace_taints(api, name, taints)
        knodes.record(
            self.session, principal, cluster, "taints", name, {"taints": [f"{t.key}:{t.effect}" for t in taints]}
        )
        self.session.commit()
        return result

    def drain(self, principal: Principal, cluster_id: uuid.UUID, name: str, options: dict[str, Any]) -> Operation:
        from app.modules.kubernetes import nodes as knodes
        from app.modules.kubernetes.workflows import NODE_DRAIN

        cluster = self.cluster(principal, cluster_id)
        knodes.check_node_name(name)
        validated = knodes.DrainOptions.model_validate(options)
        knodes.record(self.session, principal, cluster, "drain", name, validated.model_dump())
        self.session.commit()
        return self.operations.submit(
            principal,
            NODE_DRAIN,
            {
                "cluster_id": str(cluster.id),
                "cluster_name": cluster.name,
                "node": name,
                "options": validated.model_dump(),
            },
        )

    def node_logs(self, principal: Principal, cluster_id: uuid.UUID, name: str, *, unit: str, lines: int) -> str:
        """System logs of a node the platform installed (journald over SSH, host key pinned)."""
        from app.modules.cluster_lifecycle.models import ClusterMachine, ClusterOrigin
        from app.modules.infrastructure.access import load_target
        from app.modules.infrastructure.host_access import CommandOptions, HostAccessError, open_host

        if unit not in NODE_LOG_UNITS:
            raise ValidationFailedError(f"unit must be one of {', '.join(NODE_LOG_UNITS)}")
        cluster = self.cluster(principal, cluster_id)
        if cluster.origin is not ClusterOrigin.PROVISIONED:
            raise ValidationFailedError(
                "System logs are available for clusters the platform installed (it has SSH access to their nodes)"
            )
        membership = self.session.scalar(
            select(ClusterMachine).where(ClusterMachine.cluster_id == cluster.id, ClusterMachine.node_name == name)
        )
        if membership is None:
            raise NotFoundError(f"{name} is not a node the platform manages in this cluster")
        native = cluster.distribution.value if cluster.distribution.value in {"k3s", "rke2"} else None
        if native:
            if unit == "containerd":
                log_command = f"tail -n {int(lines)} /var/lib/rancher/{native}/agent/containerd/containerd.log"
            else:
                role = "server" if membership.role.value == "control_plane" else "agent"
                service_unit = ("k3s" if role == "server" else "k3s-agent") if native == "k3s" else f"rke2-{role}"
                log_command = f"journalctl -u {service_unit} -n {int(lines)} --no-pager -o short-iso"
        else:
            log_command = f"journalctl -u {unit} -n {int(lines)} --no-pager -o short-iso"
        try:
            target = load_target(self.session, self.secret_store, principal.organization_id, membership.machine_id)
        except Exception as exc:
            raise ValidationFailedError(str(exc)) from exc
        try:
            with open_host(target.endpoint, target.auth) as executor:
                result = executor.run(
                    log_command,
                    CommandOptions(sudo=True, timeout_seconds=30),
                )
        except HostAccessError as exc:
            raise kclient.ClusterUnreachableError(f"Cannot reach {name} over SSH: {exc}") from exc
        if not result.ok:
            raise ValidationFailedError(f"journalctl failed on {name}: {result.stderr.strip()[-300:]}")
        return result.stdout

    # ------------------------------------------------------------------ live reads

    def health(self, principal: Principal, cluster_id: uuid.UUID) -> dict[str, Any]:
        cluster = self.cluster(principal, cluster_id)
        started = _now()
        connection = (cluster.access_credential_id, cluster.api_server_override, cluster.tls_server_name)
        try:
            _, api = self.api(principal, cluster_id)
            summary = reads.summary(api)
        except PlatformError as exc:
            save_observation(self.session, cluster, None, exc, started, connection)
            raise
        except Exception:
            logger.exception("Live health read for cluster %s failed", cluster_id)
            error = kclient.KubernetesAPIError("Cluster health could not be read; retry or inspect platform logs")
            save_observation(self.session, cluster, None, error, started, connection)
            raise error from None
        save_observation(self.session, cluster, summary, None, started, connection)
        return {**summary, "observation": observation(cluster.status_detail, source="live")}

    def _node_snapshot(
        self, api: kclient.ClusterAPI
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
        with ThreadPoolExecutor(max_workers=3) as pool:
            f_nodes, f_pods, f_metrics = (
                pool.submit(reads.node_inventory, api),
                pool.submit(reads.pods, api),
                pool.submit(reads._optional, reads.node_metrics, api),
            )
            (node_list, nt), (pod_list, pt), (metrics, ms) = f_nodes.result(), f_pods.result(), f_metrics.result()
        detail = inventory.coverage(nodes=inventory.source(nt), pods=inventory.source(pt), metrics=ms)
        usage, by_node = views.node_usage(metrics), views.pods_by_node(pod_list)
        rows = [
            {
                **views.node_view(n, by_node.get(n["metadata"]["name"], []), usage.get(n["metadata"]["name"])),
                "coverage": detail,
            }
            for n in node_list
        ]
        rows.sort(key=lambda n: n["name"])
        for row in rows:
            row["cpu"]["requests_complete"] = row["memory"]["requests_complete"] = not pt
        if metrics is not None and any(n["cpu"]["used_m"] is None or n["memory"]["used_bytes"] is None for n in rows):
            detail["partial"] = True
            detail["sources"]["metrics"] = {
                "state": "partial",
                "message": "Some node metrics are missing, stale or invalid",
            }
        return rows, pod_list, detail

    def nodes(self, principal: Principal, cluster_id: uuid.UUID, *, include_coverage: bool = False) -> Any:
        _, api = self.api(principal, cluster_id)
        rows, _, detail = self._node_snapshot(reads.HealthAPI(api))
        return inventory.collection(rows, detail) if include_coverage else rows

    def node(self, principal: Principal, cluster_id: uuid.UUID, name: str) -> dict[str, Any]:
        _, api = self.api(principal, cluster_id)
        api = reads.HealthAPI(api)
        node = kclient.get_json(api, f"/api/v1/nodes/{name}")
        pod_list, pt = reads.pods(api, node=name)
        metrics, ms = reads._optional(reads.node_metrics, api)
        usage = views.node_usage(metrics).get(name)
        view = views.node_view(node, pod_list, usage)
        view["cpu"]["requests_complete"] = view["memory"]["requests_complete"] = not pt
        if metrics is not None and (view["cpu"]["used_m"] is None or view["memory"]["used_bytes"] is None):
            ms = {"state": "partial", "message": "Node metrics are missing, stale or invalid"}
        view["pod_list"] = [views.pod_view(p) for p in pod_list]
        selector = f"involvedObject.kind=Node,involvedObject.name={name}"
        if (node.get("metadata") or {}).get("uid"):
            selector += f",involvedObject.uid={node['metadata']['uid']}"
        try:
            view["events"], et = reads.event_inventory(api, field_selector=selector, limit=50)
            es = inventory.source(et)
        except PlatformError as exc:
            view["events"], es = [], {"state": "unavailable", "message": exc.message}
        view["coverage"] = inventory.coverage(pods=inventory.source(pt), metrics=ms, events=es)
        return view

    def namespaces(self, principal: Principal, cluster_id: uuid.UUID, *, include_coverage: bool = False) -> Any:
        _, api = self.api(principal, cluster_id)
        api = reads.HealthAPI(api)
        ns_list, nt = reads.namespace_inventory(api)
        pod_list, pt = reads.pods(api)
        detail = inventory.coverage(namespaces=inventory.source(nt), pods=inventory.source(pt))
        by_ns: dict[str, list[dict[str, Any]]] = {}
        for pod in pod_list:
            by_ns.setdefault(pod["metadata"]["namespace"], []).append(pod)
        rows = [
            {**views.namespace_view(ns, by_ns.get(ns["metadata"]["name"], [])), "coverage": detail} for ns in ns_list
        ]
        rows.sort(key=lambda n: n["name"])
        return inventory.collection(rows, detail) if include_coverage else rows

    def pod_security(self, principal: Principal, cluster_id: uuid.UUID) -> dict[str, Any]:
        _, api = self.api(principal, cluster_id)
        namespaces, truncated = kclient.list_items(api, "/api/v1/namespaces")
        rows = [views.pod_security_view(ns) for ns in namespaces]
        rows.sort(key=lambda row: row["namespace"])
        return {"items": rows, "truncated": truncated}

    def security_report(self, principal: Principal, cluster_id: uuid.UUID) -> security_report.SecurityReport:
        cluster, api = self.api(principal, cluster_id)
        return security_report.collect(api, cluster.id, cluster.name)

    def pods(
        self,
        principal: Principal,
        cluster_id: uuid.UUID,
        *,
        namespace: str | None,
        node: str | None,
        problems_only: bool,
    ) -> dict[str, Any]:
        _, api = self.api(principal, cluster_id)
        pod_list, truncated = reads.pods(reads.HealthAPI(api), namespace, node=node)
        items = [views.pod_view(p) for p in pod_list]
        if problems_only:
            items = [p for p in items if p["problem"] or p["phase"] in ("Pending", "Failed")]
        items.sort(key=lambda p: (p["namespace"] or "", p["name"] or ""))
        return inventory.collection(items, inventory.coverage(pods=inventory.source(truncated)))

    def events(
        self,
        principal: Principal,
        cluster_id: uuid.UUID,
        *,
        namespace: str | None,
        warnings_only: bool,
        limit: int,
        include_coverage: bool = False,
    ) -> Any:
        _, api = self.api(principal, cluster_id)
        rows, truncated = reads.event_inventory(
            reads.HealthAPI(api), namespace, "type=Warning" if warnings_only else None, limit=limit
        )
        return (
            inventory.collection(rows, inventory.coverage(events=inventory.source(truncated)))
            if include_coverage
            else rows
        )

    def topology(self, principal: Principal, cluster_id: uuid.UUID) -> dict[str, Any]:
        _, api = self.api(principal, cluster_id)
        nodes, pod_list, detail = self._node_snapshot(reads.HealthAPI(api))
        by_node = views.pods_by_node(pod_list)
        known = {n["name"] for n in nodes}
        unmapped = [views.pod_view(p) for name, rows in by_node.items() if name and name not in known for p in rows]
        if unmapped:
            detail["partial"] = True
            detail["sources"]["mapping"] = {
                "state": "partial",
                "message": "Some Pods reference nodes absent from this inventory",
            }
        return {
            "nodes": [
                {
                    **{k: n[k] for k in ("name", "roles", "ready", "status", "internal_ip", "cpu", "memory", "pods")},
                    "pod_list": [views.pod_view(p) for p in by_node.get(n["name"], [])],
                }
                for n in nodes
            ],
            "unscheduled": [views.pod_view(p) for p in by_node.get("", [])],
            "unmapped": unmapped,
            "truncated": any(s.get("truncated", False) for s in detail["sources"].values()),
            "coverage": detail,
        }

    # ------------------------------------------------------------------ import & connection

    @staticmethod
    def inspect_kubeconfig(text: str) -> dict[str, Any]:
        doc = kubeconfig.parse(text)
        return {
            "current_context": kubeconfig.current_context(doc),
            "contexts": [c.__dict__ for c in kubeconfig.list_contexts(doc)],
        }

    def import_cluster(
        self,
        principal: Principal,
        *,
        name: str,
        kubeconfig_text: str,
        context: str | None,
        server_override: str | None,
        tls_server_name: str | None,
        description: str | None,
    ) -> tuple[Cluster, Operation]:
        if not NAME_RE.match(name):
            raise ValidationFailedError("Cluster names must be lowercase letters, digits and '-'")
        validate_connection_settings(server_override, tls_server_name)
        if self.session.scalar(
            select(Cluster.id).where(Cluster.organization_id == principal.organization_id, Cluster.name == name)
        ):
            raise ConflictError(f"A cluster named '{name}' already exists")
        minified, context_name = kubeconfig.minify(kubeconfig.parse(kubeconfig_text), context)
        resolved = kubeconfig.resolve(kubeconfig.dump(minified))

        credential = CredentialService(self.session, self.secret_store).create(
            principal,
            name=f"cluster-{name}-kubeconfig",
            kind=CredentialKind.KUBECONFIG,
            secret_value=kubeconfig.dump(minified),
            description=f"Kubeconfig for imported cluster {name} (context {context_name})",
            public_metadata={"cluster": name, "context": context_name},
            commit=False,
        )
        cluster = Cluster(
            organization_id=principal.organization_id,
            name=name,
            description=description,
            distribution=DistributionType.OTHER,
            origin=ClusterOrigin.IMPORTED,
            lifecycle_state=ClusterLifecycleState.PENDING,
            api_endpoint=resolved.server,
            access_credential_id=credential.id,
            kubeconfig_context=context_name,
            api_server_override=server_override or None,
            tls_server_name=tls_server_name or None,
            spec={},
        )
        self.session.add(cluster)
        try:
            self.session.flush()
        except IntegrityError as exc:
            self.session.rollback()
            if getattr(getattr(exc.orig, "diag", None), "constraint_name", None) == "uq_clusters_organization_id_name":
                raise ConflictError(f"A cluster named '{name}' already exists") from None
            raise
        audit.record(
            self.session,
            principal=principal,
            action="cluster.import",
            resource_type="cluster",
            resource_id=cluster.id,
            resource_name=name,
            details={"context": context_name, "server": resolved.server, "server_override": server_override},
        )
        self.session.commit()
        return cluster, self.connect(principal, cluster.id)

    def connect(self, principal: Principal, cluster_id: uuid.UUID) -> Operation:
        from app.modules.kubernetes.workflows import CLUSTER_CONNECT

        cluster = self.cluster(principal, cluster_id)
        return self.operations.submit(
            principal, CLUSTER_CONNECT, {"cluster_id": str(cluster.id), "cluster_name": cluster.name}
        )

    def update_connection(
        self,
        principal: Principal,
        cluster_id: uuid.UUID,
        *,
        server_override: str | None,
        tls_server_name: str | None,
    ) -> Operation:
        validate_connection_settings(server_override, tls_server_name)
        cluster = self.cluster(principal, cluster_id)
        self.session.refresh(cluster, with_for_update=True)
        require_connection_idle(self.session, cluster_id)
        before = {"server_override": cluster.api_server_override, "tls_server_name": cluster.tls_server_name}
        cluster.api_server_override = server_override or None
        cluster.tls_server_name = tls_server_name or None
        detail = dict(cluster.status_detail or {})
        detail["connection_changed_at"] = _now().isoformat()
        detail["health_error"] = {
            "code": "connection_updated",
            "message": "Connection settings changed; verification is pending",
        }
        cluster.status_detail = detail
        audit.record(
            self.session,
            principal=principal,
            action="cluster.update_connection",
            resource_type="cluster",
            resource_id=cluster.id,
            resource_name=cluster.name,
            details={
                "before": before,
                "after": {"server_override": server_override, "tls_server_name": tls_server_name},
            },
        )
        self.session.commit()
        kclient.forget(cluster.id)
        return self.connect(principal, cluster.id)

    def install_metrics_server(
        self, principal: Principal, cluster_id: uuid.UUID, *, kubelet_insecure_tls: bool
    ) -> Operation:
        from app.modules.kubernetes.workflows import METRICS_SERVER

        cluster = self.cluster(principal, cluster_id)
        if cluster.access_credential_id is None:
            raise InvalidStateError("The cluster is not connected yet")
        return self.operations.submit(
            principal,
            METRICS_SERVER,
            {
                "cluster_id": str(cluster.id),
                "cluster_name": cluster.name,
                "kubelet_insecure_tls": kubelet_insecure_tls,
            },
        )

    def unregister(self, principal: Principal, cluster_id: uuid.UUID, *, confirm: str | None) -> None:
        cluster = self.cluster(principal, cluster_id)
        self.session.refresh(cluster, with_for_update=True)
        require_connection_idle(self.session, cluster_id)
        if cluster.origin is not ClusterOrigin.IMPORTED:
            raise ValidationFailedError(
                "Clusters created by the platform are removed with Delete, which also resets their nodes"
            )
        if confirm != cluster.name:
            raise ConfirmationRequiredError(
                "The platform will forget this cluster and its stored kubeconfig. The cluster itself is not changed. "
                "Repeat the name to confirm.",
                details={"expected_confirmation": cluster.name},
            )
        credential_id = cluster.access_credential_id
        audit.record(
            self.session,
            principal=principal,
            action="cluster.unregister",
            resource_type="cluster",
            resource_id=cluster.id,
            resource_name=cluster.name,
        )
        cluster.access_credential_id = None
        self.session.flush()
        self.session.delete(cluster)
        self.session.flush()
        if credential_id:
            credential = self.session.get(Credential, credential_id)
            if credential is not None and not CredentialService(self.session, self.secret_store).usages(credential_id):
                self.session.delete(credential)
        self.session.commit()
        kclient.forget(cluster_id)


# ---------------------------------------------------------------------- periodic probe


def probe_clusters(session_factory: sessionmaker[Session], secret_store: SecretStore) -> dict[str, int]:
    """Observe every connected cluster (called periodically by the scheduler)."""
    with session_factory() as session:
        ids = list(
            session.scalars(
                select(Cluster.id).where(
                    Cluster.access_credential_id.is_not(None), Cluster.lifecycle_state.in_(OBSERVABLE)
                )
            )
        )

    def probe(cluster_id: uuid.UUID) -> str:
        with session_factory() as session:
            cluster = session.get(Cluster, cluster_id)
            if cluster is None or cluster.lifecycle_state not in OBSERVABLE:
                return "skipped"
            started = _now()
            connection = (cluster.access_credential_id, cluster.api_server_override, cluster.tls_server_name)
            try:
                summary = reads.summary(api_for(session, secret_store, cluster))
                error: PlatformError | None = None
                result = "ok"
            except PlatformError as exc:
                summary, error = None, exc
                result = "unreachable"
            except Exception:
                logger.exception("Probe of cluster %s failed", cluster_id)
                summary, error = (
                    None,
                    PlatformError("The health probe failed unexpectedly; retry or inspect platform logs"),
                )
                result = "unreachable"
            try:
                save_observation(session, cluster, summary, error, started, connection)
            except InvalidStateError:
                return "skipped"
            return result

    counts: dict[str, int] = {}
    if ids:
        with ThreadPoolExecutor(max_workers=min(8, len(ids))) as pool:
            for outcome in pool.map(probe, ids):
                counts[outcome] = counts.get(outcome, 0) + 1
    return counts

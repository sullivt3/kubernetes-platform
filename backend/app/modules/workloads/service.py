"""Workload management against a cluster's Kubernetes API.

All mutations are synchronous API calls (they complete in milliseconds; Kubernetes
controllers then reconcile asynchronously and the UI shows rollout progress) and
every one of them is recorded in the audit log with the cluster and object identity.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import re
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any

import yaml
from sqlalchemy.orm import Session

from app.core.errors import (
    ConfirmationRequiredError,
    ConflictError,
    InvalidStateError,
    PermissionDeniedError,
    PlatformError,
    ValidationFailedError,
)
from app.core.principal import Principal
from app.modules.auditing import service as audit
from app.modules.cluster_lifecycle.models import Cluster
from app.modules.kubernetes import client as kclient
from app.modules.kubernetes import inventory, reads
from app.modules.kubernetes.service import KubernetesService
from app.modules.workloads import summaries
from app.modules.workloads.kinds import ADMISSION_API_VERSION, KINDS, RBAC_API_VERSION, get_kind

Obj = dict[str, Any]
NAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$")
MAX_LOG_BYTES = 2 * 1024 * 1024
# The kubelet answers 200 with one of these messages, instead of log lines, when the container
# runtime no longer holds the requested instance's log (for example an older crashed instance).
RUNTIME_LOG_GONE = re.compile(
    r"(unable to retrieve container logs for [a-z0-9-]+://[0-9a-f]{12,64}"
    r'|failed to try resolving symlinks in path "[^"\n]{1,1024}": lstat [^\n]{1,1024}: no such file or directory)\s*'
)


def _check_name(value: str | None, what: str) -> None:
    if value is not None and not NAME_RE.match(value):
        raise ValidationFailedError(f"Invalid {what} '{value}'")


HPA_API = "/apis/autoscaling/v2/namespaces/{namespace}/horizontalpodautoscalers"
PLATFORM_LABEL = ("app.kubernetes.io/managed-by", "kubernetes-platform")
RUN_TOKEN = re.compile(r"^[a-z0-9]{8,16}$")
RUN_TOKEN_ANNOTATION = "kplatform.io/run-token"


def autoscaler_view(hpa: Obj) -> Obj:
    meta, spec, status = hpa.get("metadata") or {}, hpa.get("spec") or {}, hpa.get("status") or {}
    conditions = {c.get("type"): c for c in status.get("conditions") or [] if isinstance(c, dict)}
    limited = conditions.get("ScalingLimited") or {}
    able = conditions.get("AbleToScale") or {}
    return {
        "name": meta.get("name"),
        "uid": meta.get("uid"),
        "managed_by_platform": (meta.get("labels") or {}).get(PLATFORM_LABEL[0]) == PLATFORM_LABEL[1],
        "minimum": spec.get("minReplicas", 1),
        "maximum": spec.get("maxReplicas"),
        "current_replicas": status.get("currentReplicas"),
        "desired_replicas": status.get("desiredReplicas"),
        "able_to_scale": able.get("status"),
        "scaling_limited": limited.get("status") == "True",
        "limited_reason": limited.get("reason"),
    }


def observed(obj: Obj) -> Obj:
    """Requested object generation next to what its controller has observed so far."""
    meta, status = obj.get("metadata") or {}, obj.get("status") or {}
    return {
        "generation": meta.get("generation"),
        "observed_generation": status.get("observedGeneration"),
        "resource_version": meta.get("resourceVersion"),
    }


class WorkloadService:
    def __init__(self, kubernetes: KubernetesService) -> None:
        self.kubernetes = kubernetes
        self.session: Session = kubernetes.session
        self.action_guard: tuple[str, Obj, tuple[str, Obj | None] | None] | None = None

    def _api(self, principal: Principal, cluster_id: uuid.UUID) -> tuple[Cluster, kclient.ClusterAPI]:
        cluster, api = self.kubernetes.api(principal, cluster_id)
        if self.action_guard:
            from app.modules.workloads.preconditions import ActionAPI
            from app.modules.workloads.reviews import BudgetAPI

            def failed(method: str, path: str, code: str) -> None:
                audit.record(
                    self.session,
                    principal=principal,
                    action="workload.mutation.failed",
                    resource_type="cluster",
                    resource_id=cluster.id,
                    details={"method": method, "path": path, "code": code},
                )
                self.session.commit()

            api = ActionAPI(BudgetAPI(api), *self.action_guard, on_failure=failed)
        return cluster, api

    def _audit(
        self,
        principal: Principal,
        cluster: Cluster,
        action: str,
        kind: str,
        namespace: str | None,
        name: str,
        **details: Any,
    ) -> None:
        audit.record(
            self.session,
            principal=principal,
            action=action,
            resource_type=f"kubernetes.{kind.lower()}",
            resource_id=f"{cluster.id}/{namespace or '-'}/{name}",
            resource_name=f"{cluster.name}:{(namespace + '/') if namespace else ''}{name}",
            details={"cluster": cluster.name, "namespace": namespace, **details},
        )
        self.session.commit()

    def _autoscalers(self, api: kclient.ClusterAPI, kind: str, namespace: str | None, name: str) -> list[Obj]:
        """HorizontalPodAutoscalers in the namespace whose scale target is this object."""
        try:
            items, _ = kclient.list_items(api, HPA_API.format(namespace=namespace))
        except kclient.NotFoundInClusterError:
            return []  # autoscaling/v2 is not served: nothing can manage replicas
        return [
            hpa
            for hpa in items
            if ((hpa.get("spec") or {}).get("scaleTargetRef") or {}).get("kind") == kind
            and ((hpa.get("spec") or {}).get("scaleTargetRef") or {}).get("name") == name
        ]

    # ------------------------------------------------------------------ reads

    def list_resources(self, principal: Principal, cluster_id: uuid.UUID, key: str, namespace: str | None) -> Obj:
        kind = get_kind(key)
        _check_name(namespace, "namespace")
        _, api = self._api(principal, cluster_id)
        items, truncated = kclient.list_items(api, kind.collection(namespace))
        rows = [summaries.summarize(key, item) for item in items]
        rows.sort(key=lambda r: (r.get("namespace") or "", r.get("name") or ""))
        return inventory.collection(rows, inventory.coverage(objects=inventory.source(truncated)))

    def get(self, principal: Principal, cluster_id: uuid.UUID, key: str, namespace: str | None, name: str) -> Obj:
        kind = get_kind(key)
        _check_name(namespace, "namespace")
        if kind.api_version == RBAC_API_VERSION:
            # Kubernetes RBAC names are path segments, including built-ins such as system:kube-proxy.
            if not name or name in {".", ".."} or any(c in "/%" or ord(c) < 32 or ord(c) == 127 for c in name):
                raise ValidationFailedError("Invalid RBAC resource name")
        else:
            _check_name(name, "name")
        _, api = self._api(principal, cluster_id)
        obj = kclient.get_json(api, kind.item(namespace, name))
        safe = summaries.redact_secret(obj)
        security_inspection = kind.api_version in {RBAC_API_VERSION, ADMISSION_API_VERSION} or key == "serviceaccounts"
        event_rows: list[Obj] = []
        event_coverage = inventory.source(False)
        if not security_inspection:
            selector = f"involvedObject.kind={kind.kind},involvedObject.name={name}"
            if (obj.get("metadata") or {}).get("uid"):
                selector += f",involvedObject.uid={obj['metadata']['uid']}"
            try:
                event_rows, limited = reads.event_inventory(
                    api, namespace if kind.namespaced else None, selector, limit=50
                )
                event_coverage = inventory.source(limited)
            except PlatformError as exc:
                denied = (getattr(exc, "http_status", None) or (exc.details or {}).get("http_status")) == 403
                event_coverage = {
                    "state": "unavailable",
                    "reason": "denied" if denied else "failed",
                    "message": "Kubernetes denied reading events for this object"
                    if denied
                    else "Events could not be read; the object details are still current",
                }
        result: Obj = {
            "kind": kind.kind,
            "summary": summaries.summarize(key, obj),
            "object": summaries.clean_for_view(safe),
            "yaml": yaml.safe_dump(summaries.clean_for_edit(safe), sort_keys=False),
            "events": event_rows,
            "coverage": inventory.coverage(events=event_coverage),
            "capabilities": {
                "scale": kind.scalable,
                "restart": kind.restartable,
                "delete": kind.deletable,
                "namespaced": kind.namespaced,
            },
        }
        sources = result["coverage"]["sources"]

        def related(source: str, read: Callable[[], tuple[list[Obj], bool]]) -> list[Obj]:
            try:
                value, truncated = read()
                sources[source] = inventory.source(truncated)
                return value
            except PlatformError as exc:
                sources[source] = {"state": "unavailable", "message": exc.message}
                return []

        hpas: list[Obj] = []
        if kind.scalable:
            hpas = related("scaling_policy", lambda: (self._autoscalers(api, kind.kind, namespace, name), False))
            result["autoscalers"] = [autoscaler_view(hpa) for hpa in hpas]
        if key == "deployments":
            policy = next(
                (
                    hpa
                    for hpa in hpas
                    if ((hpa.get("metadata") or {}).get("labels") or {}).get(PLATFORM_LABEL[0]) == PLATFORM_LABEL[1]
                ),
                None,
            )
            result["scaling_policy"] = summaries.clean_for_view(policy) if policy else None
            result["rollout"] = summaries.deployment_rollout(obj)
            result["history"] = related("history", lambda: self._deployment_history_snapshot(api, obj))
        if key in ("deployments", "statefulsets", "daemonsets", "replicasets", "jobs"):
            result["pods"] = related("pods", lambda: self._owned_pods(api, obj))
        if key == "statefulsets":
            result["rollout"] = summaries.statefulset_rollout(obj)
            result["stateful"] = self._statefulset_prerequisites(api, obj, related, sources)
        if key == "daemonsets":
            result["rollout"] = summaries.daemonset_rollout(obj)
        if key == "pods":
            spec = obj.get("spec") or {}
            result["containers"] = [c.get("name") for c in spec.get("containers") or []]
            result["init_containers"] = [c.get("name") for c in spec.get("initContainers") or []]
            result["container_states"] = summaries.container_states(obj)
        if key == "jobs":
            result["outcome"] = summaries.job_outcome(obj)
        if key == "services":
            result["exposure"] = self._service_exposure(api, obj, related, sources, event_rows, event_coverage)
        if key in ("deployments", "statefulsets", "daemonsets", "replicasets"):
            labels = (((obj.get("spec") or {}).get("template") or {}).get("metadata") or {}).get("labels") or {}
            services = related("services", lambda: kclient.list_items(api, KINDS["services"].collection(namespace)))
            result["services"] = summaries.services_selecting(services, labels)
        if key == "cronjobs":
            jobs = related("jobs", lambda: kclient.list_items(api, KINDS["jobs"].collection(namespace)))
            uid = (obj.get("metadata") or {}).get("uid")
            result["jobs"] = [
                summaries.summarize("jobs", j)
                for j in jobs
                if any(o.get("uid") == uid for o in (j.get("metadata") or {}).get("ownerReferences") or [])
            ]
        result["coverage"] = inventory.coverage(**sources)
        return result

    def _service_exposure(
        self,
        api: kclient.ClusterAPI,
        obj: Obj,
        related: Callable[[str, Callable[[], tuple[list[Obj], bool]]], list[Obj]],
        sources: Obj,
        events: list[Obj],
        event_coverage: Obj,
    ) -> Obj:
        """Selected Pods, EndpointSlices and addresses of a Service, each with its own coverage."""
        meta, spec = obj.get("metadata") or {}, obj.get("spec") or {}
        namespace, name = meta.get("namespace"), meta.get("name") or ""
        selector = spec.get("selector") or {}
        pods: list[Obj] | None = None
        slices: list[Obj] | None = None
        if spec.get("type") != "ExternalName":
            if selector:
                rendered = ",".join(f"{k}={v}" for k, v in selector.items())
                pods = related(
                    "pods",
                    lambda: kclient.list_items(api, KINDS["pods"].collection(namespace), {"labelSelector": rendered}),
                )
                if sources["pods"].get("state") == "unavailable":
                    pods = None
            slices = related(
                "endpoints",
                lambda: kclient.list_items(
                    api,
                    KINDS["endpointslices"].collection(namespace),
                    {"labelSelector": f"kubernetes.io/service-name={name}"},
                ),
            )
            if sources["endpoints"].get("state") == "unavailable":
                slices = None
        readable_events = None if event_coverage.get("state") == "unavailable" else events
        return summaries.service_exposure(obj, pods, slices, readable_events)

    def _statefulset_prerequisites(
        self,
        api: kclient.ClusterAPI,
        obj: Obj,
        related: Callable[[str, Callable[[], tuple[list[Obj], bool]]], list[Obj]],
        sources: Obj,
    ) -> Obj:
        """Observed service identity and per-Pod storage for a StatefulSet (read-only).

        Reports the governing Service, the claims created from each volume claim template
        and whether each template's StorageClass is installed. Each read has its own
        coverage source so an unreadable Service or StorageClass list never hides the rest.
        """
        meta, spec = obj.get("metadata") or {}, obj.get("spec") or {}
        namespace, name = meta.get("namespace"), meta.get("name") or ""
        template_labels = ((spec.get("template") or {}).get("metadata") or {}).get("labels") or {}
        service_name = spec.get("serviceName") or ""
        service: Obj = {"name": service_name or None, "state": "unspecified"}
        if service_name:
            try:
                found = kclient.get_json(api, KINDS["services"].item(namespace, service_name))
                found_spec = found.get("spec") or {}
                selector = found_spec.get("selector") or {}
                if found_spec.get("clusterIP") != "None":
                    service["state"] = "not_headless"
                elif not selector or any(template_labels.get(k) != v for k, v in selector.items()):
                    service["state"] = "selector_mismatch"
                else:
                    service["state"] = "headless"
                sources["service"] = inventory.source(False)
            except kclient.NotFoundInClusterError:
                service["state"] = "missing"
                sources["service"] = inventory.source(False)
            except PlatformError as exc:
                service["state"] = "unavailable"
                sources["service"] = {"state": "unavailable", "message": exc.message}

        templates = [t for t in spec.get("volumeClaimTemplates") or [] if (t.get("metadata") or {}).get("name")]
        claims: list[Obj] = []
        template_rows: list[Obj] = []
        if templates:
            names = [t["metadata"]["name"] for t in templates]
            pattern = re.compile(rf"^({'|'.join(re.escape(n) for n in names)})-{re.escape(name)}-(\d+)$")
            replicas = spec.get("replicas", 1)
            pvcs = related(
                "claims", lambda: kclient.list_items(api, KINDS["persistentvolumeclaims"].collection(namespace))
            )
            for pvc in pvcs:
                pvc_meta, pvc_spec = pvc.get("metadata") or {}, pvc.get("spec") or {}
                pvc_status = pvc.get("status") or {}
                match = pattern.match(pvc_meta.get("name") or "")
                if not match:
                    continue
                ordinal = int(match.group(2))
                claims.append(
                    {
                        "name": pvc_meta.get("name"),
                        "uid": pvc_meta.get("uid"),
                        "template": match.group(1),
                        "ordinal": ordinal,
                        "phase": pvc_status.get("phase"),
                        "storage_class": pvc_spec.get("storageClassName"),
                        "capacity": (pvc_status.get("capacity") or {}).get("storage"),
                        "volume": pvc_spec.get("volumeName"),
                        "beyond_replicas": ordinal >= replicas,
                        "owned_by_statefulset": any(
                            o.get("uid") == meta.get("uid") for o in pvc_meta.get("ownerReferences") or []
                        ),
                    }
                )
            claims.sort(key=lambda c: (c["template"], c["ordinal"]))
            classes = related(
                "storage_classes", lambda: kclient.list_items(api, KINDS["storageclasses"].collection(None))
            )
            class_state = sources.get("storage_classes") or {}
            known = class_state.get("state") == "complete" and not class_state.get("truncated")
            installed = {(c.get("metadata") or {}).get("name") for c in classes}
            defaults = [
                c["metadata"]["name"] for c in classes if summaries.summarize("storageclasses", c).get("default")
            ]
            for template in templates:
                t_spec = template.get("spec") or {}
                wanted = t_spec.get("storageClassName")
                if not known:
                    state = "unknown"
                elif wanted:
                    state = "present" if wanted in installed else "missing"
                else:
                    state = "default" if defaults else "no_default"
                template_rows.append(
                    {
                        "name": template["metadata"]["name"],
                        "storage_class": wanted,
                        "default_classes": defaults if not wanted else [],
                        "access_modes": t_spec.get("accessModes") or [],
                        "request": ((t_spec.get("resources") or {}).get("requests") or {}).get("storage"),
                        "class_state": state,
                    }
                )
        retention = spec.get("persistentVolumeClaimRetentionPolicy")
        return {
            "service": service,
            "templates": template_rows,
            "claims": claims,
            "retention": retention if isinstance(retention, dict) else None,
            "update_strategy": (spec.get("updateStrategy") or {}).get("type") or "RollingUpdate",
            "pod_management": spec.get("podManagementPolicy") or "OrderedReady",
        }

    def _owned_pods(self, api: kclient.ClusterAPI, obj: Obj) -> tuple[list[Obj], bool]:
        meta = obj.get("metadata") or {}
        uid, namespace = meta.get("uid"), meta.get("namespace")
        if not uid:
            return [], False
        owner_uids = {uid}
        truncated = False
        if obj.get("kind") == "Deployment":
            sets, truncated = kclient.list_items(api, KINDS["replicasets"].collection(namespace))
            owner_uids = {
                rs["metadata"]["uid"]
                for rs in sets
                if (rs.get("metadata") or {}).get("uid")
                and any(o.get("uid") == uid for o in (rs.get("metadata") or {}).get("ownerReferences") or [])
            }
        pods, pods_truncated = kclient.list_items(api, f"/api/v1/namespaces/{namespace}/pods")
        return [
            summaries.summarize("pods", pod)
            for pod in pods
            if any(o.get("uid") in owner_uids for o in (pod.get("metadata") or {}).get("ownerReferences") or [])
        ], truncated or pods_truncated

    def _deployment_history(self, api: kclient.ClusterAPI, deployment: Obj) -> list[Obj]:
        return self._deployment_history_snapshot(api, deployment)[0]

    def _deployment_history_snapshot(self, api: kclient.ClusterAPI, deployment: Obj) -> tuple[list[Obj], bool]:
        meta = deployment.get("metadata") or {}
        sets, truncated = kclient.list_items(api, KINDS["replicasets"].collection(meta.get("namespace")))
        current = (meta.get("annotations") or {}).get("deployment.kubernetes.io/revision")
        history = []
        for rs in sets:
            rs_meta = rs.get("metadata") or {}
            if not any(o.get("uid") == meta.get("uid") for o in rs_meta.get("ownerReferences") or []):
                continue
            annotations = rs_meta.get("annotations") or {}
            revision = annotations.get("deployment.kubernetes.io/revision")
            history.append(
                {
                    "revision": int(revision) if revision and revision.isdigit() else None,
                    "replicaset": rs_meta.get("name"),
                    "created": rs_meta.get("creationTimestamp"),
                    "images": summaries._images((rs.get("spec") or {}).get("template")),
                    "change_cause": annotations.get("kubernetes.io/change-cause"),
                    "replicas": (rs.get("status") or {}).get("replicas", 0),
                    "current": revision == current,
                }
            )
        history.sort(key=lambda h: h["revision"] or 0, reverse=True)
        return history, truncated

    def yaml_of(self, principal: Principal, cluster_id: uuid.UUID, key: str, namespace: str | None, name: str) -> str:
        return self.get(principal, cluster_id, key, namespace, name)["yaml"]

    # ------------------------------------------------------------------ mutations

    def delete(
        self,
        principal: Principal,
        cluster_id: uuid.UUID,
        key: str,
        namespace: str | None,
        name: str,
        *,
        confirm: str | None,
    ) -> None:
        kind = get_kind(key)
        if not kind.deletable:
            raise ValidationFailedError(f"Deleting {kind.kind} objects through the platform is disabled")
        _check_name(namespace, "namespace")
        _check_name(name, "name")
        if confirm != name:
            raise ConfirmationRequiredError(
                f"Deleting {kind.kind} '{name}' cannot be undone. Repeat its name to confirm.",
                details={"expected_confirmation": name},
            )
        cluster, api = self._api(principal, cluster_id)
        kclient.send_json(api, "DELETE", kind.item(namespace, name), {"propagationPolicy": "Background"})
        self._audit(
            principal,
            cluster,
            f"{kind.kind.lower()}.delete",
            kind.kind,
            namespace if kind.namespaced else None,
            name,
        )

    def scale(
        self, principal: Principal, cluster_id: uuid.UUID, key: str, namespace: str, name: str, replicas: int
    ) -> Obj:
        kind = get_kind(key)
        if not kind.scalable:
            raise ValidationFailedError(f"{kind.kind} cannot be scaled")
        if not 0 <= replicas <= 1000:
            raise ValidationFailedError("Replicas must be between 0 and 1000")
        _check_name(namespace, "namespace")
        _check_name(name, "name")
        cluster, api = self._api(principal, cluster_id)
        try:
            managing = self._autoscalers(api, kind.kind, namespace, name)
        except PlatformError:
            raise InvalidStateError(
                "Could not confirm whether a HorizontalPodAutoscaler manages this workload's replicas; "
                "scaling was not attempted"
            ) from None
        if managing:
            hpa = autoscaler_view(managing[0])
            raise ConflictError(
                f"HorizontalPodAutoscaler {hpa['name']} manages these replicas "
                f"({hpa['minimum']}-{hpa['maximum']}); a direct scale would be overridden. "
                "Change the autoscaler's bounds instead.",
                details={"autoscaler": hpa["name"]},
            )
        current = kclient.get_json(api, kind.item(namespace, name) + "/scale")
        before = (current.get("spec") or {}).get("replicas")
        kclient.send_json(
            api,
            "PATCH",
            kind.item(namespace, name) + "/scale",
            {"spec": {"replicas": replicas}},
            content_type=kclient.MERGE_PATCH,
        )
        self._audit(
            principal,
            cluster,
            f"{key[:-1]}.scale",
            kind.kind,
            namespace,
            name,
            replicas={"from": before, "to": replicas},
        )
        return {"replicas": replicas, "previous": before, **observed(kclient.get_json(api, kind.item(namespace, name)))}

    def set_scaling_policy(
        self,
        principal: Principal,
        cluster_id: uuid.UUID,
        namespace: str,
        name: str,
        *,
        minimum: int,
        maximum: int,
        metric: str,
        target: int,
        scale_down_stabilization: int,
    ) -> Obj:
        """Create/update a native autoscaling/v2 policy for a Deployment."""
        _check_name(namespace, "namespace")
        _check_name(name, "name")
        if not (1 <= minimum <= maximum <= 1000):
            raise ValidationFailedError("Scaling bounds must satisfy 1 <= minimum <= maximum <= 1000")
        if metric not in {"cpu", "memory"} or not 1 <= target <= 100:
            raise ValidationFailedError("Choose CPU or memory utilization with a target from 1% to 100%")
        if not 0 <= scale_down_stabilization <= 3600:
            raise ValidationFailedError("Scale-down stabilization must be from 0 to 3600 seconds")
        cluster, api = self._api(principal, cluster_id)
        # Ensure the target exists and reject policies that would silently point at a typo.
        kclient.get_json(api, KINDS["deployments"].item(namespace, name))
        suffix = hashlib.sha256(f"{namespace}/{name}".encode()).hexdigest()[:8]
        hpa_name = f"kplatform-{name[:50].rstrip('-')}-{suffix}"
        others = [
            hpa["metadata"]["name"]
            for hpa in self._autoscalers(api, "Deployment", namespace, name)
            if (hpa.get("metadata") or {}).get("name") != hpa_name
        ]
        if others:
            raise ConflictError(
                f"HorizontalPodAutoscaler {others[0]} already targets this Deployment; two autoscalers on one "
                "workload conflict. Change or remove it through its owner.",
                details={"autoscaler": others[0]},
            )
        resource = "cpu" if metric == "cpu" else "memory"
        body = {
            "apiVersion": "autoscaling/v2",
            "kind": "HorizontalPodAutoscaler",
            "metadata": {
                "name": hpa_name,
                "namespace": namespace,
                "labels": {"app.kubernetes.io/managed-by": "kubernetes-platform"},
            },
            "spec": {
                "scaleTargetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": name},
                "minReplicas": minimum,
                "maxReplicas": maximum,
                "metrics": [
                    {
                        "type": "Resource",
                        "resource": {"name": resource, "target": {"type": "Utilization", "averageUtilization": target}},
                    }
                ],
                "behavior": {
                    "scaleDown": {
                        "stabilizationWindowSeconds": scale_down_stabilization,
                        "selectPolicy": "Max",
                        "policies": [{"type": "Pods", "value": max(1, maximum - minimum), "periodSeconds": 60}],
                    },
                    "scaleUp": {
                        "stabilizationWindowSeconds": 0,
                        "selectPolicy": "Max",
                        "policies": [{"type": "Pods", "value": max(1, maximum - minimum), "periodSeconds": 60}],
                    },
                },
            },
        }
        path = f"/apis/autoscaling/v2/namespaces/{namespace}/horizontalpodautoscalers/{hpa_name}"
        try:
            existing = kclient.get_json(api, path)
            if (existing.get("metadata", {}).get("labels") or {}).get(
                "app.kubernetes.io/managed-by"
            ) != "kubernetes-platform":
                raise ConflictError("This scaling policy is managed elsewhere; use its owning integration")
            reference = (existing.get("spec") or {}).get("scaleTargetRef") or {}
            if reference.get("kind") != "Deployment" or reference.get("name") != name:
                raise ConflictError("The existing scaling policy targets another workload")
            result = kclient.send_json(api, "PUT", path, body)
            action = "deployment.scaling-policy.update"
        except kclient.NotFoundInClusterError:
            result = kclient.send_json(
                api, "POST", f"/apis/autoscaling/v2/namespaces/{namespace}/horizontalpodautoscalers", body
            )
            action = "deployment.scaling-policy.create"
        self._audit(
            principal,
            cluster,
            action,
            "HorizontalPodAutoscaler",
            namespace,
            hpa_name,
            target=name,
            metric=metric,
            target_utilization=target,
            minimum=minimum,
            maximum=maximum,
        )
        return summaries.clean_for_view(result)

    def delete_scaling_policy(self, principal: Principal, cluster_id: uuid.UUID, namespace: str, name: str) -> Obj:
        _check_name(namespace, "namespace")
        _check_name(name, "name")
        cluster, api = self._api(principal, cluster_id)
        suffix = hashlib.sha256(f"{namespace}/{name}".encode()).hexdigest()[:8]
        hpa_name = f"kplatform-{name[:50].rstrip('-')}-{suffix}"
        path = f"/apis/autoscaling/v2/namespaces/{namespace}/horizontalpodautoscalers/{hpa_name}"
        existing = kclient.get_json(api, path)
        reference = (existing.get("spec") or {}).get("scaleTargetRef") or {}
        if (
            ((existing.get("metadata") or {}).get("labels") or {}).get("app.kubernetes.io/managed-by")
            != "kubernetes-platform"
            or reference.get("kind") != "Deployment"
            or reference.get("name") != name
        ):
            raise ConflictError("This scaling policy is not owned by this workload integration")
        kclient.send_json(
            api,
            "DELETE",
            f"/apis/autoscaling/v2/namespaces/{namespace}/horizontalpodautoscalers/{hpa_name}",
            {"propagationPolicy": "Background"},
        )
        self._audit(
            principal,
            cluster,
            "deployment.scaling-policy.delete",
            "HorizontalPodAutoscaler",
            namespace,
            hpa_name,
            target=name,
        )
        return {"deleted": True}

    def restart(self, principal: Principal, cluster_id: uuid.UUID, key: str, namespace: str, name: str) -> Obj:
        kind = get_kind(key)
        if not kind.restartable:
            raise ValidationFailedError(f"{kind.kind} cannot be restarted")
        _check_name(namespace, "namespace")
        _check_name(name, "name")
        cluster, api = self._api(principal, cluster_id)
        stamp = datetime.now(UTC).isoformat()
        body = {"spec": {"template": {"metadata": {"annotations": {"kubectl.kubernetes.io/restartedAt": stamp}}}}}
        updated = kclient.send_json(
            api, "PATCH", kind.item(namespace, name), body, content_type=kclient.STRATEGIC_PATCH
        )
        self._audit(principal, cluster, f"{key[:-1]}.restart", kind.kind, namespace, name)
        return {"restarted_at": stamp, **observed(updated or {})}

    def rollback(self, principal: Principal, cluster_id: uuid.UUID, namespace: str, name: str, revision: int) -> Obj:
        """Roll a Deployment back to a previous revision (what `kubectl rollout undo` does)."""
        _check_name(namespace, "namespace")
        _check_name(name, "name")
        cluster, api = self._api(principal, cluster_id)
        kind = KINDS["deployments"]
        deployment = kclient.get_json(api, kind.item(namespace, name))
        history = self._deployment_history(api, deployment)
        target = next((h for h in history if h["revision"] == revision), None)
        if target is None:
            raise ValidationFailedError(f"Revision {revision} not found for deployment {name}")
        if target["current"]:
            raise InvalidStateError(f"Revision {revision} is already the current revision")
        rs = kclient.get_json(api, KINDS["replicasets"].item(namespace, target["replicaset"]))
        template = copy.deepcopy((rs.get("spec") or {}).get("template") or {})
        (template.get("metadata") or {}).get("labels", {}).pop("pod-template-hash", None)
        updated = kclient.send_json(
            api,
            "PATCH",
            kind.item(namespace, name),
            [{"op": "replace", "path": "/spec/template", "value": template}],
            content_type=kclient.JSON_PATCH,
        )
        self._audit(principal, cluster, "deployment.rollback", "Deployment", namespace, name, revision=revision)
        return {"rolled_back_to": revision, "images": target["images"], **observed(updated or {})}

    def cronjob_trigger(
        self, principal: Principal, cluster_id: uuid.UUID, namespace: str, name: str, run_token: str | None = None
    ) -> Obj:
        """Create one Job from the CronJob's template.

        A client run token names the Job deterministically, so retrying the same request
        after an uncertain outcome returns the Job it already created instead of a second run.
        """
        _check_name(namespace, "namespace")
        _check_name(name, "name")
        if run_token is not None and not RUN_TOKEN.match(run_token):
            raise ValidationFailedError("Run token must be 8-16 lowercase letters or digits")
        suffix = run_token or f"{datetime.now(UTC):%Y%m%d%H%M%S}"
        job_name = f"{name[: 63 - len('-manual-') - len(suffix)].rstrip('-')}-manual-{suffix}"
        if run_token:
            # A retry is answered before the target guard: the first run may have changed
            # the CronJob's status (and so its resourceVersion) already.
            _, reader = self.kubernetes.api(principal, cluster_id)
            cronjob = kclient.get_json(reader, KINDS["cronjobs"].item(namespace, name))
            owner_uid = (cronjob.get("metadata") or {}).get("uid")
            existing = self._existing_run(reader, namespace, job_name, owner_uid, run_token)
            if existing is not None:
                return {
                    "job": job_name,
                    "namespace": namespace,
                    "uid": (existing.get("metadata") or {}).get("uid"),
                    "owner": {"kind": "CronJob", "name": name, "uid": owner_uid},
                    "repeated": True,
                }
        cluster, api = self._api(principal, cluster_id)
        cronjob = kclient.get_json(api, KINDS["cronjobs"].item(namespace, name))
        meta = cronjob.get("metadata") or {}
        job_template = (cronjob.get("spec") or {}).get("jobTemplate") or {}
        template_meta = job_template.get("metadata") or {}
        job = {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {
                "name": job_name,
                "namespace": namespace,
                "labels": template_meta.get("labels") or {},
                "annotations": {
                    **(template_meta.get("annotations") or {}),
                    "cronjob.kubernetes.io/instantiate": "manual",
                    **({RUN_TOKEN_ANNOTATION: run_token} if run_token else {}),
                },
                "ownerReferences": [
                    {
                        "apiVersion": "batch/v1",
                        "kind": "CronJob",
                        "name": name,
                        "uid": meta.get("uid"),
                        "controller": True,
                    }
                ],
            },
            "spec": job_template.get("spec") or {},
        }
        created = kclient.send_json(api, "POST", KINDS["jobs"].collection(namespace), job) or {}
        self._audit(principal, cluster, "cronjob.trigger", "CronJob", namespace, name, job=job_name)
        # The created Job's identity lets the UI link to it; its outcome is observed separately.
        return {
            "job": job_name,
            "namespace": namespace,
            "uid": (created.get("metadata") or {}).get("uid"),
            "owner": {"kind": "CronJob", "name": name, "uid": meta.get("uid")},
            "repeated": False,
        }

    def _existing_run(
        self, api: kclient.ClusterAPI, namespace: str, job_name: str, owner_uid: str | None, run_token: str
    ) -> Obj | None:
        """The Job an earlier request with this run token created, or None when there is none yet."""
        try:
            job = kclient.get_json(api, KINDS["jobs"].item(namespace, job_name))
        except kclient.NotFoundInClusterError:
            return None
        meta = job.get("metadata") or {}
        if (meta.get("annotations") or {}).get(RUN_TOKEN_ANNOTATION) != run_token or not any(
            o.get("uid") == owner_uid for o in meta.get("ownerReferences") or []
        ):
            raise ConflictError("A different Job already uses this run's name; start a new run")
        return job

    def cronjob_suspend(
        self, principal: Principal, cluster_id: uuid.UUID, namespace: str, name: str, suspend: bool
    ) -> Obj:
        _check_name(namespace, "namespace")
        _check_name(name, "name")
        cluster, api = self._api(principal, cluster_id)
        updated = (
            kclient.send_json(
                api,
                "PATCH",
                KINDS["cronjobs"].item(namespace, name),
                {"spec": {"suspend": suspend}},
                content_type=kclient.MERGE_PATCH,
            )
            or {}
        )
        self._audit(principal, cluster, "cronjob.suspend" if suspend else "cronjob.resume", "CronJob", namespace, name)
        # Suspension only stops future schedules; Jobs already running are not stopped.
        active = [a.get("name") for a in (updated.get("status") or {}).get("active") or [] if a.get("name")]
        return {"suspend": suspend, "active_jobs": active}

    # ------------------------------------------------------------------ YAML plan / apply

    def apply(
        self,
        principal: Principal,
        cluster_id: uuid.UUID,
        manifest: str,
        *,
        namespace: str,
        dry_run: bool,
        review_id: uuid.UUID | None = None,
        confirm: str = "",
        force_conflicts: bool = False,
        force_confirmation: str = "",
        expected_target: Obj | None = None,
        secret_keys: Obj | None = None,
        edit_mode: str = "apply",
    ) -> Obj:
        from app.modules.workloads.reviews import ApplyReviews

        reviews = ApplyReviews(self)
        if dry_run:
            return reviews.review(
                principal,
                cluster_id,
                manifest,
                namespace,
                force=force_conflicts,
                force_confirmation=force_confirmation,
                expected=expected_target,
                secret_keys=secret_keys,
                edit_mode=edit_mode,
            )
        return reviews.execute(
            principal,
            cluster_id,
            review_id,
            manifest,
            namespace,
            force=force_conflicts,
            confirm=confirm,
            expected=expected_target,
            secret_keys=secret_keys,
            edit_mode=edit_mode,
        )

    # ------------------------------------------------------------------ secrets

    def reveal_secret(self, principal: Principal, cluster_id: uuid.UUID, namespace: str, name: str) -> Obj:
        _check_name(namespace, "namespace")
        _check_name(name, "name")
        cluster, api = self._api(principal, cluster_id)
        secret = kclient.get_json(api, KINDS["secrets"].item(namespace, name))
        values: Obj = {}
        for key, encoded in (secret.get("data") or {}).items():
            raw = base64.b64decode(encoded or "")
            try:
                values[key] = {"text": raw.decode("utf-8"), "binary": False}
            except UnicodeDecodeError:
                values[key] = {"text": encoded, "binary": True}
        self._audit(principal, cluster, "secret.reveal", "Secret", namespace, name, keys=sorted(values))
        return {"values": values}

    # ------------------------------------------------------------------ logs

    def _log_target(
        self,
        api: kclient.ClusterAPI,
        namespace: str,
        pod: str,
        container: str | None,
        uid: str | None,
        *,
        previous: bool,
        exec_target: bool = False,
    ) -> Obj:
        """Resolve exactly the container the user chose, from the Pod's current status.

        Never lets Kubernetes pick a default container, and reports why a log or shell
        cannot exist (no earlier instance, not started yet) instead of an opaque error.
        """
        obj = kclient.get_json(api, KINDS["pods"].item(namespace, pod))
        meta = obj.get("metadata") or {}
        if uid and meta.get("uid") != uid:
            raise ConflictError(
                "This Pod was replaced by a new Pod with the same name; open the current Pod",
                details={"log_state": "replaced"},
            )
        states = summaries.container_states(obj)
        if container is None:
            regular = [row for row in states if row["type"] == "regular"]
            if len(regular) != 1:
                raise ValidationFailedError(
                    "Choose a container: this Pod has more than one", details={"log_state": "choose_container"}
                )
            container = regular[0]["name"]
        chosen = next((row for row in states if row["name"] == container), None)
        if chosen is None:
            raise ValidationFailedError(
                f"Container '{container}' is not part of this Pod", details={"log_state": "unknown_container"}
            )
        if exec_target:
            if chosen["type"] != "regular":
                raise ValidationFailedError(
                    f"Container '{container}' is an {chosen['type']} container; shells open only in regular containers",
                    details={"log_state": "unsupported_container"},
                )
            if chosen["state"] != "running":
                raise InvalidStateError(
                    f"Container '{container}' is not running"
                    + (f" ({chosen['reason']})" if chosen.get("reason") else ""),
                    details={"log_state": "not_running"},
                )
        elif previous and not chosen["previous_logs"]:
            raise InvalidStateError(
                f"Container '{container}' has no previous instance: it has not restarted since this Pod started",
                details={"log_state": "no_previous"},
            )
        elif not previous and not chosen["started"]:
            raise InvalidStateError(
                f"Container '{container}' has not started yet"
                + (f" ({chosen['reason']})" if chosen.get("reason") else "")
                + ", so it has no log",
                details={"log_state": "not_started"},
            )
        return {**chosen, "pod_uid": meta.get("uid")}

    @staticmethod
    def _log_failure(exc: PlatformError) -> PlatformError:
        status = getattr(exc, "http_status", None) or (exc.details or {}).get("http_status")
        if status == 403:
            return PermissionDeniedError(
                "Kubernetes denied reading this container's log", details={"log_state": "denied"}
            )
        if isinstance(exc, kclient.KubernetesAPIError) and not isinstance(exc, kclient.NotFoundInClusterError):
            # Kubernetes' own log errors can name nodes/paths; report the state, not the text.
            return InvalidStateError(
                "Kubernetes could not return this log now; refresh the Pod and try again",
                details={"log_state": "unavailable"},
            )
        return exc

    def logs(
        self,
        principal: Principal,
        cluster_id: uuid.UUID,
        namespace: str,
        pod: str,
        *,
        container: str | None,
        tail: int,
        previous: bool,
        timestamps: bool,
        uid: str | None = None,
    ) -> Obj:
        for value, what in ((namespace, "namespace"), (pod, "pod"), (container, "container")):
            _check_name(value, what)
        _, api = self._api(principal, cluster_id)
        try:
            chosen = self._log_target(api, namespace, pod, container, uid, previous=previous)
            text = kclient.get_text(
                api,
                f"/api/v1/namespaces/{namespace}/pods/{pod}/log",
                {
                    "container": chosen["name"],
                    "tailLines": tail,
                    "previous": "true" if previous else None,
                    "timestamps": "true" if timestamps else None,
                    "limitBytes": MAX_LOG_BYTES,
                },
                timeout=30,
            )
        except PlatformError as exc:
            raise self._log_failure(exc) from None
        if RUNTIME_LOG_GONE.fullmatch(text):
            # Never show the kubelet's message as if the container had written it.
            if previous:
                raise InvalidStateError(
                    f"Kubernetes no longer has the previous instance of container '{chosen['name']}': the container "
                    "runtime removed its log. While a container is stopped, its most recent run is its current log.",
                    details={"log_state": "no_previous"},
                )
            raise InvalidStateError(
                f"Kubernetes could not return the log of container '{chosen['name']}': the container runtime no "
                "longer holds it.",
                details={"log_state": "unavailable"},
            )
        return {
            "text": text,
            "container": chosen["name"],
            "pod_uid": chosen["pod_uid"],
            "truncated": len(text.encode()) >= MAX_LOG_BYTES,
        }

    def follow_logs(
        self,
        principal: Principal,
        cluster_id: uuid.UUID,
        namespace: str,
        pod: str,
        *,
        container: str | None,
        tail: int,
        timestamps: bool = True,
        uid: str | None = None,
    ) -> tuple[Iterator[str], Obj]:
        for value, what in ((namespace, "namespace"), (pod, "pod"), (container, "container")):
            _check_name(value, what)
        _, api = self._api(principal, cluster_id)
        try:
            chosen = self._log_target(api, namespace, pod, container, uid, previous=False)
            lines = kclient.stream_lines(
                api,
                f"/api/v1/namespaces/{namespace}/pods/{pod}/log",
                {
                    "container": chosen["name"],
                    "tailLines": tail,
                    "follow": "true",
                    "timestamps": "true" if timestamps else None,
                },
            )
        except PlatformError as exc:
            raise self._log_failure(exc) from None
        return lines, chosen

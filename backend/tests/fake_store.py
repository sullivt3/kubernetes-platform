"""A generic in-memory Kubernetes API for workload tests (implements ClusterAPI).

Supports: discovery, GET item/collection (label selectors), server-side apply
(including dryRun), merge / strategic-merge / JSON patches, POST, DELETE, the
scale subresource, pod logs, nodes, the ``spec.nodeName`` field selector, the pod
eviction subresource (``pdb_blocked`` simulates PodDisruptionBudgets) and a validation
hook that returns 422.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterator
from typing import Any
from urllib.parse import unquote

from app.modules.kubernetes.client import ConnectionTarget

RESOURCES = {
    "v1": [
        ("namespaces", "Namespace", False),
        ("nodes", "Node", False),
        ("pods", "Pod", True),
        ("services", "Service", True),
        ("configmaps", "ConfigMap", True),
        ("secrets", "Secret", True),
        ("serviceaccounts", "ServiceAccount", True),
        ("events", "Event", True),
        ("persistentvolumes", "PersistentVolume", False),
        ("persistentvolumeclaims", "PersistentVolumeClaim", True),
        ("resourcequotas", "ResourceQuota", True),
        ("limitranges", "LimitRange", True),
    ],
    "velero.io/v1": [
        ("backups", "Backup", True),
        ("restores", "Restore", True),
        ("backupstoragelocations", "BackupStorageLocation", True),
    ],
    "policy/v1": [("poddisruptionbudgets", "PodDisruptionBudget", True)],
    "apps/v1": [
        ("deployments", "Deployment", True),
        ("replicasets", "ReplicaSet", True),
        ("statefulsets", "StatefulSet", True),
        ("daemonsets", "DaemonSet", True),
    ],
    "batch/v1": [("jobs", "Job", True), ("cronjobs", "CronJob", True)],
    "autoscaling/v2": [("horizontalpodautoscalers", "HorizontalPodAutoscaler", True)],
    "networking.k8s.io/v1": [
        ("ingresses", "Ingress", True),
        ("networkpolicies", "NetworkPolicy", True),
    ],
    "discovery.k8s.io/v1": [("endpointslices", "EndpointSlice", True)],
    "storage.k8s.io/v1": [
        ("storageclasses", "StorageClass", False),
        ("csidrivers", "CSIDriver", False),
        ("volumeattachments", "VolumeAttachment", False),
    ],
    "admissionregistration.k8s.io/v1": [
        ("validatingadmissionpolicies", "ValidatingAdmissionPolicy", False),
        ("validatingadmissionpolicybindings", "ValidatingAdmissionPolicyBinding", False),
    ],
    "rbac.authorization.k8s.io/v1": [
        ("roles", "Role", True),
        ("rolebindings", "RoleBinding", True),
        ("clusterroles", "ClusterRole", False),
        ("clusterrolebindings", "ClusterRoleBinding", False),
    ],
    "gateway.networking.k8s.io/v1": [
        ("gatewayclasses", "GatewayClass", False),
        ("gateways", "Gateway", True),
        ("httproutes", "HTTPRoute", True),
        ("referencegrants", "ReferenceGrant", True),
    ],
}


def merge(base: Any, patch: Any) -> Any:
    if isinstance(base, dict) and isinstance(patch, dict):
        result = dict(base)
        for key, value in patch.items():
            if value is None:
                result.pop(key, None)
            else:
                result[key] = merge(base.get(key), value)
        return result
    return copy.deepcopy(patch)


class FakeStore:
    def __init__(self) -> None:
        self.objects: dict[str, dict[str, Any]] = {}
        self.requests: list[tuple[str, str, dict[str, Any]]] = []
        self.logs: dict[str, str] = {}
        self.uid = 0
        self.version = 0
        # "namespace/name" of pods whose eviction a PodDisruptionBudget currently refuses (429).
        self.pdb_blocked: set[str] = set()
        self.put_namespace("default")

    # ------------------------------------------------------------------ helpers

    def factory(self, target: ConnectionTarget) -> FakeStore:
        return self

    def close(self) -> None:
        return None

    @staticmethod
    def path_for(obj: dict[str, Any]) -> str:
        api_version, kind = obj["apiVersion"], obj["kind"]
        plural, namespaced = next((p, n) for p, k, n in RESOURCES[api_version] if k == kind)
        base = "/api/v1" if api_version == "v1" else f"/apis/{api_version}"
        meta = obj["metadata"]
        return (
            f"{base}/namespaces/{meta.get('namespace', 'default')}/{plural}/{meta['name']}"
            if namespaced
            else f"{base}/{plural}/{meta['name']}"
        )

    def put(self, obj: dict[str, Any]) -> dict[str, Any]:
        obj = copy.deepcopy(obj)
        meta = obj.setdefault("metadata", {})
        namespaced_kinds = {k for group in RESOURCES.values() for _, k, n in group if n}
        if obj["kind"] in namespaced_kinds:
            meta.setdefault("namespace", "default")
        self.uid += 1
        meta.setdefault("uid", f"uid-{self.uid}")
        self.version = (
            max(self.version, int(meta["resourceVersion"]) if str(meta.get("resourceVersion", "")).isdecimal() else 0)
            + 1
        )
        meta.setdefault("resourceVersion", str(self.version))
        meta.setdefault("creationTimestamp", "2026-01-01T00:00:00Z")
        meta["generation"] = meta.get("generation", 0) + 1
        self.objects[self.path_for(obj)] = obj
        return obj

    def put_namespace(self, name: str) -> None:
        self.put({"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": name}})

    def _ok(self, obj: Any, status: int = 200) -> tuple[int, bytes]:
        return status, json.dumps(obj).encode()

    def _err(self, status: int, message: str, causes: list[dict[str, str]] | None = None) -> tuple[int, bytes]:
        body: dict[str, Any] = {
            "kind": "Status",
            "message": message,
            "reason": "Invalid" if status == 422 else "NotFound",
        }
        if causes:
            body["details"] = {"causes": causes}
        return status, json.dumps(body).encode()

    def validate(self, obj: dict[str, Any]) -> tuple[int, bytes] | None:
        replicas = (obj.get("spec") or {}).get("replicas")
        if isinstance(replicas, int) and replicas < 0:
            return self._err(
                422,
                f'{obj["kind"]}.apps "{obj["metadata"]["name"]}" is invalid: spec.replicas: Invalid value: {replicas}',
                [
                    {
                        "field": "spec.replicas",
                        "message": "must be greater than or equal to 0",
                        "reason": "FieldValueInvalid",
                    }
                ],
            )
        namespace = (obj.get("metadata") or {}).get("namespace")
        if namespace and obj["kind"] != "Namespace" and f"/api/v1/namespaces/{namespace}" not in self.objects:
            return self._err(404, f'namespaces "{namespace}" not found')
        return None

    # ------------------------------------------------------------------ ClusterAPI

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: Any = None,
        content_type: str = "application/json",
        timeout: float | None = None,
    ) -> tuple[int, bytes]:
        params = params or {}
        payload = json.loads(body) if isinstance(body, bytes) else body
        self.requests.append((method, path, params))
        path = unquote(path)
        if path == "/api/v1" or (path.startswith("/apis/") and path[len("/apis/") :] in RESOURCES):
            group = "v1" if path == "/api/v1" else path[len("/apis/") :]
            return self._ok({"resources": [{"name": p, "kind": k, "namespaced": n} for p, k, n in RESOURCES[group]]})
        if path.endswith("/eviction") and method == "POST":
            pod_path = path[: -len("/eviction")]
            if pod_path not in self.objects:
                return self._err(404, "pod not found")
            meta = self.objects[pod_path]["metadata"]
            if f"{meta['namespace']}/{meta['name']}" in self.pdb_blocked:
                return self._err(429, "Cannot evict pod as it would violate the pod's disruption budget.")
            del self.objects[pod_path]
            return self._ok({"status": "Success"}, 201)
        if path.endswith("/log"):
            return 200, self.logs.get(path, "").encode()
        if path.endswith("/scale"):
            target = path[: -len("/scale")]
            obj = self.objects.get(target)
            if obj is None:
                return self._err(404, "not found")
            if method == "PATCH":
                if any(
                    payload.get("metadata", {}).get(key) not in (None, obj["metadata"].get(key))
                    for key in ("uid", "resourceVersion")
                ):
                    return self._err(409, "precondition failed")
                if params.get("dryRun") != "All":
                    obj["spec"]["replicas"] = payload["spec"]["replicas"]
                    self.version += 1
                    obj["metadata"]["resourceVersion"] = str(self.version)
            return self._ok({"metadata": obj["metadata"], "spec": {"replicas": obj["spec"].get("replicas", 1)}})
        if method == "GET":
            if path in self.objects:
                return self._ok(self.objects[path])
            plurals = {plural for group in RESOURCES.values() for plural, _, _ in group}
            namespaced = re.match(r"^(/api/v1|/apis/[^/]+/[^/]+)/namespaces/([^/]+)/([^/]+)$", path)
            cluster_wide = re.match(r"^(/api/v1|/apis/[^/]+/[^/]+)/([^/]+)$", path)
            if namespaced and namespaced.group(3) in plurals:
                items = [o for q, o in self.objects.items() if q.startswith(path + "/")]
            elif cluster_wide and cluster_wide.group(2) in plurals:
                base, plural = cluster_wide.group(1), cluster_wide.group(2)
                items = [
                    o for q, o in self.objects.items() if q.startswith(base + "/") and q.rsplit("/", 2)[-2] == plural
                ]
            else:
                return self._err(404, "not found")
            selector = params.get("labelSelector")
            if selector:
                wanted = dict(part.split("=", 1) for part in selector.split(","))
                items = [
                    o for o in items if all((o["metadata"].get("labels") or {}).get(k) == v for k, v in wanted.items())
                ]
            field = str(params.get("fieldSelector", ""))
            if field.startswith("involvedObject"):
                items = []
            elif field.startswith("spec.nodeName="):
                items = [o for o in items if (o.get("spec") or {}).get("nodeName") == field.split("=", 1)[1]]
            return self._ok({"items": items, "metadata": {}})
        existing = self.objects.get(path)
        if existing and method in {"PATCH", "PUT", "DELETE"}:
            identity = (
                (payload or {}).get("preconditions" if method == "DELETE" else "metadata", {})
                if isinstance(payload, dict)
                else {}
            )
            if any(
                identity.get(key) not in (None, existing["metadata"].get(key)) for key in ("uid", "resourceVersion")
            ):
                return self._err(409, "precondition failed")
        if method == "PATCH" and content_type == "application/apply-patch+yaml":
            error = self.validate(payload)
            if error:
                return error
            existing = self.objects.get(path)
            result = merge(existing or {}, payload)
            result.setdefault("metadata", {}).setdefault(
                "namespace",
                payload["metadata"].get("namespace")
                or (path.split("/")[path.split("/").index("namespaces") + 1] if "/namespaces/" in path else None),
            )
            if result["metadata"].get("namespace") is None:
                result["metadata"].pop("namespace")
            if params.get("dryRun") == "All":
                return self._ok(result)
            result["metadata"].pop("resourceVersion", None)
            return self._ok(self.put(result))
        if method == "PATCH":
            obj = self.objects.get(path)
            if obj is None:
                return self._err(404, "not found")
            if params.get("dryRun") == "All":
                obj = copy.deepcopy(obj)
            if content_type == "application/json-patch+json":
                for op in payload:
                    if op["op"] == "test":
                        key = op["path"].removeprefix("/metadata/")
                        if obj.get("metadata", {}).get(key) != op["value"]:
                            return self._err(409, "precondition failed")
                        continue
                    assert op["op"] == "replace" and op["path"] == "/spec/template"
                    obj["spec"]["template"] = op["value"]
            else:
                obj.update(merge(obj, payload))
            obj["metadata"]["generation"] = obj["metadata"].get("generation", 1) + 1
            self.version += 1
            obj["metadata"]["resourceVersion"] = str(self.version)
            return self._ok(obj)
        if method == "POST":
            if "/namespaces/" in path:
                payload.setdefault("metadata", {}).setdefault(
                    "namespace", path.split("/")[path.split("/").index("namespaces") + 1]
                )
            if self.path_for(payload) in self.objects:
                return self._err(409, "already exists")
            if params.get("dryRun") == "All":
                return self._ok(copy.deepcopy(payload), 201)
            return self._ok(self.put(payload), 201)
        if method == "PUT":
            if path not in self.objects:
                return self._err(404, "not found")
            if params.get("dryRun") == "All":
                return self._ok(payload)
            payload["metadata"].pop("resourceVersion", None)
            return self._ok(self.put(payload))
        if method == "DELETE":
            if path not in self.objects:
                return self._err(404, "not found")
            # Like Kubernetes: a DeleteOptions body supplies the options and the dryRun query is ignored.
            dry = (
                payload.get("dryRun") == ["All"]
                if isinstance(payload, dict) and payload
                else params.get("dryRun") == "All"
            )
            if not dry:
                del self.objects[path]
            return self._ok({"status": "Success"})
        return self._err(404, "not found")

    def stream(self, path: str, params: dict[str, Any] | None = None) -> Iterator[str]:
        yield from self.logs.get(path, "").splitlines()

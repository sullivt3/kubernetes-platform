"""Cold PVC archives, encrypted off-cluster, and recovery into a fresh namespace.

kubectl transfers bytes through the authenticated Kubernetes exec API. No backup
password, age identity, host path, or service-account token enters helper pods.
"""

from __future__ import annotations

import copy
import hashlib
import io
import ipaddress
import json
import os
import re
import subprocess
import tarfile
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from app.core.errors import InvalidStateError, ValidationFailedError
from app.modules.kubernetes.conversion_service import DEFAULT_IMAGE
from app.modules.observability import runtime

COMPONENTS = {
    "prometheus": "/prometheus",
    "loki": "/var/loki",
    "grafana": "/var/lib/grafana",
    "alloy": "/var/lib/alloy",
}
MARKER = "kplatform.io/observability-recovery"
MAX_ARCHIVE = 4 * runtime.LIMIT + 64 * 1024**2


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def stamp():
    return datetime.now(UTC).isoformat()


def atomic(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)


def run(args, *, stdin=None, stdout=None, timeout=600):
    try:
        inputs = (
            {"input": stdin.getvalue()}
            if isinstance(stdin, io.BytesIO)
            else {"stdin": stdin if stdin is not None else subprocess.DEVNULL}
        )
        result = subprocess.run(
            args,
            **inputs,
            stdout=stdout if stdout is not None else subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=True,
        )
        return result.stdout
    except (OSError, subprocess.SubprocessError):
        raise InvalidStateError(
            "Recovery tool failed; command output withheld. Check tools, access, storage and capacity."
        ) from None


class Kube:
    def __init__(self, config, check=lambda: None):
        self.config, self.check = str(config), check
        self.runtime_source = Path(runtime.__file__).read_text()
        self.report = lambda phase: None
        self.deadline: float | None = None
        self.on_wait = lambda: None

    def command(self, *args, stdin=None, stdout=None, timeout=600):
        self.check()
        check_budget(self)
        if self.deadline is not None:
            timeout = min(timeout, max(0.1, self.deadline - time.monotonic()))
        request_timeout = min(60, timeout)
        return run(
            ["kubectl", "--kubeconfig", self.config, f"--request-timeout={request_timeout}s", *args],
            stdin=stdin,
            stdout=stdout,
            timeout=timeout,
        )

    def get(self, resource, name=None, namespace=None):
        args = ["get", resource] + ([name] if name else []) + (["-n", namespace] if namespace else [])
        value = json.loads(self.command(*args, "-o", "json"))
        if not name:
            items = value.get("items", [])
            if len(items) > 1000 or value.get("metadata", {}).get("continue"):
                raise ValidationFailedError("Recovery requires a complete bounded inventory")
            return items
        return value

    def create(self, obj):
        return json.loads(self.command("create", "-f", "-", "-o", "json", stdin=io.BytesIO(json.dumps(obj).encode())))

    def patch(self, resource, name, ns, patches):
        return json.loads(
            self.command("patch", resource, name, "-n", ns, "--type=json", "-p", json.dumps(patches), "-o", "json")
        )

    def remove(self, resource, name, ns, uid):
        # kubectl delete has no UID-precondition flag: raw API DeleteOptions does.
        group = "/api/v1" if resource in {"pods", "configmaps", "namespaces"} else "/apis/apps/v1"
        path = group + (f"/namespaces/{ns}" if ns else "") + f"/{resource}/{name}"
        self.command(
            "delete",
            "--raw",
            path,
            "-f",
            "-",
            stdin=io.BytesIO(
                json.dumps({"apiVersion": "v1", "kind": "DeleteOptions", "preconditions": {"uid": uid}}).encode()
            ),
        )


def check_budget(k):
    deadline = getattr(k, "deadline", None)
    if deadline is not None and time.monotonic() >= deadline:
        raise InvalidStateError("Recovery time budget expired; accepted resources were retained for investigation")


def wait(k, predicate, seconds=300):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        k.check()
        check_budget(k)
        result = predicate()
        if result:
            return result
        getattr(k, "on_wait", lambda: None)()
        time.sleep(2)
    raise InvalidStateError("Recovery readiness timed out; accepted resources were retained for investigation")


def clean(obj, namespace=None):
    value = copy.deepcopy(obj)
    meta = value["metadata"]
    value["metadata"] = {key: meta[key] for key in ("name", "labels", "annotations") if key in meta}
    value["metadata"].get("annotations", {}).pop("kubectl.kubernetes.io/last-applied-configuration", None)
    value["metadata"].get("annotations", {}).pop(MARKER, None)
    if namespace:
        value["metadata"]["namespace"] = namespace
    value.pop("status", None)
    if value["kind"] == "Service":
        spec = value["spec"]
        for key in ("clusterIP", "clusterIPs", "ipFamilies", "ipFamilyPolicy", "healthCheckNodePort"):
            spec.pop(key, None)
        if spec.get("type", "ClusterIP") != "ClusterIP":
            raise ValidationFailedError("Recovery supports internal ClusterIP services only")
        for port in spec.get("ports", []):
            port.pop("nodePort", None)
    return value


def declared_read_rules(rules):
    forbidden = {"pods/exec", "pods/attach", "pods/portforward", "pods/proxy", "services/proxy"}
    return all(
        not (set(rule.get("verbs", [])) - {"get", "list", "watch"})
        and not rule.get("nonResourceURLs")
        and "*" not in rule.get("apiGroups", [])
        and all(
            "*" not in name and name not in forbidden and name != "secrets" and not name.startswith("secrets/")
            for name in rule.get("resources", [])
        )
        for rule in rules
    )


def rbac_summary(plan):
    rows = [
        {
            "kind": obj["kind"],
            "name": obj["metadata"]["name"],
            **{key: obj[key] for key in ("rules", "subjects", "roleRef") if key in obj},
        }
        for obj in plan["objects"]
        if obj["kind"] in {"Role", "ClusterRole", "RoleBinding", "ClusterRoleBinding"}
    ]
    proxy = any("nodes/proxy" in rule.get("resources", []) for row in rows for rule in row.get("rules", []))
    return {
        "rbac": rows,
        "node_proxy_access": proxy,
        "rbac_notice": "Source monitoring node-proxy access is retained. GET nodes/proxy is powerful kubelet access, "
        "including command execution; review these source grants."
        if proxy
        else "Only the listed source read-verb grants are restored.",
    }


def inventory(k, ns, names):
    namespace = k.get("namespace", ns)
    deps = k.get("deployments", namespace=ns)
    if set(names.values()) != {d["metadata"]["name"] for d in deps} or len(deps) != 4:
        raise ValidationFailedError(
            "Select an isolated namespace containing exactly the four single-replica Deployments"
        )
    for resource in ("statefulsets", "cronjobs", "jobs", "networkpolicies", "resourcequotas", "limitranges"):
        if k.get(resource, namespace=ns):
            raise ValidationFailedError("Additional writers are unsupported in a recovery namespace")
    nodes = {n["metadata"]["name"]: n for n in k.get("nodes")}
    pods = k.get("pods", namespace=ns)
    cms = [cm for cm in k.get("configmaps", namespace=ns) if cm["metadata"]["name"] != "kube-root-ca.crt"]
    secrets = [s for s in k.get("secrets", namespace=ns) if s.get("type") != "kubernetes.io/service-account-token"]
    result = {
        "schema": 1,
        "namespace": ns,
        "namespace_uid": namespace["metadata"]["uid"],
        "namespace_labels": {
            key: value
            for key, value in namespace["metadata"].get("labels", {}).items()
            if key not in {"kubernetes.io/metadata.name", MARKER}
        },
        "host_agents": k.get("daemonsets", namespace=ns),
        "components": {},
        "objects": [],
    }
    for component, name in names.items():
        dep = next(d for d in deps if d["metadata"]["name"] == name)
        dep.update(apiVersion="apps/v1", kind="Deployment")
        spec = dep["spec"]["template"]["spec"]
        containers = spec.get("containers", [])
        if dep["spec"].get("replicas", 1) != 1 or len(containers) != 1 or spec.get("initContainers"):
            raise ValidationFailedError("Only single-container, one-replica Deployments are supported")
        if any(spec.get(v) for v in ("hostNetwork", "hostPID", "hostIPC")) or any(
            v.get("hostPath") for v in spec.get("volumes", [])
        ):
            raise ValidationFailedError("Recovery does not restore host privileges or host paths")
        if component == "prometheus" and "--storage.tsdb.path=/prometheus" not in containers[0].get("args", []):
            raise ValidationFailedError("Prometheus must explicitly store TSDB data under /prometheus")
        if component == "grafana":
            if containers[0].get("envFrom"):
                raise ValidationFailedError(
                    "Indirect Grafana database configuration needs a separate recovery contract"
                )
            for env in containers[0].get("env", []):
                if env["name"] == "GF_PATHS_DATA" and env.get("value") != "/var/lib/grafana":
                    raise ValidationFailedError("Grafana data must remain under its persistent volume")
                if env["name"].startswith("GF_DATABASE_") and (env["name"], env.get("value")) not in {
                    ("GF_DATABASE_TYPE", "sqlite3"),
                    ("GF_DATABASE_PATH", "/var/lib/grafana/grafana.db"),
                    ("GF_DATABASE_PATH", "grafana.db"),
                }:
                    raise ValidationFailedError("Recovery supports only explicit SQLite Grafana database configuration")
        if containers[0].get("securityContext", {}).get("privileged"):
            raise ValidationFailedError("Privileged monitoring containers are unsupported")
        volumes = [v for v in spec.get("volumes", []) if "persistentVolumeClaim" in v]
        if len(volumes) != 1:
            raise ValidationFailedError("Every component requires exactly one persistent data volume")
        volume = volumes[0]
        mounts = [m for m in containers[0].get("volumeMounts", []) if m["name"] == volume["name"]]
        if (
            len(mounts) != 1
            or mounts[0].get("mountPath") != COMPONENTS[component]
            or mounts[0].get("subPath")
            or mounts[0].get("subPathExpr")
        ):
            raise ValidationFailedError("Unexpected persistent mount layout")
        pvc = k.get("pvc", volume["persistentVolumeClaim"]["claimName"], ns)
        if pvc.get("status", {}).get("phase") != "Bound" or pvc["spec"].get("volumeMode", "Filesystem") != "Filesystem":
            raise ValidationFailedError("Recovery requires bound filesystem PVCs")
        pv = k.get("pv", pvc["spec"]["volumeName"])
        active = [
            p
            for p in pods
            if any(
                v.get("persistentVolumeClaim", {}).get("claimName") == pvc["metadata"]["name"]
                for v in p["spec"].get("volumes", [])
            )
            and p.get("status", {}).get("phase") not in {"Succeeded", "Failed"}
        ]
        if len(active) != 1 or not active[0]["spec"].get("nodeName"):
            raise ValidationFailedError("Each source volume must have exactly one scheduled writer")
        node = nodes[active[0]["spec"]["nodeName"]]
        statuses = active[0].get("status", {}).get("containerStatuses", [])
        image_id = next((c.get("imageID", "") for c in statuses if c["name"] == containers[0]["name"]), "")
        image_id = image_id.removeprefix("docker-pullable://").removeprefix("containerd://")
        if image_id.startswith("sha256:"):
            original_image = containers[0]["image"].split("@")[0]
            image_repo = (
                original_image.rsplit(":", 1)[0] if ":" in original_image.rsplit("/", 1)[-1] else original_image
            )
            image_id = image_repo + "@" + image_id
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9./:_-]*@sha256:[a-f0-9]{64}", image_id):
            raise ValidationFailedError("Recovery requires the running image's immutable repository digest")
        result["components"][component] = {
            "deployment": dep,
            "pvc": pvc,
            "pv_uid": pv["metadata"]["uid"],
            "node": node["metadata"]["name"],
            "node_uid": node["metadata"]["uid"],
            "image": image_id,
        }
    # Make recovery prerequisites explicit; no guessed/default volatile WAL locations.
    texts = "\n".join(str(v) for cm in cms for v in cm.get("data", {}).values())
    loki_configs = []
    for cm in cms:
        for text in cm.get("data", {}).values():
            try:
                config = yaml.safe_load(text)
                if isinstance(config, dict) and "schema_config" in config:
                    loki_configs.append(config)
            except yaml.YAMLError:
                pass
    if (
        len(loki_configs) != 1
        or loki_configs[0].get("ingester", {}).get("wal", {}).get("dir") != "/var/loki/wal"
        or not loki_configs[0]["ingester"]["wal"].get("enabled", True)
        or not loki_configs[0]["ingester"]["wal"].get("flush_on_shutdown")
    ):
        raise ValidationFailedError(
            "Loki requires explicit persistent /var/loki/wal and flush_on_shutdown: true before backup"
        )
    if loki_configs[0].get("auth_enabled") is not False or not loki_configs[0].get("common", {}).get("storage", {}).get(
        "filesystem"
    ):
        raise ValidationFailedError("Recovery supports single-tenant Loki with explicit filesystem storage")
    if any("grafana.ini" in cm.get("data", {}) for cm in cms):
        raise ValidationFailedError(
            "Custom Grafana INI configuration needs a separate database-layout recovery contract"
        )
    alloy = result["components"]["alloy"]["deployment"]["spec"]["template"]["spec"]["containers"][0]
    if "--storage.path=/var/lib/alloy" not in alloy.get("args", []) or "loki.source" not in texts:
        raise ValidationFailedError("Alloy must persist its collector state under /var/lib/alloy")
    resources = [
        ("configmaps", "v1", "ConfigMap"),
        ("secrets", "v1", "Secret"),
        ("services", "v1", "Service"),
        ("serviceaccounts", "v1", "ServiceAccount"),
        ("roles", "rbac.authorization.k8s.io/v1", "Role"),
        ("rolebindings", "rbac.authorization.k8s.io/v1", "RoleBinding"),
    ]
    for resource, version, kind in resources:
        values = (
            cms if resource == "configmaps" else secrets if resource == "secrets" else k.get(resource, namespace=ns)
        )
        for obj in values:
            obj.update(apiVersion=version, kind=kind)
            if resource == "serviceaccounts":
                obj.pop("secrets", None)
                if obj["metadata"]["name"] == "default":
                    continue
            if kind == "Role" and not declared_read_rules(obj.get("rules", [])):
                raise ValidationFailedError("Recovery restores only explicit read-only monitoring RBAC")
            result["objects"].append(clean(obj, ns))
    # Copy only cluster bindings that grant this namespace's monitoring accounts access.
    accounts = {o["metadata"]["name"] for o in result["objects"] if o["kind"] == "ServiceAccount"}
    bindings = k.get("clusterrolebindings")
    for binding in bindings:
        subjects = binding.get("subjects", [])
        selected = [
            s
            for s in subjects
            if s.get("kind") == "ServiceAccount" and s.get("namespace") == ns and s.get("name") in accounts
        ]
        if not selected:
            continue
        role = k.get("clusterrole", binding["roleRef"]["name"])
        if not declared_read_rules(role.get("rules", [])):
            raise ValidationFailedError("Cluster monitoring RBAC exceeds the read-only recovery contract")
        role.update(apiVersion="rbac.authorization.k8s.io/v1", kind="ClusterRole")
        binding.update(apiVersion="rbac.authorization.k8s.io/v1", kind="ClusterRoleBinding", subjects=selected)
        result["objects"].extend([clean(role), clean(binding)])
    unique = {}
    for obj in result["objects"]:
        key = (obj["apiVersion"], obj["kind"], obj["metadata"].get("namespace"), obj["metadata"]["name"])
        unique[key] = obj
    result["objects"] = list(unique.values())
    for obj in result["objects"]:
        if obj["kind"] == "ClusterRole" and obj.get("aggregationRule"):
            raise ValidationFailedError("Aggregated RBAC is unsupported during recovery")
        if obj["kind"] == "RoleBinding" and any(
            s.get("kind") != "ServiceAccount" or s.get("namespace", ns) != ns or s.get("name") not in accounts
            for s in obj.get("subjects", [])
        ):
            raise ValidationFailedError("Recovery binds only monitoring service accounts in the recovered namespace")
        if obj["kind"] == "RoleBinding" and obj["roleRef"]["kind"] == "ClusterRole":
            raise ValidationFailedError("Namespace bindings to external ClusterRoles need a separate recovery contract")
    if len(json.dumps(result)) > 8 * 1024**2:
        raise ValidationFailedError("Recovery configuration exceeds the bounded archive contract")
    return result


def source_bindings(k, plan):
    for part in plan["components"].values():
        pvc = k.get("pvc", part["pvc"]["metadata"]["name"], plan["namespace"])
        if (
            pvc["metadata"]["uid"] != part["pvc"]["metadata"]["uid"]
            or pvc["spec"]["volumeName"] != part["pvc"]["spec"]["volumeName"]
        ):
            raise InvalidStateError("Source volume changed during backup")
        if k.get("node", part["node"])["metadata"]["uid"] != part["node_uid"]:
            raise InvalidStateError("Source node changed during backup")
        if k.get("pv", pvc["spec"]["volumeName"])["metadata"]["uid"] != part["pv_uid"]:
            raise InvalidStateError("Source PV changed during backup")


def no_other_writers(k, plan, token):
    claims = {part["pvc"]["metadata"]["name"] for part in plan["components"].values()}
    for pod in k.get("pods", namespace=plan["namespace"]):
        mounts = [
            v for v in pod["spec"].get("volumes", []) if v.get("persistentVolumeClaim", {}).get("claimName") in claims
        ]
        if mounts and not (
            pod["metadata"].get("labels", {}).get(MARKER) == token
            and pod["metadata"]["name"].startswith("kp-recovery-")
            and all(v["persistentVolumeClaim"].get("readOnly") for v in mounts)
        ):
            raise InvalidStateError("Another Pod mounted a source volume during its reviewed pause")


def unchanged(k, plan):
    for component in plan["components"].values():
        current = k.get("deployment", component["deployment"]["metadata"]["name"], plan["namespace"])
        original = component["deployment"]
        if current["metadata"]["uid"] != original["metadata"]["uid"] or digest(current["spec"]) != digest(
            original["spec"]
        ):
            raise InvalidStateError("Source Deployment changed since review")
        pvc = k.get("pvc", component["pvc"]["metadata"]["name"], plan["namespace"])
        if (
            pvc["metadata"]["uid"] != component["pvc"]["metadata"]["uid"]
            or pvc["spec"]["volumeName"] != component["pvc"]["spec"]["volumeName"]
        ):
            raise InvalidStateError("Source volume changed since review")
    # Re-read Secrets/configuration too; snapshots must match their frozen review.
    live = inventory(
        k, plan["namespace"], {c: v["deployment"]["metadata"]["name"] for c, v in plan["components"].items()}
    )
    if digest(live["objects"]) != digest(plan["objects"]):
        raise InvalidStateError("Monitoring configuration changed since review")


def helper_program():
    # PID 1 ignores default SIGTERM handling; install an explicit clean exit.
    return (
        "import signal,sys,time;signal.signal(signal.SIGTERM,lambda *_:sys.exit(0));"
        "print('kplatform recovery helper ready',flush=True);time.sleep(900)"
    )


def placement(node):
    # Keep the scheduler involved for WaitForFirstConsumer PVCs; bind the reviewed
    # metadata.name, independently of mutable/non-unique hostname labels.
    return {
        "nodeAffinity": {
            "requiredDuringSchedulingIgnoredDuringExecution": {
                "nodeSelectorTerms": [{"matchFields": [{"key": "metadata.name", "operator": "In", "values": [node]}]}]
            }
        }
    }


@contextmanager
def helper(k, ns, pvc, node, token, *, write=False):
    name = "kp-recovery-" + uuid.uuid4().hex[:12]
    cm = k.create(
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {"name": name, "namespace": ns, "labels": {MARKER: token}},
            "immutable": True,
            "data": {"runtime.py": k.runtime_source},
        }
    )
    pod = None
    try:
        spec: dict[str, Any] = {
            "affinity": placement(node),
            "tolerations": [{"operator": "Exists", "effect": "NoSchedule"}],
            "automountServiceAccountToken": False,
            "restartPolicy": "Never",
            "activeDeadlineSeconds": 900,
            "terminationGracePeriodSeconds": 10,
            "securityContext": {"seccompProfile": {"type": "RuntimeDefault"}},
            "containers": [
                {
                    "name": "transfer",
                    "image": DEFAULT_IMAGE,
                    "command": [
                        "python",
                        "-c",
                        helper_program(),
                    ],
                    "resources": {
                        "requests": {"cpu": "10m", "memory": "32Mi"},
                        "limits": {"cpu": "1", "memory": "256Mi"},
                    },
                    "securityContext": {
                        "runAsUser": 0,
                        "readOnlyRootFilesystem": True,
                        "allowPrivilegeEscalation": False,
                        "capabilities": {
                            "drop": ["ALL"],
                            "add": ["CHOWN", "DAC_OVERRIDE", "FOWNER"] if write else ["DAC_OVERRIDE"],
                        },
                    },
                    "volumeMounts": [
                        {"name": "data", "mountPath": "/data", "readOnly": not write},
                        {"name": "runtime", "mountPath": "/runtime", "readOnly": True},
                    ],
                }
            ],
            "volumes": [
                {"name": "data", "persistentVolumeClaim": {"claimName": pvc, "readOnly": not write}},
                {"name": "runtime", "configMap": {"name": name}},
            ],
        }
        if not pvc:
            spec["volumes"] = [v for v in spec["volumes"] if v["name"] != "data"]
            spec["containers"][0]["volumeMounts"] = [
                v for v in spec["containers"][0]["volumeMounts"] if v["name"] != "data"
            ]
        pod = k.create(
            {
                "apiVersion": "v1",
                "kind": "Pod",
                "metadata": {"name": name, "namespace": ns, "labels": {MARKER: token}},
                "spec": spec,
            }
        )
        wait(k, lambda: k.get("pod", name, ns).get("status", {}).get("phase") == "Running")
        yield name
    finally:
        # Cleanup must work after cancellation/revocation without performing new writes to data.
        cleanup = Kube(k.config)
        if pod:
            k.report("cleaning_helper_pod")
            cleanup.remove("pods", name, ns, pod["metadata"]["uid"])
            wait(
                cleanup,
                lambda: (
                    not any(p["metadata"]["uid"] == pod["metadata"]["uid"] for p in cleanup.get("pods", namespace=ns))
                ),
            )
        k.report("cleaning_helper_config")
        cleanup.remove("configmaps", name, ns, cm["metadata"]["uid"])


def cleanup_helpers(k, ns, token):
    cleanup = Kube(k.config)
    for resource in ("pods", "configmaps"):
        for obj in cleanup.get(resource, namespace=ns):
            if obj["metadata"].get("labels", {}).get(MARKER) == token and obj["metadata"]["name"].startswith(
                "kp-recovery-"
            ):
                cleanup.remove(resource, obj["metadata"]["name"], ns, obj["metadata"]["uid"])
    wait(
        cleanup,
        lambda: (
            not any(p["metadata"].get("labels", {}).get(MARKER) == token for p in cleanup.get("pods", namespace=ns))
        ),
    )


def resume(k, plan, token):
    errors = []
    # Resume even when the requesting session was cancelled/revoked; restore only our pause.
    cleanup = Kube(k.config)
    for part in plan["components"].values():
        original = part["deployment"]
        try:
            current = cleanup.get("deployment", original["metadata"]["name"], plan["namespace"])
            if current["metadata"].get("annotations", {}).get(MARKER) != token:
                continue
            if (
                current["metadata"]["uid"] != original["metadata"]["uid"]
                or current["spec"].get("replicas") != 0
                or current["spec"]["template"] != original["spec"]["template"]
            ):
                raise ValueError("Source changed")
            cleanup.patch(
                "deployment",
                original["metadata"]["name"],
                plan["namespace"],
                [
                    {
                        "op": "test",
                        "path": "/metadata/resourceVersion",
                        "value": current["metadata"]["resourceVersion"],
                    },
                    {"op": "replace", "path": "/spec/replicas", "value": 1},
                    {"op": "remove", "path": "/metadata/annotations/" + MARKER.replace("/", "~1")},
                ],
            )
        except Exception:
            errors.append(original["metadata"]["name"])
    if errors:
        raise InvalidStateError("Guarded source resume needs manual attention: " + ", ".join(errors))


def backup(k, plan, root, recipient, token, scope):
    root = Path(root)
    archive = root / (token + ".age")
    public = root / (token + ".json")
    if archive.exists() and public.exists():
        return json.loads(public.read_text())
    stage = root / ("working-" + token)
    if stage.exists():
        cleanup_helpers(k, plan["namespace"], token)
        resume(k, plan, token)
        raise InvalidStateError(
            "Interrupted backup resumed its owned source pause. Review a new backup; private staging was retained."
        )
    unchanged(k, plan)
    stage.mkdir(mode=0o700, parents=True)
    atomic(stage / "pause-state.json", {"token": token, "plan": plan, "scope": scope})
    bundle = copy.deepcopy(plan)
    bundle.update(
        scope=scope,
        backup_id=token,
        data_at=stamp(),
        runtime_sha256=hashlib.sha256(k.runtime_source.encode()).hexdigest(),
        transfers={},
    )
    try:
        endpoints = {}
        for component, part in plan["components"].items():
            labels = part["deployment"]["spec"]["template"]["metadata"]["labels"]
            candidates = [
                o
                for o in plan["objects"]
                if o["kind"] == "Service"
                and o["spec"].get("selector")
                and all(labels.get(key) == value for key, value in o["spec"]["selector"].items())
            ]
            if len(candidates) != 1:
                raise ValidationFailedError(
                    "Each component needs exactly one internal Service for historical verification"
                )
            svc = candidates[0]
            endpoints[component] = "http://" + svc["metadata"]["name"] + ":" + str(svc["spec"]["ports"][0]["port"])
        contract = {"endpoints": endpoints, "selector": '{namespace="' + plan["namespace"] + '"}'}
        with helper(k, plan["namespace"], None, plan["components"]["prometheus"]["node"], token) as pod:
            bundle["probes"] = json.loads(
                k.command(
                    "exec",
                    "-i",
                    "-n",
                    plan["namespace"],
                    pod,
                    "--",
                    "python",
                    "/runtime/runtime.py",
                    "probe",
                    stdin=io.BytesIO(json.dumps(contract).encode()),
                )
            )
        for component in ("alloy", "prometheus", "loki", "grafana"):
            part = plan["components"][component]
            original = k.get("deployment", part["deployment"]["metadata"]["name"], plan["namespace"])
            if original["metadata"]["uid"] != part["deployment"]["metadata"]["uid"] or digest(
                original["spec"]
            ) != digest(part["deployment"]["spec"]):
                raise InvalidStateError("Source changed before its reviewed pause")
            annotations = {**original["metadata"].get("annotations", {}), MARKER: token}
            k.patch(
                "deployment",
                original["metadata"]["name"],
                plan["namespace"],
                [
                    {
                        "op": "test",
                        "path": "/metadata/resourceVersion",
                        "value": original["metadata"]["resourceVersion"],
                    },
                    {"op": "test", "path": "/spec/replicas", "value": 1},
                    {"op": "replace", "path": "/spec/replicas", "value": 0},
                    {"op": "add", "path": "/metadata/annotations", "value": annotations},
                ],
            )
            claim = part["pvc"]["metadata"]["name"]
            wait(
                k,
                lambda claim=claim: (
                    not any(
                        v.get("persistentVolumeClaim", {}).get("claimName") == claim
                        for p in k.get("pods", namespace=plan["namespace"])
                        for v in p["spec"].get("volumes", [])
                    )
                ),
            )
        claims = {v["pvc"]["metadata"]["name"] for v in plan["components"].values()}
        wait(
            k,
            lambda: (
                not any(
                    v.get("persistentVolumeClaim", {}).get("claimName") in claims
                    for p in k.get("pods", namespace=plan["namespace"])
                    for v in p["spec"].get("volumes", [])
                )
            ),
        )
        for component, part in plan["components"].items():
            source_bindings(k, plan)
            no_other_writers(k, plan, token)
            path = stage / (component + ".tar")
            with (
                helper(k, plan["namespace"], part["pvc"]["metadata"]["name"], part["node"], token) as pod,
                path.open("wb") as output,
            ):
                k.command(
                    "exec", "-n", plan["namespace"], pod, "--", "python", "/runtime/runtime.py", "export", stdout=output
                )
            source_bindings(k, plan)
            no_other_writers(k, plan, token)
            if path.stat().st_size > runtime.LIMIT + 256 * 1024**2:
                raise InvalidStateError("PVC archive exceeds transfer limit")
            with tarfile.open(path) as tar:
                if component == "grafana" and not any(m.name == "grafana.db" and m.isfile() for m in tar.getmembers()):
                    raise ValidationFailedError("Grafana backup requires its SQLite database on the selected PVC")
                manifest_stream = tar.extractfile(runtime.MANIFEST)
                if manifest_stream is None:
                    raise InvalidStateError("Missing PVC transfer manifest")
                summary = json.load(manifest_stream)
            bundle["transfers"][component] = {**summary, "archive_sha256": file_hash(path)}
        source_bindings(k, plan)
        no_other_writers(k, plan, token)
        # A concurrent rollout/scale invalidates a cold backup.
        for part in plan["components"].values():
            dep = k.get("deployment", part["deployment"]["metadata"]["name"], plan["namespace"])
            if (
                dep["metadata"]["uid"] != part["deployment"]["metadata"]["uid"]
                or dep["spec"].get("replicas") != 0
                or dep["spec"]["template"] != part["deployment"]["spec"]["template"]
                or dep["metadata"].get("annotations", {}).get(MARKER) != token
            ):
                raise InvalidStateError("Source changed while quiesced")
        atomic(stage / "bundle.json", bundle)
        with tarfile.open(stage / "bundle.tar", "w") as tar:
            for name in ["bundle.json", *[c + ".tar" for c in COMPONENTS]]:
                tar.add(stage / name, arcname=name, recursive=False)
        k.check()
        with (stage / "bundle.tar").open("rb") as source, (stage / "archive.age").open("wb") as out:
            run(["age", "-r", recipient], stdin=source, stdout=out)
        summary = {
            "id": token,
            **scope,
            "namespace": plan["namespace"],
            "data_at": bundle["data_at"],
            "created_at": stamp(),
            "bytes": (stage / "archive.age").stat().st_size,
            "sha256": file_hash(stage / "archive.age"),
            "components": {
                c: {k: v for k, v in s.items() if k != "archive_sha256"} for c, s in bundle["transfers"].items()
            },
            "status": "complete",
        }
        # Resume is part of success, not merely a best-effort finally block.
        resume(k, plan, token)
        wait(
            k,
            lambda: all(
                d.get("status", {}).get("availableReplicas", 0) == 1
                for d in k.get("deployments", namespace=plan["namespace"])
            ),
        )
        os.replace(stage / "archive.age", archive)
        atomic(public, summary)
        import shutil

        shutil.rmtree(stage)
        return summary
    except BaseException:
        cleanup_helpers(k, plan["namespace"], token)
        resume(k, plan, token)
        raise


def file_hash(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def unpack(archive, identity, stage):
    if archive.stat().st_size > MAX_ARCHIVE + 64 * 1024**2:
        raise ValidationFailedError("Encrypted archive exceeds supported size")
    target = stage / "bundle.tar"
    with archive.open("rb") as source, target.open("wb") as out:
        run(["age", "-d", "-i", str(identity)], stdin=source, stdout=out)
    if target.stat().st_size > MAX_ARCHIVE:
        raise ValidationFailedError("Recovery archive exceeds supported size")
    with tarfile.open(target) as tar:
        members = tar.getmembers()
        allowed = {"bundle.json", *[c + ".tar" for c in COMPONENTS]}
        if len(members) != 5 or {m.name for m in members} != allowed or not all(m.isfile() for m in members):
            raise ValidationFailedError("Unsupported recovery bundle")
        for member in members:
            if member.size > (8 * 1024**2 if member.name == "bundle.json" else runtime.LIMIT + 256 * 1024**2):
                raise ValidationFailedError("Oversized recovery component")
            with (stage / member.name).open("wb") as output:
                import shutil

                incoming = tar.extractfile(member)
                if incoming is None:
                    raise ValidationFailedError("Missing recovery component")
                shutil.copyfileobj(incoming, output, 1024 * 1024)
    bundle = json.loads((stage / "bundle.json").read_text())
    if (
        bundle.get("schema") != 1
        or set(bundle.get("components", {})) != set(COMPONENTS)
        or set(bundle.get("transfers", {})) != set(COMPONENTS)
    ):
        raise ValidationFailedError("Unsupported recovery schema")
    for component in COMPONENTS:
        if file_hash(stage / (component + ".tar")) != bundle["transfers"][component]["archive_sha256"]:
            raise ValidationFailedError("Recovery component integrity failed")
    return bundle


def offline_environment(container):
    values = {
        "GF_PLUGINS_PREINSTALL_DISABLED": "true",
        "GF_PLUGINS_PREINSTALL_AUTO_UPDATE": "false",
        "GF_PLUGINS_PUBLIC_KEY_RETRIEVAL_DISABLED": "true",
        "GF_ANALYTICS_CHECK_FOR_UPDATES": "false",
        "GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES": "false",
    }
    container["env"] = [env for env in container.get("env", []) if env["name"] not in values]
    container["env"].extend({"name": key, "value": value} for key, value in values.items())


def namespace_manifest(bundle, namespace, token):
    labels = {
        key: value
        for key, value in bundle.get("namespace_labels", {}).items()
        if key not in {"kubernetes.io/metadata.name", MARKER}
    }
    return {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {"name": namespace, "labels": {**labels, MARKER: token}},
    }


def restore(k, bundle, stage, namespace, node, storage_class, token, *, offline_grafana=True, timeout_seconds=600):
    started = time.monotonic()
    target_node = k.get("node", node)
    if target_node["metadata"]["uid"] in {p["node_uid"] for p in bundle["components"].values()}:
        raise ValidationFailedError("Restore must use replacement node/storage, not the source node")
    # Never adopt an existing namespace, including a partial previous restore.
    k.report("creating_replacement_namespace")
    created = k.create(namespace_manifest(bundle, namespace, token))
    for component, part in bundle["components"].items():
        k.report("restoring_" + component + "_volume")
        spec = part["pvc"]["spec"]
        pvc = k.create(
            {
                "apiVersion": "v1",
                "kind": "PersistentVolumeClaim",
                "metadata": {
                    "name": part["pvc"]["metadata"]["name"],
                    "namespace": namespace,
                    "labels": {MARKER: token},
                },
                "spec": {
                    "accessModes": spec["accessModes"],
                    "storageClassName": storage_class,
                    "resources": {"requests": {"storage": spec["resources"]["requests"]["storage"]}},
                },
            }
        )
        with (
            helper(k, namespace, pvc["metadata"]["name"], node, token, write=True) as pod,
            (stage / (component + ".tar")).open("rb") as source,
        ):
            bound = k.get("pvc", pvc["metadata"]["name"], namespace)
            pv = k.get("pv", bound["spec"]["volumeName"])
            if pv["metadata"]["uid"] in {part["pv_uid"] for part in bundle["components"].values()}:
                raise InvalidStateError("Replacement storage reused a source PV identity")
            summary = json.loads(
                k.command(
                    "exec", "-i", "-n", namespace, pod, "--", "python", "/runtime/runtime.py", "restore", stdin=source
                )
            )
            if any(
                summary.get(key) != value
                for key, value in bundle["transfers"][component].items()
                if key in {"digest", "files", "bytes"}
            ):
                raise InvalidStateError("Replacement volume digest differs")
            part["verified"] = summary
    collection_since = int(time.time())
    k.report("restoring_configuration")
    role_names = {
        o["metadata"]["name"]: "kp-recovered-" + token[:12] + "-" + str(i)
        for i, o in enumerate(bundle["objects"])
        if o["kind"] == "ClusterRole"
    }
    objects = sorted(
        bundle["objects"],
        key=lambda o: {"ServiceAccount": 0, "ClusterRole": 1, "Role": 1, "ClusterRoleBinding": 2, "RoleBinding": 2}.get(
            o["kind"], 3
        ),
    )
    for original in objects:
        obj = clean(original, None if original["kind"].startswith("Cluster") else namespace)
        kind = obj["kind"]
        if kind == "ClusterRole":
            obj["metadata"]["name"] = role_names[original["metadata"]["name"]]
        if kind == "ClusterRoleBinding":
            obj["metadata"]["name"] = "kp-recovered-" + token[:12] + "-" + digest(original)[:8]
            obj["roleRef"]["name"] = role_names[obj["roleRef"]["name"]]
        for subject in obj.get("subjects", []):
            if subject.get("kind") == "ServiceAccount" and subject.get("namespace") == bundle["namespace"]:
                subject["namespace"] = namespace
        if kind == "ConfigMap":
            obj["data"] = {
                key: value.replace("." + bundle["namespace"] + ".svc", "." + namespace + ".svc")
                .replace('"' + bundle["namespace"] + '"', '"' + namespace + '"')
                .replace("'" + bundle["namespace"] + "'", "'" + namespace + "'")
                for key, value in obj.get("data", {}).items()
            }
        obj["metadata"].setdefault("labels", {})[MARKER] = token
        k.create(obj)
    k.report("starting_workloads")
    for component, part in bundle["components"].items():
        obj = clean(part["deployment"], namespace)
        obj["spec"]["template"]["spec"]["containers"][0]["image"] = part["image"]
        if offline_grafana and component == "grafana":
            offline_environment(obj["spec"]["template"]["spec"]["containers"][0])
        obj["spec"]["template"]["spec"].pop("nodeSelector", None)
        # Source topology restrictions cannot point at a lost node or unavailable zone.
        obj["spec"]["template"]["spec"]["affinity"] = placement(node)
        obj["spec"]["template"]["spec"].pop("nodeName", None)
        obj["metadata"].setdefault("labels", {})[MARKER] = token
        k.create(obj)
    k.report("waiting_for_workloads")
    wait(
        k,
        lambda: all(
            d.get("status", {}).get("availableReplicas", 0) == 1
            and d.get("status", {}).get("observedGeneration", 0) >= d["metadata"]["generation"]
            for d in k.get("deployments", namespace=namespace)
        ),
        timeout_seconds,
    )
    endpoints, _ = resolved_endpoints(k, bundle, namespace, token)
    k.report("historical_and_live_queries")
    with helper(k, namespace, bundle["components"]["grafana"]["pvc"]["metadata"]["name"], node, token) as pod:
        verification = run_probes(
            k,
            namespace,
            pod,
            {
                **bundle["probes"],
                "endpoints": endpoints,
                "target_namespace": namespace,
                "collection_since": collection_since,
            },
        )
        k.report("verifying_dashboard_identity")
        grafana = verify_grafana(k, namespace, pod, source_dashboard_uids(stage))
    check_budget(k)
    age = (datetime.now(UTC) - datetime.fromisoformat(bundle["data_at"])).total_seconds()
    return {
        "namespace": namespace,
        "namespace_uid": created["metadata"]["uid"],
        "backup_id": bundle["backup_id"],
        "rpo_seconds": round(age),
        "restore_seconds": round(time.monotonic() - started),
        "components": {c: p["verified"] for c, p in bundle["components"].items()},
        "status": "verified",
        "historical_metrics": True,
        "historical_logs": True,
        "fresh_collection": verification["fresh_collection"],
        "fresh_logs": verification["fresh_logs"],
        "grafana_health": "ok",
        "grafana_health_latency_ms": verification.get("grafana_health_latency_ms"),
        "grafana": grafana,
        "cutover": "Not changed; recovered services were verified before any manual connection cutover.",
    }


def run_probes(k, namespace, pod, contract):
    code = (
        "import json,sys,urllib.error;sys.path.insert(0,'/runtime');import runtime;"
        "contract=json.load(sys.stdin)\n"
        "try: print(json.dumps({'ok':True,'result':runtime.probe(contract)}))\n"
        "except Exception as error:\n"
        " reason=str(error) if isinstance(error,ValueError) and str(error) in "
        "{'Historical recovery probe differs','Historical metric probe has no samples',"
        "'Historical log probe has no lines','Grafana database unhealthy','Collection has not resumed',"
        "'Log collection has not resumed in the replacement namespace'} else 'Service query unavailable'\n"
        " print(json.dumps({'ok':False,'reason':reason,'fault':type(error).__name__,"
        "'http_status':getattr(error,'code',None),"
        "'network_fault':type(getattr(error,'reason',None)).__name__}))"
    )
    for attempt in range(3):
        k.check()
        response = json.loads(
            k.command(
                "exec",
                "-i",
                "-n",
                namespace,
                pod,
                "--",
                "python",
                "-c",
                code,
                stdin=io.BytesIO(json.dumps(contract).encode()),
            )
        )
        if response.get("ok"):
            return response["result"]
        if response.get("reason") != "Service query unavailable" or attempt == 2:
            fault = (
                response.get("fault")
                if response.get("fault")
                in {
                    "HTTPError",
                    "URLError",
                    "TimeoutError",
                    "ValueError",
                    "KeyError",
                    "AttributeError",
                    "NameError",
                    "TypeError",
                    "PermissionError",
                    "ConnectionRefusedError",
                }
                else "ProbeError"
            )
            raise InvalidStateError(
                "Recovery verification failed: " + response.get("reason", "check failed") + " (" + fault + ")"
            )
        time.sleep(2)
    raise InvalidStateError("Recovery verification did not complete")


def resolved_endpoints(k, bundle, namespace, owner):
    endpoints, identities = {}, {}
    for component, base in bundle["probes"]["endpoints"].items():
        parsed = urlsplit(base)
        service = k.get("service", parsed.hostname, namespace)
        labels = bundle["components"][component]["deployment"]["spec"]["template"]["metadata"]["labels"]
        if (
            service["metadata"].get("labels", {}).get(MARKER) != owner
            or not service["spec"].get("selector")
            or not all(labels.get(key) == value for key, value in service["spec"]["selector"].items())
        ):
            raise InvalidStateError("Recovery Service ownership or routing differs")
        if parsed.port not in {p["port"] for p in service["spec"].get("ports", [])}:
            raise InvalidStateError("Recovery Service port differs")
        address = ipaddress.ip_address(service["spec"]["clusterIP"])
        host = "[" + str(address) + "]" if address.version == 6 else str(address)
        endpoints[component] = "http://" + host + ":" + str(parsed.port)
        identities[component] = {"uid": service["metadata"]["uid"], "routing": digest(service["spec"])}
    return endpoints, identities


def retained_identity(k, bundle, namespace, node, owner):
    ns = k.get("namespace", namespace)
    if ns["metadata"].get("labels", {}).get(MARKER) != owner:
        raise InvalidStateError("Namespace is not owned by the selected restore")
    deployments = k.get("deployments", namespace=namespace)
    if {d["metadata"]["name"] for d in deployments} != {
        p["deployment"]["metadata"]["name"] for p in bundle["components"].values()
    }:
        raise InvalidStateError("Retained restore workload inventory differs")
    result = {
        "namespace_uid": ns["metadata"]["uid"],
        "node_uid": k.get("node", node)["metadata"]["uid"],
        "deployments": {},
        "volumes": {},
    }
    if result["node_uid"] in {p["node_uid"] for p in bundle["components"].values()}:
        raise InvalidStateError("Retained restore is on a source node")
    result["services"] = resolved_endpoints(k, bundle, namespace, owner)[1]
    for component, part in bundle["components"].items():
        dep = next(d for d in deployments if d["metadata"]["name"] == part["deployment"]["metadata"]["name"])
        if (
            dep["metadata"].get("labels", {}).get(MARKER) != owner
            or dep["spec"]["template"]["spec"]["containers"][0]["image"] != part["image"]
        ):
            raise InvalidStateError("Retained restore image or ownership differs")
        result["deployments"][component] = {"uid": dep["metadata"]["uid"], "spec": digest(dep["spec"])}
        pvc = k.get("pvc", part["pvc"]["metadata"]["name"], namespace)
        if pvc["metadata"].get("labels", {}).get(MARKER) != owner or pvc.get("status", {}).get("phase") != "Bound":
            raise InvalidStateError("Retained restore volume ownership differs")
        pv = k.get("pv", pvc["spec"]["volumeName"])
        if pv["metadata"]["uid"] in {p["pv_uid"] for p in bundle["components"].values()}:
            raise InvalidStateError("Retained restore reused source storage")
        result["volumes"][component] = {"uid": pvc["metadata"]["uid"], "pv_uid": pv["metadata"]["uid"]}
    return result


def source_dashboard_uids(stage):
    import sqlite3

    with tarfile.open(stage / "grafana.tar") as archive:
        for name in ("grafana.db", "grafana.db-wal", "grafana.db-shm"):
            try:
                member = archive.getmember(name)
            except KeyError:
                continue
            if not member.isfile() or member.size > runtime.LIMIT:
                raise ValidationFailedError("Unsupported Grafana database archive")
            with (stage / name).open("wb") as output:
                incoming = archive.extractfile(member)
                if incoming is None:
                    raise ValidationFailedError("Missing database bytes")
                import shutil

                shutil.copyfileobj(incoming, output, 1024 * 1024)
    connection = sqlite3.connect(f"file:{stage / 'grafana.db'}?mode=ro", uri=True)
    try:
        rows = sorted(runtime.dashboard_uids(connection))
        if len(rows) > 10000:
            raise ValidationFailedError("Dashboard inventory exceeds recovery limits")
        return rows
    finally:
        connection.close()


def verify_retained(k, bundle, stage, namespace, node, owner, expected, token, collection_since):
    k.report("checking_retained_identities")
    if retained_identity(k, bundle, namespace, node, owner) != expected:
        raise InvalidStateError("Retained restore changed since verification review")
    wait(
        k,
        lambda: all(
            d.get("status", {}).get("availableReplicas") == 1 for d in k.get("deployments", namespace=namespace)
        ),
    )
    endpoints, _ = resolved_endpoints(k, bundle, namespace, owner)
    k.report("historical_and_live_queries")
    with helper(k, namespace, None, node, token) as pod:
        report = run_probes(
            k,
            namespace,
            pod,
            {
                **bundle["probes"],
                "endpoints": endpoints,
                "target_namespace": namespace,
                "collection_since": collection_since,
            },
        )
    k.report("reading_archived_dashboard_ids")
    uids = source_dashboard_uids(stage)
    k.report("checking_live_grafana_database")
    with helper(k, namespace, bundle["components"]["grafana"]["pvc"]["metadata"]["name"], node, token) as pod:
        sqlite = verify_grafana(k, namespace, pod, uids)
    if retained_identity(k, bundle, namespace, node, owner) != expected:
        raise InvalidStateError("Retained restore changed during verification")
    return {
        "status": "verified",
        "historical_metrics": True,
        "historical_logs": True,
        "fresh_collection": report["fresh_collection"],
        "fresh_logs": report["fresh_logs"],
        "grafana": sqlite,
        "grafana_health_latency_ms": report.get("grafana_health_latency_ms"),
        "namespace": namespace,
        "namespace_uid": expected["namespace_uid"],
        "backup_id": bundle["backup_id"],
        "cutover": "Not changed",
        "rpo_seconds": round((datetime.now(UTC) - datetime.fromisoformat(bundle["data_at"])).total_seconds()),
    }


def verify_grafana(k, namespace, pod, uids):
    code = (
        'import json,sys;from pathlib import Path;sys.path.insert(0,"/runtime");import runtime;'
        'print(json.dumps(runtime.sqlite_report(Path("/data"),json.load(sys.stdin))))'
    )
    return json.loads(
        k.command(
            "exec", "-i", "-n", namespace, pod, "--", "python", "-c", code, stdin=io.BytesIO(json.dumps(uids).encode())
        )
    )

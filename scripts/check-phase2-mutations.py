"""Fixture-only browser acceptance for Phase 2 reviewed mutations and Step 4-6 forms.

All API requests are intercepted. Writes modify only this process's synthetic
responses; nothing reaches FastAPI, Fedora, or saved credentials. Requires a
current UI on PHASE2_UI_BASE (default http://127.0.0.1:3001).
"""

from __future__ import annotations

import base64
import copy
import json
import os
import runpy
import time
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import yaml
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
WORKSPACES = runpy.run_path(str(ROOT / "scripts/check-phase2-workspaces.py"))
A = WORKSPACES["A"]
BASE = os.environ.get("PHASE2_UI_BASE", "http://127.0.0.1:3001")
ROLES = tuple(os.environ.get("PHASE2_ROLES", "platform-admin,operator,viewer").split(","))
CONFIG = json.dumps(
    {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": "review-demo"},
        "data": {"key": "synthetic-test-content"},
    }
)


class Fixtures(WORKSPACES["Fixtures"]):
    def __init__(self, role):
        super().__init__(role)
        self.reviews = []
        self.executions = []
        self.actions = []
        self.version = "7"
        self.uid = "old-uid"
        self.expired = False
        self.partial = False
        self.deleted = False
        self.cron_suspended = False
        self.policy = {
            "metadata": {
                "name": "kplatform-demo",
                "uid": "policy-uid",
                "resourceVersion": "4",
            },
            "spec": {"minReplicas": 1, "maxReplicas": 3},
        }

    def route(self, route):
        request = route.request
        path = urlsplit(request.url).path
        if path.endswith("/apply") and request.method == "POST":
            assert self.role != "viewer", "Viewer attempted mutation"
            data = request.post_data_json
            if data.get("dry_run", True):
                review = copy.deepcopy(data)
                review["id"] = f"00000000-0000-0000-0000-{len(self.reviews) + 1:012}"
                self.reviews.append(review)
                expires = datetime.now(UTC) + timedelta(
                    seconds=-10 if self.expired else 300
                )
                route.fulfill(
                    json={
                        "dry_run": True,
                        "ok": True,
                        "review_id": review["id"],
                        "expires_at": expires.isoformat(),
                        "results": [
                            {
                                "kind": "ConfigMap",
                                "name": "review-demo",
                                "namespace": data["namespace"],
                                "action": "update",
                                "applied": False,
                                "diff": "change /data/key",
                                "note": "Field paths only; values withheld.",
                            }
                        ],
                    }
                )
            else:
                assert (
                    data["confirm"] == "APPLY"
                    and data["review_id"] == self.reviews[-1]["id"]
                )
                reviewed = self.reviews[-1]
                for key in (
                    "manifest",
                    "namespace",
                    "force_conflicts",
                    "expected_target",
                    "secret_keys",
                    "edit_mode",
                ):
                    assert data.get(key) == reviewed.get(key), key
                self.executions.append(data)
                rows = [
                    {
                        "kind": "ConfigMap",
                        "name": "review-demo",
                        "namespace": data["namespace"],
                        "action": "update",
                        "applied": True,
                    }
                ]
                if self.partial:
                    rows += [
                        {
                            "kind": "ConfigMap",
                            "name": "uncertain",
                            "namespace": data["namespace"],
                            "action": "error",
                            "applied": None,
                            "error": "Mutation outcome is uncertain; inspect live state before retrying",
                        },
                        {
                            "kind": "ConfigMap",
                            "name": "later",
                            "namespace": data["namespace"],
                            "action": "skipped",
                            "applied": False,
                        },
                    ]
                route.fulfill(
                    json={"dry_run": False, "ok": not self.partial, "results": rows}
                )
            return
        if "/resources/deployments/apps/demo" in path:
            if request.method == "GET":
                if self.deleted:
                    route.fulfill(
                        status=404,
                        json={
                            "error": {
                                "code": "not_found_in_cluster",
                                "message": "Synthetic target deleted",
                            }
                        },
                    )
                else:
                    route.fulfill(
                        json={
                            "kind": "Deployment",
                            "summary": {
                                "name": "demo",
                                "namespace": "apps",
                                "uid": self.uid,
                                "resource_version": self.version,
                                "labels": {},
                                "owners": [],
                                "created": None,
                                "replicas": 1,
                            },
                            "object": {
                                "apiVersion": "apps/v1",
                                "kind": "Deployment",
                                "metadata": {
                                    "name": "demo",
                                    "namespace": "apps",
                                    "uid": self.uid,
                                    "resourceVersion": self.version,
                                },
                            },
                            "yaml": "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: demo\n  namespace: apps\n",
                            "events": [],
                            "coverage": WORKSPACES["coverage"](),
                            "scaling_policy": self.policy,
                            "capabilities": {
                                "scale": True,
                                "restart": True,
                                "delete": True,
                                "namespaced": True,
                            },
                        }
                    )
                return
            assert self.role != "viewer"
            if request.method == "DELETE":
                query = parse_qs(urlsplit(request.url).query)
                assert (
                    query["confirm"] == ["demo"]
                    and query["expected_uid"] == [self.uid]
                    and query["expected_resource_version"] == [self.version]
                )
                self.deleted = True
                self.actions.append("delete")
                route.fulfill(status=204)
                return
            data = request.post_data_json
            assert data["expected_target"] == {
                "uid": self.uid,
                "resource_version": self.version,
            }
            self.actions.append("scale" if path.endswith("/scale") else "restart")
            self.version = str(int(self.version) + 1)
            route.fulfill(
                json={
                    "replicas": data.get("replicas", 1),
                    "previous": 1,
                    "restarted_at": "synthetic",
                }
            )
            return
        if "/resources/replicasets/apps/owned-rs" in path and request.method == "GET":
            route.fulfill(json=owned_replicaset())
            return
        if path.endswith("/resources/statefulsets/apps/db") and request.method == "GET":
            route.fulfill(json=live_statefulset())
            return
        if path.endswith("/resources/jobs/apps/migrate") and request.method == "GET":
            route.fulfill(json=live_job())
            return
        if path.endswith("/resources/cronjobs/apps/nightly") and request.method == "GET":
            route.fulfill(json=live_cronjob(self.cron_suspended))
            return
        if path.endswith("/cronjobs/apps/nightly/trigger") and request.method == "POST":
            assert self.role != "viewer", "Viewer attempted trigger"
            assert request.post_data_json["expected_target"] == {"uid": "cron-uid", "resource_version": "5"}
            self.actions.append("trigger")
            route.fulfill(json={"job": "nightly-manual-1", "namespace": "apps", "uid": "manual-uid", "owner": {"kind": "CronJob", "name": "nightly", "uid": "cron-uid"}})
            return
        if path.endswith("/cronjobs/apps/nightly/suspend") and request.method == "POST":
            assert self.role != "viewer", "Viewer attempted suspend"
            self.cron_suspended = request.post_data_json["suspend"]
            self.actions.append("suspend" if self.cron_suspended else "resume")
            route.fulfill(json={"suspend": self.cron_suspended, "active_jobs": ["nightly-28900000"]})
            return
        if path.endswith("/resources/services/apps/web") and request.method == "GET":
            route.fulfill(json=live_service())
            return
        if path.endswith("/resources/services/apps/alias") and request.method == "GET":
            route.fulfill(json=external_service())
            return
        if path.endswith("/resources/deployments/apps/shop") and request.method == "GET":
            route.fulfill(json=live_shop())
            return
        if path.endswith("/resources/configmaps/apps/app") and request.method == "GET":
            route.fulfill(json=_detail("ConfigMap", LIVE_CONFIGMAP, "cm-uid", "21", capabilities=CONFIG_CAPABILITIES))
            return
        if path.endswith("/resources/configmaps/apps/frozen") and request.method == "GET":
            frozen = {**copy.deepcopy(LIVE_CONFIGMAP), "immutable": True}
            frozen["metadata"]["name"] = "frozen"
            route.fulfill(json=_detail("ConfigMap", frozen, "frozen-uid", "22", capabilities=CONFIG_CAPABILITIES))
            return
        if path.endswith("/resources/secrets/apps/creds") and request.method == "GET":
            route.fulfill(json=_detail("Secret", LIVE_SECRET, "secret-uid", "31", capabilities=CONFIG_CAPABILITIES))
            return
        if path.endswith("/resources/services") and request.method == "GET":
            rows = [{"name": "edge", "namespace": "apps", "uid": "edge-uid", "created": None, "labels": {}, "type": "NodePort", "ports": ["80:30080/TCP"]}]
            route.fulfill(json={"items": rows, "coverage": WORKSPACES["coverage"](), "truncated": False})
            return
        if path.endswith("/resources/pods") and request.method == "GET":
            rows = [
                {"name": "web-1", "namespace": "apps", "uid": "p1", "created": None, "labels": {"app": "web"}, "ready": "1/1", "phase": "Running", "status": "Running"},
                {"name": "web-2", "namespace": "apps", "uid": "p2", "created": None, "labels": {"app": "web"}, "ready": "0/1", "phase": "Running", "status": "Running"},
            ]
            route.fulfill(json={"items": rows, "coverage": WORKSPACES["coverage"](), "truncated": False})
            return
        if path.endswith("/resources/storageclasses") and request.method == "GET":
            rows = [
                {"name": "local-path", "namespace": None, "created": None, "default": True, "provisioner": "rancher.io/local-path"},
                {"name": "nfs", "namespace": None, "created": None, "default": False, "provisioner": "nfs.csi.k8s.io"},
            ]
            route.fulfill(json={"items": rows, "coverage": WORKSPACES["coverage"](), "truncated": False})
            return
        if path.endswith(f"/clusters/{A}/nodes") and request.method == "GET":
            route.fulfill(json={"items": FIXTURE_NODES, "coverage": WORKSPACES["coverage"](), "truncated": False})
            return
        if (
            path.endswith("/deployments/apps/demo/scaling-policy")
            and request.method == "DELETE"
        ):
            data = request.post_data_json
            assert data["expected_target"] == {
                "uid": self.uid,
                "resource_version": self.version,
            }
            assert data["related_target"] == {
                "uid": "policy-uid",
                "resource_version": "4",
            }
            assert data["confirm"] == "demo"
            self.actions.append("policy-delete")
            self.policy = None
            route.fulfill(json={"deleted": True})
            return
        super().route(route)


OWNED_RS = {
    "apiVersion": "apps/v1",
    "kind": "ReplicaSet",
    "metadata": {
        "name": "owned-rs",
        "namespace": "apps",
        "labels": {"app": "web", "pod-template-hash": "abc"},
        "ownerReferences": [
            {"apiVersion": "apps/v1", "kind": "Deployment", "name": "web", "uid": "web-uid", "controller": True}
        ],
    },
    "spec": {
        "replicas": 2,
        "selector": {"matchLabels": {"app": "web", "pod-template-hash": "abc"}},
        "template": {
            "metadata": {"labels": {"app": "web", "pod-template-hash": "abc"}},
            "spec": {
                "initContainers": [{"name": "init", "image": "busybox:1.36", "command": ["true"]}],
                "containers": [
                    {"name": "web", "image": "nginx:1.27", "securityContext": {"readOnlyRootFilesystem": True}},
                    {"name": "sidecar", "image": "busybox:1.36"},
                ],
            },
        },
    },
}


def owned_replicaset():
    live = copy.deepcopy(OWNED_RS)
    live["metadata"].update(uid="rs-uid", resourceVersion="11")
    return {
        "kind": "ReplicaSet",
        "summary": {
            "name": "owned-rs",
            "namespace": "apps",
            "uid": "rs-uid",
            "resource_version": "11",
            "labels": live["metadata"]["labels"],
            "owners": live["metadata"]["ownerReferences"],
            "created": None,
            "desired": 2,
        },
        "object": live,
        "yaml": yaml.safe_dump(OWNED_RS, sort_keys=False),
        "events": [],
        "coverage": WORKSPACES["coverage"](),
        "capabilities": {"scale": True, "restart": False, "delete": True, "namespaced": True},
    }


FIXTURE_NODES = [
    {"name": "cp", "labels": {"kubernetes.io/os": "linux"}, "taints": [{"key": "node-role.kubernetes.io/control-plane", "value": None, "effect": "NoSchedule"}]},
    {"name": "w1", "labels": {"kubernetes.io/os": "linux"}, "taints": []},
    {"name": "w2", "labels": {"kubernetes.io/os": "linux"}, "taints": []},
]

LIVE_STS = {
    "apiVersion": "apps/v1",
    "kind": "StatefulSet",
    "metadata": {"name": "db", "namespace": "apps", "labels": {"app": "db"}},
    "spec": {
        "replicas": 2,
        "serviceName": "db",
        "podManagementPolicy": "OrderedReady",
        "updateStrategy": {"type": "OnDelete"},
        "selector": {"matchLabels": {"app": "db"}},
        "template": {
            "metadata": {"labels": {"app": "db"}},
            "spec": {
                "securityContext": {"fsGroup": 999},
                "containers": [
                    {"name": "db", "image": "postgres:17.2", "volumeMounts": [{"name": "data", "mountPath": "/var/lib/postgresql/data"}]}
                ],
            },
        },
        "volumeClaimTemplates": [
            {"metadata": {"name": "data"}, "spec": {"accessModes": ["ReadWriteOnce"], "storageClassName": "fast", "resources": {"requests": {"storage": "1Gi"}}}}
        ],
    },
}


def live_statefulset():
    live = copy.deepcopy(LIVE_STS)
    live["metadata"].update(uid="sts-uid", resourceVersion="21")
    claim = {"template": "data", "storage_class": "fast", "capacity": None, "volume": None, "owned_by_statefulset": False}
    return {
        "kind": "StatefulSet",
        "summary": {"name": "db", "namespace": "apps", "uid": "sts-uid", "resource_version": "21", "labels": {"app": "db"}, "owners": [], "created": None, "replicas": 2, "service": "db"},
        "object": live,
        "yaml": yaml.safe_dump(LIVE_STS, sort_keys=False),
        "events": [],
        "rollout": {"state": "waiting", "message": "OnDelete: 1 of 2 pods run the current template; delete the remaining pods to replace them"},
        "pods": [],
        "stateful": {
            "service": {"name": "db", "state": "missing"},
            "templates": [{"name": "data", "storage_class": "fast", "default_classes": [], "access_modes": ["ReadWriteOnce"], "request": "1Gi", "class_state": "missing"}],
            "claims": [
                {**claim, "name": "data-db-0", "ordinal": 0, "phase": "Pending", "beyond_replicas": False},
                {**claim, "name": "data-db-2", "ordinal": 2, "phase": "Bound", "capacity": "1Gi", "beyond_replicas": True},
            ],
            "retention": {"whenDeleted": "Retain", "whenScaled": "Retain"},
            "update_strategy": "OnDelete",
            "pod_management": "OrderedReady",
        },
        "coverage": WORKSPACES["coverage"](),
        "capabilities": {"scale": True, "restart": True, "delete": True, "namespaced": True},
    }


LIVE_JOB = {
    "apiVersion": "batch/v1",
    "kind": "Job",
    "metadata": {"name": "migrate", "namespace": "apps", "labels": {"app": "migrate"}},
    "spec": {
        "completions": 1,
        "parallelism": 1,
        "backoffLimit": 2,
        "completionMode": "NonIndexed",
        "selector": {"matchLabels": {"batch.kubernetes.io/controller-uid": "job-uid"}},
        "template": {
            "metadata": {"labels": {"app": "migrate", "batch.kubernetes.io/controller-uid": "job-uid"}},
            "spec": {"restartPolicy": "Never", "containers": [{"name": "migrate", "image": "migrate:1.0"}]},
        },
    },
}


def _detail(kind, live, uid, version, **extra):
    obj = copy.deepcopy(live)
    obj["metadata"].update(uid=uid, resourceVersion=version)
    return {
        "kind": kind,
        "summary": {"name": live["metadata"]["name"], "namespace": "apps", "uid": uid, "resource_version": version, "labels": live["metadata"].get("labels", {}), "owners": [], "created": None},
        "object": obj,
        "yaml": yaml.safe_dump(live, sort_keys=False),
        "events": [],
        "coverage": WORKSPACES["coverage"](),
        **extra,
    }


def live_job():
    live = copy.deepcopy(LIVE_JOB)
    live["status"] = {"startTime": "2026-12-09T10:00:00Z", "failed": 3, "conditions": [{"type": "Failed", "status": "True", "reason": "BackoffLimitExceeded"}]}
    detail = _detail("Job", live, "job-uid", "9", pods=[], capabilities={"scale": False, "restart": False, "delete": True, "namespaced": True})
    detail["yaml"] = yaml.safe_dump(LIVE_JOB, sort_keys=False)
    detail["outcome"] = {"state": "failed", "reason": "BackoffLimitExceeded", "message": "Retry limit reached: 3 failed Pod(s) with backoffLimit 2"}
    return detail


LIVE_CRON = {
    "apiVersion": "batch/v1",
    "kind": "CronJob",
    "metadata": {"name": "nightly", "namespace": "apps"},
    "spec": {
        "schedule": "0 3 * * *",
        "concurrencyPolicy": "Forbid",
        "suspend": False,
        "jobTemplate": {"spec": {"template": {"spec": {"restartPolicy": "Never", "containers": [{"name": "report", "image": "report:2.0"}]}}}},
    },
}


def live_cronjob(suspended):
    live = copy.deepcopy(LIVE_CRON)
    live["spec"]["suspend"] = suspended
    live["status"] = {"active": [{"name": "nightly-28900000"}], "lastScheduleTime": "2026-12-09T03:00:00Z"}
    jobs = [
        {"name": "nightly-28900000", "namespace": "apps", "uid": "run-1", "created": None, "status": "Running", "outcome": {"state": "running", "message": "1 active, 0 of 1 succeeded"}},
        {"name": "nightly-28800000", "namespace": "apps", "uid": "run-0", "created": None, "status": "Failed", "outcome": {"state": "failed", "message": "Active deadline of 600s exceeded"}},
    ]
    detail = _detail("CronJob", live, "cron-uid", "5", jobs=jobs, capabilities={"scale": False, "restart": False, "delete": True, "namespaced": True})
    detail["summary"]["suspend"] = suspended
    return detail


LIVE_SERVICE = {
    "apiVersion": "v1",
    "kind": "Service",
    "metadata": {"name": "web", "namespace": "apps", "labels": {"app": "web"}},
    "spec": {
        "type": "LoadBalancer",
        "clusterIP": "10.0.0.9",
        "clusterIPs": ["10.0.0.9"],
        "ipFamilies": ["IPv4"],
        "ipFamilyPolicy": "SingleStack",
        "selector": {"app": "web"},
        "sessionAffinity": "None",
        "externalTrafficPolicy": "Cluster",
        "allocateLoadBalancerNodePorts": True,
        "loadBalancerClass": "example.com/internal",
        "ports": [{"name": "http", "port": 80, "targetPort": "http", "protocol": "TCP", "nodePort": 30081}],
    },
}


def live_service():
    exposure = {
        "type": "LoadBalancer", "headless": False, "dns": "web.apps.svc", "selector": {"app": "web"},
        "ports": [{"name": "http", "port": 80, "target_port": "http", "protocol": "TCP", "node_port": 30081}],
        "selection": {"state": "not_ready", "message": "2 Pod(s) match but none is ready (starting, or failing readiness checks)", "count": 2, "ready": 0,
                      "pods": [{"name": "web-1", "uid": "p1", "ready": False, "phase": "Running"}], "missing_target_ports": ["http"]},
        "endpoints": {"state": "none", "message": "No endpoints: connections to this Service fail", "ready": 0, "not_ready": 0, "terminating": 0, "addresses": []},
        "address": {"state": "no_controller", "addresses": [], "cluster_ips": ["10.0.0.9"], "node_ports": [30081], "external_ips": [], "load_balancer_class": "example.com/internal",
                    "message": "No external address after 600 s and no load-balancer controller events. Clusters without a cloud provider integration or a load-balancer implementation (for example MetalLB) leave LoadBalancer Services pending; the platform does not install one. Node ports 30081 still work."},
    }
    return _detail("Service", LIVE_SERVICE, "svc-uid", "13", exposure=exposure, capabilities={"scale": False, "restart": False, "delete": True, "namespaced": True})


def external_service():
    live = {"apiVersion": "v1", "kind": "Service", "metadata": {"name": "alias", "namespace": "apps"}, "spec": {"type": "ExternalName", "externalName": "db.example.com"}}
    message = "DNS for alias.apps.svc returns a CNAME to db.example.com; no endpoints, ports or proxying"
    exposure = {
        "type": "ExternalName", "headless": False, "dns": "alias.apps.svc", "selector": {}, "ports": [],
        "selection": {"state": "not_applicable", "message": "ExternalName Services do not select Pods"},
        "endpoints": {"state": "not_applicable", "message": message},
        "address": {"state": "external_name", "addresses": ["db.example.com"], "message": message},
    }
    return _detail("Service", live, "alias-uid", "3", exposure=exposure, capabilities={"scale": False, "restart": False, "delete": True, "namespaced": True})


def live_shop():
    live = {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": "shop", "namespace": "apps"},
        "spec": {
            "replicas": 1,
            "selector": {"matchLabels": {"app": "shop"}},
            "template": {"metadata": {"labels": {"app": "shop"}}, "spec": {"containers": [{"name": "shop", "image": "shop:1.0", "ports": [{"name": "http", "containerPort": 8080}]}]}},
        },
    }
    return _detail("Deployment", live, "shop-uid", "4", services=[], pods=[], capabilities={"scale": True, "restart": True, "delete": True, "namespaced": True})


CONFIG_CAPABILITIES = {"scale": False, "restart": False, "delete": True, "namespaced": True}
LIVE_CONFIGMAP = {
    "apiVersion": "v1",
    "kind": "ConfigMap",
    "metadata": {"name": "app", "namespace": "apps", "labels": {"app": "web"}, "annotations": {"example.com/owner": "team"}},
    "data": {"app.properties": "mode=prod\n", "level": "info"},
    "binaryData": {"logo.png": base64.b64encode(b"\x89PNG\r\n").decode()},
}
# What the detail endpoint returns for a Secret: values replaced by the redaction marker.
LIVE_SECRET = {
    "apiVersion": "v1",
    "kind": "Secret",
    "type": "Opaque",
    "metadata": {"name": "creds", "namespace": "apps", "labels": {"app": "web"}},
    "data": {"old": "<redacted>", "password": "<redacted>", "token": "<redacted>"},
}
SECRET_MARK = "synthetic-step8-secret-5512"
NEW_MARK = "synthetic-step8-replacement-7731"


def reviewed_docs(fixture):
    return list(yaml.safe_load_all(fixture.reviews[-1]["manifest"]))


def run_forms(browser, role):
    """Step 4: shared Pod/Deployment/ReplicaSet forms, lossless owned edits and acknowledgement."""
    expect.set_options(timeout=15000)
    context = browser.new_context(viewport={"width": 1280, "height": 960})
    fixture = Fixtures(role)
    context.route("**/api/v1/**", fixture.route)
    context.add_init_script(f"localStorage.setItem('kplatform.selectedCluster', '{A}')")
    page = context.new_page()
    page.set_default_navigation_timeout(60000)
    owned = f"{BASE}/workloads/replicasets?cluster={A}&resource=owned-rs&resourceNamespace=apps&uid=rs-uid&detailTab=form"
    stateful = f"{BASE}/workloads/statefulsets?cluster={A}&resource=db&resourceNamespace=apps&uid=sts-uid&detailTab=overview"
    try:
        if role == "viewer":
            for kind in ("pods", "replicasets", "deployments", "statefulsets", "daemonsets", "jobs", "cronjobs"):
                page.goto(f"{BASE}/workloads/{kind}/new", wait_until="domcontentloaded")
                expect(page.get_by_text("Access restricted", exact=True)).to_be_visible()
            page.goto(f"{BASE}/networking/services/new", wait_until="domcontentloaded")
            expect(page.get_by_text("Access restricted", exact=True)).to_be_visible()
            page.goto(f"{BASE}/networking/services?cluster={A}&resource=web&resourceNamespace=apps&uid=svc-uid", wait_until="domcontentloaded")
            dialog = page.get_by_role("dialog", name="Service web", exact=True)
            expect(dialog.get_by_text("for example MetalLB", exact=False)).to_be_visible()
            expect(dialog.get_by_role("tab", name="Edit form", exact=True)).to_have_count(0)
            page.goto(f"{BASE}/workloads/deployments?cluster={A}&resource=shop&resourceNamespace=apps&uid=shop-uid", wait_until="domcontentloaded")
            dialog = page.get_by_role("dialog", name="Deployment shop", exact=True)
            expect(dialog.get_by_text("No Service in apps selects these Pods", exact=False)).to_be_visible()
            expect(dialog.get_by_role("link", name="Create a Service for these Pods", exact=True)).to_have_count(0)
            page.goto(owned, wait_until="domcontentloaded")
            dialog = page.get_by_role("dialog", name="ReplicaSet owned-rs", exact=True)
            expect(dialog.get_by_role("link", name="Deployment/web", exact=True)).to_be_visible()
            expect(dialog.get_by_role("tab", name="Edit form", exact=True)).to_have_count(0)
            expect(dialog.get_by_role("checkbox")).to_have_count(0)
            page.goto(stateful, wait_until="domcontentloaded")
            dialog = page.get_by_role("dialog", name="StatefulSet db", exact=True)
            expect(dialog.get_by_text("was not found in this namespace", exact=False)).to_be_visible()
            expect(dialog.get_by_role("tab", name="Edit form", exact=True)).to_have_count(0)
            page.goto(f"{BASE}/workloads/cronjobs?cluster={A}&resource=nightly&resourceNamespace=apps&uid=cron-uid", wait_until="domcontentloaded")
            dialog = page.get_by_role("dialog", name="CronJob nightly", exact=True)
            expect(dialog.get_by_text("Suspending never stops a Job that is already running", exact=False)).to_be_visible()
            expect(dialog.get_by_role("button", name="Run now", exact=True)).to_have_count(0)
            for path in ("configuration/configmaps/new", "configuration/secrets/new"):
                page.goto(f"{BASE}/{path}", wait_until="domcontentloaded")
                expect(page.get_by_text("Access restricted", exact=True)).to_be_visible()
            page.goto(f"{BASE}/configuration/secrets?cluster={A}&resource=creds&resourceNamespace=apps&uid=secret-uid&detailTab=data", wait_until="domcontentloaded")
            dialog = page.get_by_role("dialog", name="Secret creds", exact=True)
            expect(dialog.get_by_text("••••••••", exact=True).first).to_be_visible()
            expect(dialog.get_by_role("button", name="Reveal values (audited)", exact=True)).to_have_count(0)
            expect(dialog.get_by_role("tab", name="Edit form", exact=True)).to_have_count(0)
            assert not fixture.reviews and not fixture.executions and not fixture.actions
            print("PASS viewer forms: create pages/edit form/Run now/reveal withheld; owner link, StatefulSet, CronJob, Service and Secret panels kept; zero writes", flush=True)
            return
        # Standalone Pod with two regular containers.
        page.goto(f"{BASE}/workloads/pods/new", wait_until="domcontentloaded")
        page.get_by_label("Name", exact=True).fill("solo")
        page.get_by_label("Image", exact=True).fill("busybox:1.36")
        page.get_by_role("button", name="Add container", exact=True).click()
        page.get_by_label("Image", exact=True).fill("nginx:1.27")
        page.get_by_role("button", name="Review YAML", exact=True).click()
        dry(page)
        [pod] = reviewed_docs(fixture)
        assert pod["kind"] == "Pod" and pod["spec"]["restartPolicy"] == "Always", pod
        assert [c["name"] for c in pod["spec"]["containers"]] == ["app", "container-2"]
        assert "replicas" not in pod["spec"] and pod["metadata"]["labels"] == {"app": "solo"}
        confirm_apply(page)
        expect(page.get_by_text("Kubernetes accepted the desired state", exact=False)).to_be_visible()
        expect(page.get_by_text("That is not a completed rollout", exact=False)).to_be_visible()
        # Standalone ReplicaSet: selector/template, no Service.
        page.goto(f"{BASE}/workloads/replicasets/new", wait_until="domcontentloaded")
        review = page.get_by_role("button", name="Review YAML", exact=True)
        expect(review).to_be_disabled()
        page.get_by_label("Name", exact=True).fill("standalone")
        page.get_by_label("Image", exact=True).fill("nginx:1.27")
        review.click()
        dry(page)
        [rs] = reviewed_docs(fixture)
        assert rs["kind"] == "ReplicaSet" and rs["spec"]["selector"] == {"matchLabels": {"app": "standalone"}}, rs
        assert rs["spec"]["template"]["metadata"]["labels"] == {"app": "standalone"} and "strategy" not in rs["spec"]
        # Existing Deployment path keeps replicas and the optional Service.
        page.goto(f"{BASE}/workloads/deployments/new", wait_until="domcontentloaded")
        page.get_by_label("Name", exact=True).fill("web")
        page.get_by_label("Image", exact=True).fill("nginx:1.27")
        page.get_by_label("Replicas", exact=True).fill("3")
        page.get_by_role("button", name="Review YAML", exact=True).click()
        dry(page)
        dep, svc = reviewed_docs(fixture)
        assert dep["kind"] == "Deployment" and dep["spec"]["replicas"] == 3 and svc["kind"] == "Service"
        assert svc["spec"]["ports"] == [{"name": "http", "port": 80, "targetPort": "http"}]
        # Deployment-owned ReplicaSet: acknowledgement, lossless edit, identity-bound review.
        page.goto(owned, wait_until="domcontentloaded")
        dialog = page.get_by_role("dialog", name="ReplicaSet owned-rs", exact=True)
        expect(dialog.get_by_text("Acknowledge the Deployment/web ownership notice", exact=False)).to_be_visible()
        expect(dialog.get_by_role("button", name="Scale", exact=True)).to_be_disabled()
        expect(dialog.get_by_role("button", name="Delete", exact=True)).to_be_disabled()
        dialog.get_by_label("I understand Deployment/web manages", exact=False).check()
        expect(dialog.get_by_role("button", name="Scale", exact=True)).to_be_enabled()
        expect(dialog.get_by_text("Pod spec fields: initContainers", exact=False)).to_be_visible()
        expect(dialog.get_by_text("Selector (immutable)", exact=True)).to_be_visible()
        expect(dialog.get_by_label("Name", exact=True)).to_be_disabled()
        dialog.get_by_role("tab", name="sidecar", exact=True).click()
        dialog.get_by_label("Image", exact=True).fill("busybox:1.37")
        dialog.get_by_role("button", name="Review YAML", exact=True).click()
        dry(dialog)
        assert fixture.reviews[-1]["expected_target"] == {"uid": "rs-uid", "resource_version": "11"}
        [edited] = reviewed_docs(fixture)
        template = edited["spec"]["template"]["spec"]
        assert edited["metadata"]["ownerReferences"] == OWNED_RS["metadata"]["ownerReferences"]
        assert template["initContainers"] == OWNED_RS["spec"]["template"]["spec"]["initContainers"]
        assert template["containers"][0] == OWNED_RS["spec"]["template"]["spec"]["containers"][0]
        assert template["containers"][1]["image"] == "busybox:1.37"
        assert edited["spec"]["selector"] == OWNED_RS["spec"]["selector"]
        run_step5_forms(page, fixture, stateful)
        run_step6_forms(page, fixture)
        run_step7_forms(page, fixture)
        run_step8_forms(page, fixture)
        print(
            f"PASS {role} forms: two-container Pod, standalone ReplicaSet, Deployment+Service, owner acknowledgement, "
            "lossless identity-bound owned edit and accepted-vs-observed notice; StatefulSet+headless Service with claims, "
            "DaemonSet without replicas and node preview, StatefulSet identity/storage panel, immutable storage and OnDelete wording; "
            "Job/CronJob forms, schedule validation, outcomes, linked Run now, truthful suspend and immutable Job template; "
            "standalone Service form, node port conflict, endpoint/address explanations, allocated-field edit, immutable cluster IP, "
            "ExternalName YAML-only and Deployment-prefilled Service; ConfigMap text/binary create, lossless replace/delete edit "
            "and immutable lock; Secret create with hidden preview and no storage, placeholder refusal, TLS/registry types, "
            "and keep/replace/delete edit bound to the review",
            flush=True,
        )
    finally:
        context.close()


def run_step5_forms(page, fixture, stateful):
    """Step 5: StatefulSet and DaemonSet create/edit journeys and lifecycle explanations."""
    # StatefulSet with a governing headless Service and a per-Pod claim template.
    page.goto(f"{BASE}/workloads/statefulsets/new", wait_until="domcontentloaded")
    page.get_by_label("Name", exact=True).fill("db")
    expect(page.get_by_label("Governing Service", exact=True)).to_have_value("db")
    page.get_by_label("Image", exact=True).fill("postgres:17.2")
    page.get_by_role("button", name="Add volume claim template", exact=True).click()
    page.get_by_label("Claim template name", exact=True).fill("data")
    page.get_by_label("Storage size", exact=True).fill("2Gi")
    page.get_by_label("Storage class", exact=True).click()
    page.get_by_role("option", name="nfs · nfs.csi.k8s.io", exact=True).click()
    page.get_by_role("button", name="Add mount", exact=True).click()
    page.get_by_label("Mounted volume", exact=True).click()
    page.get_by_role("option", name="data", exact=True).click()
    page.get_by_label("Mount path", exact=True).fill("/var/lib/postgresql/data")
    expect(page.get_by_text("Pods are named db-0", exact=False)).to_be_visible()
    expect(page.get_by_text("Nothing here backs up or restores data", exact=False)).to_be_visible()
    page.get_by_label("Update strategy", exact=True).click()
    page.get_by_role("option", name="OnDelete (update when you delete a Pod)", exact=True).click()
    expect(page.get_by_text("no Pod is replaced until you delete it", exact=False)).to_be_visible()
    page.get_by_role("button", name="Review YAML", exact=True).click()
    dry(page)
    svc, sts = reviewed_docs(fixture)
    assert svc["kind"] == "Service" and svc["spec"]["clusterIP"] == "None" and svc["metadata"]["name"] == "db", svc
    assert sts["kind"] == "StatefulSet" and sts["spec"]["serviceName"] == "db" and sts["spec"]["replicas"] == 1, sts
    assert sts["spec"]["updateStrategy"] == {"type": "OnDelete"}
    assert sts["spec"]["volumeClaimTemplates"] == [
        {"metadata": {"name": "data"}, "spec": {"accessModes": ["ReadWriteOnce"], "storageClassName": "nfs", "resources": {"requests": {"storage": "2Gi"}}}}
    ]
    assert sts["spec"]["template"]["spec"]["containers"][0]["volumeMounts"] == [{"name": "data", "mountPath": "/var/lib/postgresql/data"}]
    # DaemonSet: no replica control, node-eligibility preview, no spread constraint.
    page.goto(f"{BASE}/workloads/daemonsets/new", wait_until="domcontentloaded")
    expect(page.get_by_label("Replicas", exact=True)).to_have_count(0)
    expect(page.get_by_text("One per eligible node; there is no replica count.", exact=True)).to_be_visible()
    expect(page.get_by_text("Preview: 2 of 3 node(s) admit this DaemonSet (w1, w2).", exact=True)).to_be_visible()
    expect(page.get_by_text("Excluded by taints without a matching toleration: cp.", exact=True)).to_be_visible()
    page.get_by_label("Name", exact=True).fill("agent")
    page.get_by_label("Image", exact=True).fill("busybox:1.36")
    page.get_by_role("button", name="Review YAML", exact=True).click()
    dry(page)
    [ds] = reviewed_docs(fixture)
    assert ds["kind"] == "DaemonSet" and "replicas" not in ds["spec"], ds
    assert "topologySpreadConstraints" not in ds["spec"]["template"]["spec"]
    # Existing StatefulSet: observed identity/storage panel, truthful actions, immutable storage.
    page.goto(stateful, wait_until="domcontentloaded")
    dialog = page.get_by_role("dialog", name="StatefulSet db", exact=True)
    expect(dialog.get_by_text("waiting", exact=True)).to_be_visible()
    expect(dialog.get_by_text("was not found in this namespace", exact=False)).to_be_visible()
    expect(dialog.get_by_text("StorageClass not found", exact=False)).to_be_visible()
    expect(dialog.get_by_text("1 claim(s) are not Bound", exact=False)).to_be_visible()
    expect(dialog.get_by_text("2 (no current Pod)", exact=True)).to_be_visible()
    expect(dialog.get_by_text("Restarting or recreating Pods does not back up or restore data.", exact=False)).to_be_visible()
    dialog.get_by_role("button", name="Restart", exact=True).click()
    restart = page.get_by_role("alertdialog", name="Restart db?", exact=True)
    expect(restart.get_by_text("no Pod is replaced until you delete it", exact=False)).to_be_visible()
    restart.get_by_role("button", name="Cancel", exact=True).click()
    dialog.get_by_role("button", name="Delete", exact=True).click()
    deletion = page.get_by_role("alertdialog", name="Delete statefulset db?", exact=True)
    expect(deletion.get_by_text("retained with their data", exact=False)).to_be_visible()
    deletion.get_by_role("button", name="Cancel", exact=True).click()
    dialog.get_by_role("tab", name="Edit form", exact=True).click()
    expect(dialog.get_by_label("Governing Service", exact=True)).to_be_disabled()
    expect(dialog.get_by_text("Volume claim templates are immutable", exact=False)).to_be_visible()
    dialog.get_by_label("Image", exact=True).fill("postgres:17.3")
    dialog.get_by_role("button", name="Review YAML", exact=True).click()
    dry(dialog)
    assert fixture.reviews[-1]["expected_target"] == {"uid": "sts-uid", "resource_version": "21"}
    [edited] = reviewed_docs(fixture)
    assert edited["spec"]["volumeClaimTemplates"] == LIVE_STS["spec"]["volumeClaimTemplates"]
    assert edited["spec"]["template"]["spec"]["securityContext"] == {"fsGroup": 999}
    assert edited["spec"]["template"]["spec"]["containers"][0]["image"] == "postgres:17.3"
    assert edited["spec"]["serviceName"] == "db" and edited["spec"]["updateStrategy"] == {"type": "OnDelete"}
    assert not any(e.get("expected_target", {}).get("uid") == "sts-uid" for e in fixture.executions)


def run_step6_forms(page, fixture):
    """Step 6: Job and CronJob forms, execution outcomes, Run now and suspend feedback."""
    # Job: run settings, no selector, accepted is not success.
    page.goto(f"{BASE}/workloads/jobs/new", wait_until="domcontentloaded")
    expect(page.get_by_text("Selector labels", exact=True)).to_have_count(0)
    page.get_by_label("Name", exact=True).fill("report")
    page.get_by_label("Image", exact=True).fill("report:2.0")
    page.get_by_label("Completions", exact=True).fill("3")
    page.get_by_label("Parallelism", exact=True).fill("2")
    page.get_by_label("Retry limit", exact=True).fill("1")
    page.get_by_label("TTL after finished", exact=True).fill("300")
    expect(page.get_by_text("A run succeeds only when 3 Pod completion(s) succeed", exact=False)).to_be_visible()
    expect(page.get_by_text("including their logs, are deleted 300 s after it finishes", exact=False)).to_be_visible()
    page.get_by_role("button", name="Review YAML", exact=True).click()
    dry(page)
    [job] = reviewed_docs(fixture)
    assert job["kind"] == "Job" and "selector" not in job["spec"], job
    assert {k: job["spec"][k] for k in ("completions", "parallelism", "backoffLimit", "ttlSecondsAfterFinished")} == {"completions": 3, "parallelism": 2, "backoffLimit": 1, "ttlSecondsAfterFinished": 300}
    assert job["spec"]["template"]["spec"]["restartPolicy"] == "Never"
    confirm_apply(page)
    expect(page.get_by_text("Kubernetes accepted the Job. That is not a successful run", exact=False)).to_be_visible()
    # CronJob: schedule validation blocks review; unknown cluster version defers time zone to the dry run.
    page.goto(f"{BASE}/workloads/cronjobs/new", wait_until="domcontentloaded")
    page.get_by_label("Name", exact=True).fill("nightly-report")
    page.get_by_label("Image", exact=True).fill("report:2.0")
    page.get_by_label("Schedule", exact=True).fill("61 3 * * *")
    expect(page.get_by_text("Invalid minute in schedule", exact=False).first).to_be_visible()
    expect(page.get_by_role("button", name="Review YAML", exact=True)).to_be_disabled()
    page.get_by_label("Schedule", exact=True).fill("0 3 * * MON-FRI")
    page.get_by_label("Time zone", exact=True).fill("Europe/Berlin")
    expect(page.get_by_text("version is unknown here; a time zone is checked by the server dry run", exact=False)).to_be_visible()
    expect(page.get_by_text("separate from platform workflow schedules", exact=False)).to_be_visible()
    page.get_by_label("Concurrency", exact=True).click()
    page.get_by_role("option", name="Forbid (skip while one runs)", exact=True).click()
    page.get_by_role("button", name="Review YAML", exact=True).click()
    dry(page)
    [cron] = reviewed_docs(fixture)
    assert cron["kind"] == "CronJob" and cron["spec"]["schedule"] == "0 3 * * MON-FRI" and cron["spec"]["timeZone"] == "Europe/Berlin", cron
    assert cron["spec"]["concurrencyPolicy"] == "Forbid"
    assert cron["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["image"] == "report:2.0"
    # Existing CronJob: outcomes, linked Run now, suspend that reports running Jobs, cleanup wording.
    page.goto(f"{BASE}/workloads/cronjobs?cluster={A}&resource=nightly&resourceNamespace=apps&uid=cron-uid", wait_until="domcontentloaded")
    dialog = page.get_by_role("dialog", name="CronJob nightly", exact=True)
    expect(dialog.get_by_text("Suspending never stops a Job that is already running", exact=False)).to_be_visible()
    expect(dialog.get_by_text("nightly-28900000", exact=True).first).to_be_visible()
    dialog.get_by_role("button", name="Run now", exact=True).click()
    run_confirm = page.get_by_role("alertdialog", name="Run nightly now?", exact=True)
    expect(run_confirm.get_by_text("never starts a second Job", exact=False)).to_be_visible()
    run_confirm.get_by_role("button", name="Run now", exact=True).click()
    expect(run_confirm).to_have_count(0)
    notice = dialog.get_by_role("status").filter(has_text="Created Job")
    expect(notice.get_by_role("link", name="nightly-manual-1", exact=True)).to_be_visible()
    expect(notice).to_contain_text("owned by CronJob/nightly. That is not a successful run")
    dialog.get_by_role("button", name="Suspend", exact=True).click()
    suspend_confirm = page.get_by_role("alertdialog", name="Suspend nightly?", exact=True)
    expect(suspend_confirm.get_by_text("suspending never stops them", exact=False)).to_be_visible()
    suspend_confirm.get_by_role("button", name="Suspend", exact=True).click()
    expect(page.get_by_text("1 running Job(s) continue: nightly-28900000", exact=False)).to_be_visible()
    expect(dialog.get_by_role("button", name="Resume", exact=True)).to_be_visible()
    assert fixture.actions[-2:] == ["trigger", "suspend"]
    dialog.get_by_role("tab", name="Jobs (2)", exact=True).click()
    expect(dialog.get_by_text("Active deadline of 600s exceeded", exact=True)).to_be_visible()
    dialog.get_by_role("button", name="Delete", exact=True).click()
    deletion = page.get_by_role("alertdialog", name="Delete cronjob nightly?", exact=True)
    expect(deletion.get_by_text("Jobs it created and their Pods are garbage-collected", exact=False)).to_be_visible()
    deletion.get_by_role("button", name="Cancel", exact=True).click()
    # Existing Job: failure outcome; run limits editable, Pod template refused.
    page.goto(f"{BASE}/workloads/jobs?cluster={A}&resource=migrate&resourceNamespace=apps&uid=job-uid", wait_until="domcontentloaded")
    dialog = page.get_by_role("dialog", name="Job migrate", exact=True)
    expect(dialog.get_by_text("Retry limit reached: 3 failed Pod(s) with backoffLimit 2", exact=True)).to_be_visible()
    expect(dialog.get_by_text("3 of 2", exact=True)).to_be_visible()
    dialog.get_by_role("tab", name="Edit form", exact=True).click()
    expect(dialog.get_by_text("Pod template, completions and completion mode are fixed", exact=False)).to_be_visible()
    dialog.get_by_label("Retry limit", exact=True).fill("5")
    dialog.get_by_role("button", name="Review YAML", exact=True).click()
    dry(dialog)
    assert fixture.reviews[-1]["expected_target"] == {"uid": "job-uid", "resource_version": "9"}
    [edited] = reviewed_docs(fixture)
    assert edited["spec"]["backoffLimit"] == 5 and edited["spec"]["template"] == LIVE_JOB["spec"]["template"]
    assert edited["spec"]["selector"] == LIVE_JOB["spec"]["selector"]
    dialog.get_by_role("button", name="Back to the form", exact=True).click()
    dialog.get_by_label("Image", exact=True).fill("migrate:1.1")
    expect(dialog.get_by_text("spec.template cannot be changed on an existing Job; create a new Job", exact=False)).to_be_visible()
    expect(dialog.get_by_role("button", name="Review YAML", exact=True)).to_be_disabled()


def run_step7_forms(page, fixture):
    """Step 7: standalone Service form, shared builder, observed endpoints/addresses and allocated fields."""
    page.goto(f"{BASE}/networking/services/new", wait_until="domcontentloaded")
    review = page.get_by_role("button", name="Review YAML", exact=True)
    page.get_by_label("Name", exact=True).fill("1web")
    # The fixture cluster reports no version, so the portable rule (leading letter) applies.
    expect(page.get_by_text("version is unknown here, so it must start with a letter", exact=False)).to_be_visible()
    expect(review).to_be_disabled()
    page.get_by_label("Name", exact=True).fill("web")
    page.get_by_label("value", exact=True).first.fill("web")
    expect(page.get_by_role("status", name="Selector preview")).to_contain_text("2 Pod(s)")
    expect(page.get_by_role("status", name="Selector preview")).to_contain_text("(1 ready)")
    page.get_by_label("Target port", exact=True).fill("http")
    page.get_by_role("button", name="Add port", exact=True).click()
    page.get_by_label("Port name", exact=True).nth(1).fill("dns")
    page.get_by_label("Service port", exact=True).nth(1).fill("53")
    page.get_by_label("Port protocol", exact=True).nth(1).click()
    page.get_by_role("option", name="UDP", exact=True).click()
    page.get_by_label("Service type", exact=True).click()
    page.get_by_role("option", name="NodePort (a port on every node)", exact=True).click()
    page.get_by_label("Node port", exact=True).first.fill("30080")
    expect(page.get_by_text("Node port 30080 is already used by Service apps/edge", exact=False)).to_be_visible()
    page.get_by_label("Node port", exact=True).first.fill("")
    review.click()
    dry(page)
    [svc] = reviewed_docs(fixture)
    assert svc["kind"] == "Service" and svc["spec"]["type"] == "NodePort" and svc["spec"]["selector"] == {"app": "web"}, svc
    assert svc["spec"]["ports"] == [{"name": "http", "port": 80, "targetPort": "http"}, {"name": "dns", "port": 53, "protocol": "UDP"}], svc
    confirm_apply(page)
    expect(page.get_by_text("Kubernetes accepted the Service. That does not show that Pods are selected", exact=False)).to_be_visible()
    # Existing LoadBalancer Service: observed explanations, allocated fields kept, immutable cluster IP.
    page.goto(f"{BASE}/networking/services?cluster={A}&resource=web&resourceNamespace=apps&uid=svc-uid", wait_until="domcontentloaded")
    dialog = page.get_by_role("dialog", name="Service web", exact=True)
    panel = dialog.get_by_role("region", name="Endpoints and addresses")
    expect(panel.get_by_text("no controller", exact=True)).to_be_visible()
    expect(panel.get_by_text("for example MetalLB", exact=False)).to_be_visible()
    expect(panel.get_by_text("No endpoints: connections to this Service fail", exact=False)).to_be_visible()
    expect(panel.get_by_text("Target port name(s) http are not declared", exact=False)).to_be_visible()
    expect(panel.get_by_role("link", name="web-1", exact=True)).to_be_visible()
    dialog.get_by_role("tab", name="Edit form", exact=True).click()
    expect(dialog.get_by_text("spec.clusterIP 10.0.0.9 (assigned by the cluster)", exact=True)).to_be_visible()
    expect(dialog.get_by_label("Load balancer class", exact=True)).to_be_disabled()
    dialog.get_by_label("Service type", exact=True).click()
    page.get_by_role("option", name="ClusterIP (virtual IP inside the cluster)", exact=True).click()
    dialog.get_by_role("button", name="Review YAML", exact=True).click()
    dry(dialog)
    assert fixture.reviews[-1]["expected_target"] == {"uid": "svc-uid", "resource_version": "13"}
    [edited] = reviewed_docs(fixture)
    spec = edited["spec"]
    assert spec["type"] == "ClusterIP" and spec["clusterIP"] == "10.0.0.9" and spec["ipFamilies"] == ["IPv4"], spec
    assert "nodePort" not in spec["ports"][0] and "loadBalancerClass" not in spec and "externalTrafficPolicy" not in spec, spec
    dialog.get_by_role("button", name="Back to the form", exact=True).click()
    dialog.get_by_label("Service type", exact=True).click()
    page.get_by_role("option", name="Headless (no virtual IP; DNS returns Pod addresses)", exact=True).click()
    expect(dialog.get_by_text("spec.clusterIP cannot be changed on an existing Service", exact=False)).to_be_visible()
    expect(dialog.get_by_role("button", name="Review YAML", exact=True)).to_be_disabled()
    # ExternalName stays YAML-only.
    page.goto(f"{BASE}/networking/services?cluster={A}&resource=alias&resourceNamespace=apps&uid=alias-uid", wait_until="domcontentloaded")
    dialog = page.get_by_role("dialog", name="Service alias", exact=True)
    expect(dialog.get_by_text("returns a CNAME to db.example.com", exact=False).first).to_be_visible()
    dialog.get_by_role("tab", name="Edit form", exact=True).click()
    expect(dialog.get_by_text("ExternalName Services are YAML-only here", exact=False)).to_be_visible()
    # Deployment without a Service: prefilled create link through the same builder.
    page.goto(f"{BASE}/workloads/deployments?cluster={A}&resource=shop&resourceNamespace=apps&uid=shop-uid", wait_until="domcontentloaded")
    dialog = page.get_by_role("dialog", name="Deployment shop", exact=True)
    expect(dialog.get_by_text("No Service in apps selects these Pods", exact=False)).to_be_visible()
    dialog.get_by_role("link", name="Create a Service for these Pods", exact=True).click()
    expect(page.get_by_text("Prefilled from Deployment/shop", exact=False)).to_be_visible()
    expect(page.get_by_label("Name", exact=True)).to_have_value("shop")
    page.get_by_role("button", name="Review YAML", exact=True).click()
    dry(page)
    [attached] = reviewed_docs(fixture)
    assert attached["metadata"]["namespace"] == "apps" and attached["spec"]["selector"] == {"app": "shop"}, attached
    assert attached["spec"]["ports"] == [{"name": "http", "port": 8080, "targetPort": "http"}], attached


def stored(page):
    return page.evaluate("JSON.stringify([Object.entries(localStorage), Object.entries(sessionStorage)])")


def confirm_secret(page, scope=None, deleted=False):
    (scope or page).get_by_role("button", name="Apply", exact=True).click()
    dialog = page.get_by_role("alertdialog", name="Apply the reviewed Secret?", exact=True)
    if deleted:
        expect(dialog.get_by_text("Keys deleted: old", exact=False)).to_be_visible()
    dialog.get_by_role("textbox").fill("APPLY")
    dialog.get_by_role("button", name="Apply reviewed changes", exact=True).click()
    expect(dialog).to_have_count(0)


def run_step8_forms(page, fixture):
    """Step 8: ConfigMap and Secret forms, explicit per-key choices, hidden Secret values."""
    # New ConfigMap with a text key and a binary file.
    page.goto(f"{BASE}/configuration/configmaps/new", wait_until="domcontentloaded")
    page.get_by_label("Name", exact=True).fill("app-config")
    page.get_by_label("Key", exact=True).fill("app.properties")
    page.get_by_label("Value for app.properties", exact=True).fill("mode=prod")
    page.get_by_role("button", name="Add key", exact=True).click()
    page.get_by_label("Key", exact=True).nth(1).fill("logo.png")
    page.get_by_label("Load logo.png from a file", exact=True).set_input_files({"name": "logo.png", "mimeType": "image/png", "buffer": b"\x89PNG\x00\x01"})
    expect(page.get_by_text("binary, 6 bytes", exact=True)).to_be_visible()
    page.get_by_role("button", name="Add key", exact=True).click()
    page.get_by_label("Key", exact=True).nth(2).fill("app.properties")
    expect(page.get_by_text("choose Replace instead of adding it again", exact=False)).to_be_visible()
    page.get_by_role("button", name="Remove app.properties", exact=True).last.click()
    page.get_by_role("button", name="Review YAML", exact=True).click()
    dry(page)
    [cm] = reviewed_docs(fixture)
    assert cm["kind"] == "ConfigMap" and cm["data"] == {"app.properties": "mode=prod"}, cm
    assert cm["binaryData"] == {"logo.png": base64.b64encode(b"\x89PNG\x00\x01").decode()}, cm
    confirm_apply(page)
    expect(page.get_by_text("Kubernetes accepted the ConfigMap", exact=False)).to_be_visible()
    # Existing ConfigMap: binary data listed, lossless edit with explicit replace/delete.
    page.goto(f"{BASE}/configuration/configmaps?cluster={A}&resource=app&resourceNamespace=apps&uid=cm-uid&detailTab=data", wait_until="domcontentloaded")
    dialog = page.get_by_role("dialog", name="ConfigMap app", exact=True)
    expect(dialog.get_by_text("binary, 6 bytes (binaryData)", exact=True)).to_be_visible()
    dialog.get_by_role("tab", name="Edit form", exact=True).click()
    dialog.get_by_label("Change for level", exact=True).click()
    page.get_by_role("option", name="Replace value", exact=True).click()
    dialog.get_by_label("Value for level", exact=True).fill("warn")
    dialog.get_by_label("Change for logo.png", exact=True).click()
    page.get_by_role("option", name="Delete key", exact=True).click()
    dialog.get_by_role("button", name="Review YAML", exact=True).click()
    dry(dialog)
    assert fixture.reviews[-1]["expected_target"] == {"uid": "cm-uid", "resource_version": "21"}
    assert fixture.reviews[-1]["edit_mode"] == "replace", fixture.reviews[-1]
    expect(dialog.get_by_text("This edit replaces the whole object at the version you reviewed", exact=False)).to_be_visible()
    expect(dialog.get_by_label("Explicitly take conflicting field ownership", exact=False)).to_have_count(0)
    [edited] = reviewed_docs(fixture)
    assert edited["data"] == {"app.properties": "mode=prod\n", "level": "warn"} and "binaryData" not in edited, edited
    assert edited["metadata"]["annotations"] == {"example.com/owner": "team"}, edited
    # Immutable ConfigMap: data locked, explained.
    page.goto(f"{BASE}/configuration/configmaps?cluster={A}&resource=frozen&resourceNamespace=apps&uid=frozen-uid&detailTab=form", wait_until="domcontentloaded")
    dialog = page.get_by_role("dialog", name="ConfigMap frozen", exact=True)
    expect(dialog.get_by_text("This ConfigMap is immutable", exact=False)).to_be_visible()
    expect(dialog.get_by_label("Change for level", exact=True)).to_be_disabled()
    # New Opaque Secret: values hidden in the review, submitted for real, never stored.
    page.goto(f"{BASE}/configuration/secrets/new", wait_until="domcontentloaded")
    page.get_by_label("Name", exact=True).fill("app-creds")
    page.get_by_label("Key", exact=True).fill("password")
    page.get_by_label("Value for password", exact=True).fill("<redacted>")
    expect(page.get_by_text("only stands for a withheld value", exact=False)).to_be_visible()
    expect(page.get_by_role("button", name="Review", exact=True)).to_be_disabled()
    page.get_by_label("Value for password", exact=True).fill(SECRET_MARK)
    page.get_by_role("button", name="Review", exact=True).click()
    preview = page.get_by_label("Secret preview (values hidden)", exact=True)
    expect(preview).to_contain_text("<hidden: 27 bytes>")
    assert SECRET_MARK not in preview.inner_text()
    expect(page.locator(".cm-content")).to_have_count(0)
    expect(page.get_by_role("button", name="Export", exact=True)).to_have_count(0)
    page.get_by_role("button", name="Dry run", exact=True).click()
    expect(page.get_by_role("button", name="Apply", exact=True)).to_be_enabled()
    sent = json.loads(fixture.reviews[-1]["manifest"])
    assert sent["kind"] == "Secret" and sent["type"] == "Opaque" and "stringData" not in sent, sent
    assert base64.b64decode(sent["data"]["password"]).decode() == SECRET_MARK and "secret_keys" not in fixture.reviews[-1]
    assert "edit_mode" not in fixture.reviews[-1], fixture.reviews[-1]
    confirm_secret(page)
    expect(page.get_by_text("the values you entered were cleared from this form", exact=False)).to_be_visible()
    assert SECRET_MARK not in page.content() and SECRET_MARK not in stored(page)
    # TLS and registry types: required keys and structured input.
    page.get_by_label("Secret type", exact=True).click()
    page.get_by_role("option", name="TLS certificate and key", exact=True).click()
    expect(page.get_by_text("tls.crt must be a PEM certificate", exact=False)).to_be_visible()
    page.get_by_label("Value for tls.crt", exact=True).fill("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----")
    page.get_by_label("Value for tls.key", exact=True).fill("-----BEGIN PRIVATE KEY-----\nMIGH\n-----END PRIVATE KEY-----")
    expect(page.get_by_text("tls.crt must be a PEM certificate", exact=False)).to_have_count(0)
    page.get_by_label("Secret type", exact=True).click()
    page.get_by_role("option", name="Registry credentials (image pull)", exact=True).click()
    page.get_by_label("Name", exact=True).fill("pull")
    page.get_by_label("Registry server", exact=True).fill("registry.example.com")
    page.get_by_label("Registry username", exact=True).fill("robot")
    page.get_by_label("Registry password", exact=True).fill(SECRET_MARK)
    expect(page.get_by_text("does not log in to the registry", exact=False)).to_be_visible()
    page.get_by_role("button", name="Review", exact=True).click()
    page.get_by_role("button", name="Dry run", exact=True).click()
    expect(page.get_by_role("button", name="Apply", exact=True)).to_be_enabled()
    sent = json.loads(fixture.reviews[-1]["manifest"])
    config = json.loads(base64.b64decode(sent["data"][".dockerconfigjson"]))
    assert sent["type"] == "kubernetes.io/dockerconfigjson" and config["auths"]["registry.example.com"]["username"] == "robot", sent
    assert SECRET_MARK not in page.get_by_label("Secret preview (values hidden)", exact=True).inner_text()
    # Existing Secret: every key needs an explicit choice; kept values never reach the browser.
    page.goto(f"{BASE}/configuration/secrets?cluster={A}&resource=creds&resourceNamespace=apps&uid=secret-uid&detailTab=form", wait_until="domcontentloaded")
    dialog = page.get_by_role("dialog", name="Secret creds", exact=True)
    expect(dialog.get_by_label("Secret type", exact=True)).to_be_disabled()
    expect(dialog.get_by_text("The current value stays on the server", exact=False)).to_have_count(3)
    dialog.get_by_label("Change for token", exact=True).click()
    page.get_by_role("option", name="Replace value", exact=True).click()
    dialog.get_by_label("Value for token", exact=True).fill(NEW_MARK)
    dialog.get_by_label("Change for old", exact=True).click()
    page.get_by_role("option", name="Delete key", exact=True).click()
    dialog.get_by_role("button", name="Review", exact=True).click()
    expect(dialog.get_by_text("Kept unchanged on the server: password", exact=False)).to_be_visible()
    expect(dialog.get_by_text("Deleted on apply: old", exact=False)).to_be_visible()
    dialog.get_by_role("button", name="Dry run", exact=True).click()
    expect(dialog.get_by_role("button", name="Apply", exact=True)).to_be_enabled()
    review = fixture.reviews[-1]
    sent = json.loads(review["manifest"])
    assert review["secret_keys"] == {"keep": ["password"], "remove": ["old"]} and review["edit_mode"] == "replace", review
    assert review["expected_target"] == {"uid": "secret-uid", "resource_version": "31"}, review
    assert list(sent["data"]) == ["token"] and base64.b64decode(sent["data"]["token"]).decode() == NEW_MARK, sent
    assert "<redacted>" not in review["manifest"] and sent["metadata"]["labels"] == {"app": "web"}, sent
    confirm_secret(page, dialog, deleted=True)
    assert fixture.executions[-1]["secret_keys"] == {"keep": ["password"], "remove": ["old"]} and fixture.executions[-1]["edit_mode"] == "replace"
    assert NEW_MARK not in stored(page)


def edit(page, text):
    editor = page.locator(".cm-content[contenteditable=true]")
    expect(editor).to_be_visible()
    editor.fill(text)


def dry(page):
    page.get_by_role("button", name="Dry run & diff", exact=True).click()
    expect(page.get_by_role("button", name="Apply", exact=True)).to_be_enabled()


def confirm_apply(page):
    page.get_by_role("button", name="Apply", exact=True).click()
    dialog = page.get_by_role("alertdialog", name="Apply reviewed YAML?", exact=True)
    expect(
        dialog.get_by_role("button", name="Apply reviewed changes", exact=True)
    ).to_be_disabled()
    dialog.get_by_role("textbox").fill("APPLY")
    dialog.get_by_role("button", name="Apply reviewed changes", exact=True).click()
    expect(dialog).to_have_count(0)


def run(browser, role):
    expect.set_options(timeout=15000)
    context = browser.new_context(viewport={"width": 1280, "height": 960})
    fixture = Fixtures(role)
    context.route("**/api/v1/**", fixture.route)
    context.add_init_script(f"localStorage.setItem('kplatform.selectedCluster', '{A}')")
    page = context.new_page()
    page.set_default_navigation_timeout(60000)
    try:
        page.goto(BASE + "/kubernetes/apply", wait_until="domcontentloaded")
        if role == "viewer":
            expect(page.get_by_text("Access restricted", exact=True)).to_be_visible()
            page.goto(
                f"{BASE}/workloads/deployments?cluster={A}&resource=demo&resourceNamespace=apps&uid=old-uid&detailTab=yaml",
                wait_until="domcontentloaded",
            )
            expect(page.get_by_role("dialog", name="Deployment demo")).to_be_visible()
            expect(
                page.get_by_role("button", name="Dry run & diff", exact=True)
            ).to_have_count(0)
            expect(page.get_by_role("button", name="Delete", exact=True)).to_have_count(
                0
            )
            assert (
                not fixture.reviews and not fixture.executions and not fixture.actions
            )
            print(
                "PASS viewer: mutation page/controls withheld; zero synthetic writes",
                flush=True,
            )
            return
        edit(page, CONFIG)
        expect(page.get_by_role("button", name="Apply", exact=True)).to_be_disabled()
        dry(page)
        page.get_by_label("Default namespace", exact=True).fill("other")
        expect(page.get_by_role("button", name="Apply", exact=True)).to_be_disabled()
        expect(
            page.get_by_text(
                "The manifest, namespace, options or target changed", exact=False
            )
        ).to_be_visible()
        dry(page)
        edit(page, CONFIG + "\n")
        expect(page.get_by_role("button", name="Apply", exact=True)).to_be_disabled()
        page.get_by_label(
            "Explicitly take conflicting field ownership", exact=True
        ).check()
        expect(
            page.get_by_role("button", name="Dry run & diff", exact=True)
        ).to_be_disabled()
        page.get_by_label("Field ownership confirmation").fill("TAKE OWNERSHIP")
        dry(page)
        assert fixture.reviews[-1]["force_conflicts"] is True
        assert fixture.reviews[-1]["force_confirmation"] == "TAKE OWNERSHIP"
        page.get_by_label(
            "Explicitly take conflicting field ownership", exact=True
        ).uncheck()
        expect(page.get_by_role("button", name="Apply", exact=True)).to_be_disabled()
        dry(page)
        confirm_apply(page)
        expect(page.get_by_text("Execution results:", exact=False)).to_be_visible()
        assert len(fixture.executions) == 1
        fixture.expired = True
        page.get_by_role("button", name="Dry run & diff", exact=True).click()
        expect(page.get_by_text("or the review expired", exact=False)).to_be_visible()
        expect(page.get_by_role("button", name="Apply", exact=True)).to_be_disabled()
        fixture.expired = False
        fixture.partial = True
        dry(page)
        confirm_apply(page)
        expect(
            page.get_by_text("Mutation outcome is uncertain", exact=False)
        ).to_be_visible()
        expect(page.get_by_text("skipped", exact=True)).to_be_visible()
        edit(
            page,
            "apiVersion: v1\nkind: Secret\nmetadata: {name: synthetic}\nstringData: {token: synthetic-not-a-real-secret}\n",
        )
        expect(page.get_by_role("button", name="Export", exact=True)).to_be_disabled()
        assert "synthetic-not-a-real-secret" not in page.evaluate(
            "JSON.stringify([localStorage, sessionStorage])"
        )
        fixture.partial = False
        page.goto(
            f"{BASE}/workloads/deployments?cluster={A}&resource=demo&resourceNamespace=apps&uid=old-uid&detailTab=yaml",
            wait_until="domcontentloaded",
        )
        dialog = page.get_by_role("dialog", name="Deployment demo", exact=True)
        expect(dialog).to_be_visible()
        dry(dialog)
        assert fixture.reviews[-1]["expected_target"] == {
            "uid": "old-uid",
            "resource_version": "7",
        }
        fixture.version = "8"
        dialog.get_by_role(
            "button", name="Refresh resource details", exact=True
        ).click()
        expect(dialog.get_by_role("button", name="Apply", exact=True)).to_be_disabled()
        expect(
            dialog.get_by_text(
                "The manifest, namespace, options or target changed", exact=False
            )
        ).to_be_visible()
        dialog.get_by_role("tab", name="Overview", exact=True).click()
        dialog.get_by_role("button", name="Scale", exact=True).click()
        scale = page.get_by_role("dialog", name="Scale demo", exact=True)
        scale.get_by_label("Replicas", exact=True).fill("3")
        scale.get_by_role("button", name="Scale to 3", exact=True).click()
        expect(scale).to_have_count(0)
        assert "scale" in fixture.actions
        dialog.get_by_role("button", name="Scaling policy", exact=True).click()
        policy = page.get_by_role("dialog", name="Update scaling policy", exact=True)
        policy.get_by_role("button", name="Remove policy", exact=True).click()
        removal = page.get_by_role(
            "alertdialog", name="Remove scaling policy for demo?", exact=True
        )
        expect(
            removal.get_by_role("button", name="Remove policy", exact=True)
        ).to_be_disabled()
        removal.get_by_role("textbox").fill("demo")
        removal.get_by_role("button", name="Remove policy", exact=True).click()
        expect(policy).to_have_count(0)
        assert "policy-delete" in fixture.actions
        dialog.get_by_role("button", name="Delete", exact=True).click()
        deletion = page.get_by_role(
            "alertdialog", name="Delete deployment demo?", exact=True
        )
        expect(
            deletion.get_by_role("button", name="Delete", exact=True)
        ).to_be_disabled()
        deletion.get_by_role("textbox").fill("demo")
        deletion.get_by_role("button", name="Delete", exact=True).click()
        expect(dialog).to_have_count(0)
        assert "delete" in fixture.actions
        print(
            f"PASS {role}: exact review intent/expiry/force/typed confirmation, partial outcomes, masked export, target-version invalidation and guarded actions",
            flush=True,
        )
    finally:
        context.close()


if __name__ == "__main__":
    for _ in range(30):
        try:
            with urllib.request.urlopen(BASE, timeout=3) as response:
                if response.status == 200:
                    break
        except OSError:
            time.sleep(0.5)
    else:
        raise RuntimeError("Frontend did not become ready")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            for role in ROLES:
                run(browser, role)
                run_forms(browser, role)
        finally:
            browser.close()

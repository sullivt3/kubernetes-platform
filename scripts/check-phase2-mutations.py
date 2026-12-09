"""Fixture-only browser acceptance for Phase 2 reviewed mutations and Step 4/5 forms.

All API requests are intercepted. Writes modify only this process's synthetic
responses; nothing reaches FastAPI, Fedora, or saved credentials. Requires a
current UI on PHASE2_UI_BASE (default http://127.0.0.1:3001).
"""

from __future__ import annotations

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
            for kind in ("pods", "replicasets", "deployments", "statefulsets", "daemonsets"):
                page.goto(f"{BASE}/workloads/{kind}/new", wait_until="domcontentloaded")
                expect(page.get_by_text("Access restricted", exact=True)).to_be_visible()
            page.goto(owned, wait_until="domcontentloaded")
            dialog = page.get_by_role("dialog", name="ReplicaSet owned-rs", exact=True)
            expect(dialog.get_by_role("link", name="Deployment/web", exact=True)).to_be_visible()
            expect(dialog.get_by_role("tab", name="Edit form", exact=True)).to_have_count(0)
            expect(dialog.get_by_role("checkbox")).to_have_count(0)
            page.goto(stateful, wait_until="domcontentloaded")
            dialog = page.get_by_role("dialog", name="StatefulSet db", exact=True)
            expect(dialog.get_by_text("was not found in this namespace", exact=False)).to_be_visible()
            expect(dialog.get_by_role("tab", name="Edit form", exact=True)).to_have_count(0)
            assert not fixture.reviews and not fixture.executions
            print("PASS viewer forms: create pages/edit form withheld; owner link and StatefulSet storage panel kept; zero writes", flush=True)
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
        print(
            f"PASS {role} forms: two-container Pod, standalone ReplicaSet, Deployment+Service, owner acknowledgement, "
            "lossless identity-bound owned edit and accepted-vs-observed notice; StatefulSet+headless Service with claims, "
            "DaemonSet without replicas and node preview, StatefulSet identity/storage panel, immutable storage and OnDelete wording",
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
            for role in ("platform-admin", "operator", "viewer"):
                run(browser, role)
                run_forms(browser, role)
        finally:
            browser.close()

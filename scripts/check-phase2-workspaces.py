"""Read-only fixture UI acceptance for Phase 2 Step 2.

Run a current local frontend on PHASE2_UI_BASE (default http://127.0.0.1:3001),
then source scripts/dev-env.sh and run this script. All API calls are intercepted;
no sign-in, cluster access, real credentials or workload mutations are required.
"""

from __future__ import annotations

import os
import re
import time
import urllib.request
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

A = "11111111-1111-1111-1111-111111111111"
B = "22222222-2222-2222-2222-222222222222"
KINDS = {
    "pods": ("Pod", "workloads"),
    "deployments": ("Deployment", "workloads"),
    "replicasets": ("ReplicaSet", "workloads"),
    "statefulsets": ("StatefulSet", "workloads"),
    "daemonsets": ("DaemonSet", "workloads"),
    "jobs": ("Job", "workloads"),
    "cronjobs": ("CronJob", "workloads"),
    "services": ("Service", "networking"),
    "configmaps": ("ConfigMap", "configuration"),
    "secrets": ("Secret", "configuration"),
}
BASE = os.environ.get("PHASE2_UI_BASE", "http://127.0.0.1:3001")
ROLES = tuple(os.environ.get("PHASE2_ROLES", "platform-admin,operator,viewer").split(","))


def coverage(partial=False):
    return {
        "observed_at": "2026-12-08T12:00:00Z",
        "partial": partial,
        "sources": {
            "objects": {
                "state": "partial" if partial else "complete",
                "truncated": partial,
            }
        },
    }


class Fixtures:
    def __init__(self, role):
        self.role = role
        self.mode = "normal"
        self.mutations = []
        self.held = []

    def route(self, route):
        request = route.request
        path = urlsplit(request.url).path
        if request.method != "GET":
            self.mutations.append(path)
            route.abort()
            return
        if path.endswith("/auth/session"):
            permissions = [
                "clusters.read",
                "catalog.read",
                "system.read",
                "operations.read",
            ]
            if self.role != "viewer":
                permissions += ["clusters.write", "terminal.exec", "secrets.reveal"]
            route.fulfill(
                json={
                    "authenticated": True,
                    "auth_mode": "dev",
                    "login_url": "/",
                    "user": {
                        "id": A,
                        "subject": "fixture",
                        "display_name": "Workspace fixture",
                        "is_platform_admin": False,
                    },
                    "organizations": [],
                    "context": {
                        "organization_id": A,
                        "project_id": A,
                        "roles": [self.role],
                        "permissions": permissions,
                    },
                }
            )
        elif path == "/api/v1/clusters":
            route.fulfill(
                json=[
                    {
                        "id": cid,
                        "name": name,
                        "connected": True,
                        "origin": "imported",
                        "lifecycle_state": "active",
                        "distribution": "kubeadm",
                        "health": None,
                        "node_count": 0,
                        "health_error": None,
                        "observed_at": None,
                        "kubernetes_version": None,
                        "created_at": "2026-12-08T00:00:00Z",
                        "active_operation_id": None,
                    }
                    for cid, name in [(A, "fixture-a"), (B, "fixture-b")]
                ]
            )
        elif path.endswith("/namespaces"):
            if self.mode == "namespace-failure":
                route.fulfill(
                    status=503,
                    json={
                        "error": {
                            "code": "cluster_unreachable",
                            "message": "Namespace inventory unavailable",
                        }
                    },
                )
                return
            route.fulfill(
                json={
                    "items": [
                        {"name": "apps", "pods": {"total": 1}, "status": "Active"}
                    ],
                    "coverage": coverage(),
                    "truncated": False,
                }
            )
        elif "/resources/" in path:
            parts = path.split("/resources/")[1].split("/")
            key = parts[0]
            row = {
                "name": "demo",
                "namespace": "apps",
                "uid": "old-uid",
                "labels": {},
                "created": None,
                "ready": "1/1",
                "phase": "Running",
                "status": "Running",
                "replicas": 1,
                "images": [],
                "ports": [],
                "keys": [],
                "owners": [{"kind": "Deployment", "name": "owner", "uid": "owner-uid"}],
            }
            if len(parts) == 1:
                if self.mode == "list-hold":
                    self.held.append(route)
                elif self.mode == "list-empty":
                    route.fulfill(
                        json={"items": [], "coverage": coverage(), "truncated": False}
                    )
                elif self.mode == "list-denied":
                    route.fulfill(
                        status=403,
                        json={
                            "error": {
                                "code": "permission_denied",
                                "message": "Controlled access denied",
                            }
                        },
                    )
                elif self.mode == "list-failure":
                    route.fulfill(
                        status=503,
                        json={
                            "error": {
                                "code": "cluster_unreachable",
                                "message": "Controlled read failure",
                            }
                        },
                    )
                else:
                    route.fulfill(
                        json={
                            "items": [row],
                            "coverage": coverage(True),
                            "truncated": True,
                        }
                    )
            elif self.mode == "hold":
                self.held.append(route)
            elif self.mode == "missing":
                route.fulfill(
                    status=404,
                    json={
                        "error": {
                            "code": "not_found_in_cluster",
                            "message": "Fixture deleted",
                        }
                    },
                )
            else:
                kind = KINDS[key][0]
                uid = "replacement-uid" if self.mode == "replaced" else "old-uid"
                if parts[-1] == "owner":
                    row["name"], uid = "owner", "owner-uid"
                row["uid"] = uid
                route.fulfill(
                    json={
                        "kind": kind,
                        "summary": row,
                        "object": {
                            "apiVersion": "v1",
                            "kind": kind,
                            "metadata": {
                                "name": "demo",
                                "namespace": "apps",
                                "uid": uid,
                            },
                        },
                        "yaml": f"kind: {kind}\nmetadata:\n  name: demo\n",
                        "events": [],
                        "coverage": coverage(),
                        "capabilities": {
                            "scale": key == "deployments",
                            "restart": key == "deployments",
                            "delete": True,
                            "namespaced": True,
                        },
                    }
                )
        elif path.endswith("/stream/changes"):
            route.fulfill(
                content_type="text/event-stream", body="event: ready\ndata: {}\n\n"
            )
        elif path.endswith("/operations"):
            route.fulfill(json={"items": [], "total": 0, "limit": 20, "offset": 0})
        else:
            route.fulfill(
                status=404,
                json={
                    "error": {
                        "code": "fixture_unavailable",
                        "message": "No fixture for optional source",
                    }
                },
            )


def run(browser, role):
    expect.set_options(timeout=15000)
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    fixtures = Fixtures(role)
    context.route("**/api/v1/**", fixtures.route)
    context.add_init_script(f"localStorage.setItem('kplatform.selectedCluster', '{B}')")
    page = context.new_page()
    page.set_default_navigation_timeout(60000)
    try:
        for key, (kind, family) in KINDS.items():
            fixtures.mode = "normal"
            page.goto(
                f"{BASE}/{family}/{key}?cluster={A}&namespace=apps&filter=dem",
                wait_until="domcontentloaded",
            )
            expect(page.get_by_role("button", name="demo", exact=True)).to_be_visible()
            expect(page.locator("header")).to_contain_text("fixture-a")
            expect(page.get_by_text("Partial coverage:", exact=False)).to_be_visible()
            page.get_by_role("button", name="demo", exact=True).focus()
            page.keyboard.press("Enter")
            dialog = page.get_by_role("dialog", name=f"{kind} demo", exact=True)
            expect(dialog).to_be_visible()
            expect(page).to_have_url(re.compile("uid=old-uid"))
            expect(
                dialog.get_by_role("link", name="Deployment/owner")
            ).to_have_attribute("href", re.compile("uid=owner-uid"))
            expect(
                dialog.get_by_role("button", name="Delete", exact=True)
            ).to_have_count(0 if role == "viewer" else 1)
            dialog.get_by_role("tab", name="Events", exact=False).click()
            expect(
                dialog.get_by_text("Kubernetes returned no events for this object.", exact=False)
            ).to_be_visible()
            if key == "replicasets":
                dialog.get_by_role("link", name="Deployment/owner").click()
                expect(
                    page.get_by_role("dialog", name="Deployment owner", exact=True)
                ).to_be_visible()
                expect(page).to_have_url(re.compile("uid=owner-uid"))
                page.go_back(wait_until="domcontentloaded")
                expect(
                    page.get_by_role("dialog", name="ReplicaSet demo", exact=True)
                ).to_be_visible()
            if key != "deployments":
                continue
            page.reload(wait_until="domcontentloaded")
            dialog = page.get_by_role("dialog", name=f"{kind} demo", exact=True)
            expect(
                dialog.get_by_role("tab", name="Events", exact=False)
            ).to_have_attribute("data-state", "active")
            page.go_back(wait_until="domcontentloaded")
            expect(
                dialog.get_by_role("tab", name="Overview", exact=True)
            ).to_have_attribute("data-state", "active")
            page.go_forward(wait_until="domcontentloaded")
            expect(
                dialog.get_by_role("tab", name="Events", exact=False)
            ).to_have_attribute("data-state", "active")
            fixtures.mode = "replaced"
            expect(
                dialog.get_by_text(
                    "This search result is no longer the same object.", exact=False
                )
            ).to_be_visible(timeout=15000)
            expect(
                dialog.get_by_role("button", name="Delete", exact=True)
            ).to_have_count(0)
            expect(dialog.get_by_role("tab")).to_have_count(0)
            fixtures.mode = "missing"
            page.reload(wait_until="domcontentloaded")
            expect(page.get_by_text("Resource not found", exact=True)).to_be_visible()
            expect(page.get_by_role("button", name="Delete", exact=True)).to_have_count(
                0
            )
        # A legacy unpinned link pins its first verified UID for this dialog lifetime.
        fixtures.mode = "normal"
        page.goto(
            f"{BASE}/workloads/deployments?cluster={A}&resource=demo&resourceNamespace=apps",
            wait_until="domcontentloaded",
        )
        dialog = page.get_by_role("dialog", name="Deployment demo", exact=True)
        expect(dialog.get_by_role("tab", name="Overview", exact=True)).to_be_visible()
        fixtures.mode = "replaced"
        expect(
            dialog.get_by_text(
                "This search result is no longer the same object.", exact=False
            )
        ).to_be_visible(timeout=15000)
        expect(dialog.get_by_role("button", name="Delete", exact=True)).to_have_count(0)
        # Switching cluster aborts an obsolete detail read rather than rendering it.
        fixtures.mode = "hold"
        page.goto(
            f"{BASE}/workloads/deployments?cluster={A}&resource=demo&resourceNamespace=apps&uid=old-uid",
            wait_until="domcontentloaded",
        )
        page.wait_for_function("document.querySelector('[role=dialog]') !== null")
        with page.expect_event(
            "requestfailed",
            predicate=lambda request: "/resources/deployments/apps/demo" in request.url,
        ):
            page.evaluate(
                f"localStorage.setItem('kplatform.selectedCluster', '{B}'); window.dispatchEvent(new Event('kplatform:selected-cluster'))"
            )
        expect(page.get_by_role("dialog")).to_have_count(0)
        for mode, message in [
            ("list-empty", "No deployments"),
            ("list-denied", "Controlled access denied"),
            ("namespace-failure", "Namespace choices could not be read;"),
        ]:
            fixtures.mode = mode
            page.goto(
                f"{BASE}/workloads/deployments?cluster={A}",
                wait_until="domcontentloaded",
            )
            expect(page.get_by_text(message, exact=False)).to_be_visible()
            if mode == "namespace-failure":
                expect(
                    page.get_by_role("button", name="demo", exact=True)
                ).to_be_visible()
        fixtures.mode = "list-hold"
        page.goto(
            f"{BASE}/workloads/deployments?cluster={A}", wait_until="domcontentloaded"
        )
        expect(page.get_by_label("Loading", exact=True)).to_be_visible()
        expect(page.get_by_text("No deployments", exact=True)).to_have_count(0)
        fixtures.mode = "normal"
        page.goto(
            f"{BASE}/workloads/deployments?cluster={A}&namespace=apps&filter=dem",
            wait_until="domcontentloaded",
        )
        expect(page.get_by_role("button", name="demo", exact=True)).to_be_visible()
        name_filter = page.get_by_label("Filter by name")
        name_filter.fill("")
        name_filter.press_sequentially("DEMO")
        expect(name_filter).to_have_value("DEMO")
        expect(page).to_have_url(re.compile("filter=DEMO"))
        expect(page.get_by_role("button", name="demo", exact=True)).to_be_visible()
        fixtures.mode = "list-failure"
        page.get_by_role("button", name="Refresh deployments", exact=True).click()
        expect(
            page.get_by_text("Showing last-known objects", exact=False)
        ).to_be_visible()
        fixtures.mode = "normal"
        page.evaluate(
            f"localStorage.setItem('kplatform.selectedCluster', '{B}'); window.dispatchEvent(new Event('kplatform:selected-cluster'))"
        )
        expect(page).to_have_url(f"{BASE}/workloads/deployments?cluster={B}")
        expect(page.get_by_label("Filter by name")).to_have_value("")
        expect(page.get_by_role("dialog")).to_have_count(0)
        page.set_viewport_size({"width": 390, "height": 844})
        expect(page.get_by_role("button", name="demo", exact=True)).to_be_visible()
        page.get_by_role("button", name="demo", exact=True).click()
        expect(page.get_by_role("dialog", name="Deployment demo")).to_be_visible()
        assert not fixtures.mutations, fixtures.mutations
        print(
            f"PASS {role}: ten kinds, pinned identity/tabs/history, partial/failed reads, context reset, keyboard/mobile; no mutations"
        )
    finally:
        context.close()


if __name__ == "__main__":
    for attempt in range(30):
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
        finally:
            browser.close()

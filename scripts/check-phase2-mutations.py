"""Fixture-only browser acceptance for Phase 2 reviewed mutations.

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
        finally:
            browser.close()

"""Repeatable Phase 1 UI acceptance with synthetic resource responses.

Run after `source scripts/dev-env.sh` with the local UI/API/Keycloak running:
    python scripts/check-phase1-ui.py
Uses existing OIDC test accounts, creates no infrastructure/cluster registrations,
blocks browser mutations, logs out, and writes only allowlisted test outcomes.
This is fixture-based UI coverage; Step 9 owns live end-to-end qualification.
"""

from __future__ import annotations

import copy
import json
import os
import re
import runpy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Error, expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
HELPERS = runpy.run_path(str(ROOT / "scripts/check-oidc.py"))
A = "11111111-1111-1111-1111-111111111111"
B = "22222222-2222-2222-2222-222222222222"
PATH = "/api/v1/search/resources"


def cluster(cid, name):
    return {
        "id": cid,
        "name": name,
        "distribution": "kubeadm",
        "origin": "imported",
        "lifecycle_state": "active",
        "connected": True,
        "health": None,
        "health_error": None,
        "observed_at": None,
        "node_count": 0,
        "kubernetes_version": None,
        "created_at": "2026-12-07T00:00:00Z",
        "active_operation_id": None,
    }


def hit(cid=A, namespace="apps", name="acceptance-service"):
    return {
        "kind": "service",
        "name": name,
        "resource_id": "acceptance-uid",
        "cluster_id": cid,
        "cluster_name": "acceptance-a" if cid == A else "acceptance-b",
        "namespace": namespace,
        "status": "ClusterIP",
        "source": "live_api",
        "observed_at": datetime.now(UTC).isoformat(),
    }


def result(query, items=None, partial=False):
    return {
        "query": query,
        "scope": "authorized_clusters",
        "cluster_id": None,
        "items": items if items is not None else [hit()],
        "partial": partial,
        "results_truncated": partial,
        "clusters_truncated": False,
        "elapsed_ms": 1,
        "limits": {"clusters": 8},
        "coverage": [
            {
                "kind": "service",
                "cluster_id": A,
                "state": "timeout" if partial else "complete",
                "scanned": 1,
                "message": None,
            }
        ],
    }


class Fixtures:
    def __init__(self):
        self.calls = []
        self.held = []
        self.mutations = []
        self.mode = "success"
        self.search_failures = 0
        self.auth_session = None

    def route(self, route):
        request = route.request
        path = urlsplit(request.url).path
        if request.method != "GET":
            self.mutations.append(path)
            route.abort()
            return
        if path == "/api/v1/auth/session" and self.auth_session is not None:
            route.fulfill(json=self.auth_session)
        elif path == "/api/v1/clusters":
            route.fulfill(json=[cluster(A, "acceptance-a"), cluster(B, "acceptance-b")])
        elif path == "/api/v1/machines":
            route.fulfill(json=[])
        elif path == "/api/v1/operations/stream/changes":
            route.fulfill(
                content_type="text/event-stream", body="event: ready\ndata: {}\n\n"
            )
        elif path == "/api/v1/operations":
            route.fulfill(json={"items": [], "total": 0, "limit": 20, "offset": 0})
        elif path == "/api/v1/audit-events":
            route.fulfill(json={"items": [], "total": 0, "limit": 8, "offset": 0})
        elif path == PATH:
            params = parse_qs(urlsplit(request.url).query)
            self.calls.append(params)
            query = params["q"][0]
            if query == "hold":
                self.held.append(route)
            elif query == "failure" and self.search_failures == 0:
                self.search_failures += 1
                route.fulfill(
                    status=503,
                    json={
                        "error": {
                            "code": "controlled_failure",
                            "message": "Acceptance source unavailable",
                        }
                    },
                )
            elif query == "empty":
                route.fulfill(json=result(query, []))
            elif query == "many":
                route.fulfill(
                    json=result(
                        query, [hit(name=f"many-{i}") for i in range(15)], partial=True
                    )
                )
            elif query == "cross":
                route.fulfill(json=result(query, [hit(), hit(B), hit(A, "other-apps")]))
            else:
                route.fulfill(json=result(query))
        elif path.startswith("/api/v1/clusters/"):
            # Never forward fixture IDs to the real cluster API.
            if "/resources/services/" not in path:
                route.fulfill(
                    status=404,
                    json={
                        "error": {
                            "code": "not_found",
                            "message": "Fixture target missing",
                        }
                    },
                )
                return
            if self.mode == "deleted":
                route.fulfill(
                    status=404,
                    json={
                        "error": {
                            "code": "not_found_in_cluster",
                            "message": "Fixture deleted",
                        }
                    },
                )
                return
            ns, name = path.rsplit("/", 2)[1:]
            uid = "different-uid" if self.mode == "replaced" else "acceptance-uid"
            route.fulfill(
                json={
                    "kind": "Service",
                    "summary": {
                        "name": name,
                        "namespace": ns,
                        "type": "ClusterIP",
                        "labels": {},
                        "created": None,
                    },
                    "object": {
                        "apiVersion": "v1",
                        "kind": "Service",
                        "metadata": {"name": name, "namespace": ns, "uid": uid},
                    },
                    "yaml": "kind: Service\n",
                    "events": [],
                    "capabilities": {
                        "scale": False,
                        "restart": False,
                        "delete": True,
                        "namespaced": True,
                    },
                }
            )
        else:
            route.continue_()  # Local authentication/catalog/readiness; no remote resource endpoints.


def field(dialog):
    return dialog.get_by_role("combobox", name="Search query", exact=True)


def group(dialog):
    return dialog.get_by_role("group", name="Resources · Services", exact=True)


def run_role(browser, role, password):
    context, page, session = HELPERS["login"](browser, role, password)
    fixtures = Fixtures()
    page.set_default_timeout(30000)
    try:
        context.route("**/api/v1/**", fixtures.route)
        page.reload()
        page.get_by_role(
            "button", name="Search pages and operations and resources", exact=True
        ).click()
        dialog = page.get_by_role("dialog", name="Search", exact=True)
        field(dialog).fill("Nodes")
        expect(
            dialog.get_by_role("listbox")
            .get_by_role("option")
            .filter(has_text=re.compile("^Nodes$"))
        ).to_be_visible()
        expect(
            dialog.get_by_text(
                "Choose a cluster in the top bar, or select All authorized clusters.",
                exact=True,
            )
        ).to_be_visible()
        assert not fixtures.calls
        dialog.get_by_label("Resource search scope").select_option("all")
        dialog.get_by_label("Resource search type").select_option("service")
        field(dialog).fill("x")
        # Deterministic debounce boundary; don't pause the clock until controls are open.
        page.clock.install()
        page.clock.pause_at(datetime.now(UTC) + timedelta(seconds=1))
        before = len(fixtures.calls)
        field(dialog).fill("deb")
        page.clock.fast_forward(100)
        field(dialog).fill("debounce")
        page.clock.fast_forward(299)
        assert len(fixtures.calls) == before
        page.clock.fast_forward(1)
        page.clock.resume()
        expect(group(dialog).get_by_role("option")).to_have_count(1)
        assert fixtures.calls[-1]["q"] == ["debounce"]
        assert fixtures.calls[-1]["limit"] == ["50"]
        assert "cluster_id" not in fixtures.calls[-1]
        # Match comes from server metadata, not the visible name/command filter.
        expect(group(dialog)).to_contain_text("acceptance-service")
        field(dialog).fill("hold")
        expect(group(dialog)).to_have_count(0)
        page.wait_for_timeout(450)
        assert fixtures.held
        with page.expect_event(
            "requestfailed",
            predicate=lambda request: (
                parse_qs(urlsplit(request.url).query).get("q") == ["hold"]
            ),
        ):
            field(dialog).fill("next")
        expect(group(dialog).get_by_role("option")).to_have_count(1)
        field(dialog).fill("hold")
        page.wait_for_timeout(450)
        with page.expect_event(
            "requestfailed",
            predicate=lambda request: (
                parse_qs(urlsplit(request.url).query).get("q") == ["hold"]
            ),
        ):
            dialog.get_by_label("Resource search scope").select_option("selected")
        expect(
            dialog.get_by_text(
                "Choose a cluster in the top bar, or select All authorized clusters.",
                exact=True,
            )
        ).to_be_visible()
        with page.expect_request(
            lambda request: parse_qs(urlsplit(request.url).query).get("q") == ["hold"]
        ):
            dialog.get_by_label("Resource search scope").select_option("all")
        with page.expect_event(
            "requestfailed",
            predicate=lambda request: (
                parse_qs(urlsplit(request.url).query).get("q") == ["hold"]
            ),
        ):
            field(dialog).fill("many")
        expect(group(dialog).get_by_role("option")).to_have_count(10)
        expect(
            dialog.get_by_text("Partial or limited results.", exact=False)
        ).to_be_visible()
        field(dialog).fill("failure")
        expect(
            dialog.get_by_role("button", name="Retry resource search", exact=True)
        ).to_be_visible()
        expect(group(dialog)).to_have_count(0)
        dialog.get_by_role("button", name="Retry resource search", exact=True).click()
        expect(group(dialog).get_by_role("option")).to_have_count(1)
        field(dialog).fill("empty")
        expect(
            dialog.get_by_text(
                "No matching pages, recent operations or resources.", exact=True
            )
        ).to_be_visible()
        field(dialog).fill("hold")
        expect(group(dialog)).to_have_count(0)
        page.wait_for_timeout(450)
        with page.expect_event(
            "requestfailed",
            predicate=lambda request: (
                parse_qs(urlsplit(request.url).query).get("q") == ["hold"]
            ),
        ):
            field(dialog).press("Escape")
        # Reopening clears prior results, input and broader scope.
        page.keyboard.press("Control+k")
        dialog = page.get_by_role("dialog", name="Search", exact=True)
        expect(field(dialog)).to_have_value("")
        expect(dialog.get_by_label("Resource search scope")).to_have_value("selected")
        dialog.get_by_label("Resource search scope").select_option("all")
        dialog.get_by_label("Resource search type").select_option("service")
        field(dialog).fill("cross")
        target = group(dialog).get_by_role("option").filter(has_text="acceptance-b")
        expect(target).to_be_visible()
        for _ in range(100):
            if target.get_attribute("aria-selected") == "true":
                break
            field(dialog).press("ArrowDown")
        assert target.get_attribute("aria-selected") == "true"
        field(dialog).press("Enter")
        expect(page).to_have_url(re.compile("cluster=" + B))
        details = page.get_by_role(
            "dialog", name="Service acceptance-service", exact=True
        )
        expect(details).to_be_visible()
        expect(page.locator("header")).to_contain_text("acceptance-b")
        expect(details.get_by_role("button", name="Delete", exact=True)).to_have_count(
            0 if role == "viewer" else 1
        )
        fixtures.mode = "replaced"
        page.reload()
        expect(
            page.get_by_text(
                "This search result is no longer the same object.", exact=False
            )
        ).to_be_visible()
        expect(page.get_by_role("button", name="Delete", exact=True)).to_have_count(0)
        fixtures.mode = "deleted"
        page.reload()
        expect(page.get_by_text("Resource not found", exact=True)).to_be_visible()
        # Simulate an account-context refresh; actual cross-tenant authority is
        # separately tested by test_phase1_acceptance.py, not by this fixture.
        fixtures.auth_session = copy.deepcopy(session)
        fixtures.auth_session["context"]["project_id"] = B
        page.evaluate("window.dispatchEvent(new Event('platform-auth-expired'))")
        expect(page).to_have_url(HELPERS["BASE"] + "/")
        assert (
            page.evaluate("localStorage.getItem('kplatform.selectedCluster')") is None
        )
        assert not fixtures.mutations
        return {"role": role, "passed": True, "fixture_reads_only": True}
    finally:
        assert (
            context.request.post(
                HELPERS["API"] + "/auth/logout",
                headers=HELPERS["mutation_headers"](context),
            ).status
            == 204
        )
        for held in fixtures.held:
            try:
                held.abort()
            except Error:
                pass  # Already cancelled by the browser AbortController.
        context.unroute_all(behavior="ignoreErrors")
        context.close()


def main():
    password = os.environ.get("KPLATFORM_TEST_USER_PASSWORD")
    if not password:
        raise SystemExit(
            "Source scripts/dev-env.sh to supply the local test-account password."
        )
    os.umask(0o077)
    output = ROOT / ".tools/phase1-step8-validation"
    output.mkdir(parents=True, exist_ok=True)
    results = []
    with sync_playwright() as play:
        browser = play.chromium.launch(headless=True)
        try:
            for role in ("platform-admin", "operator", "viewer"):
                results.append(run_role(browser, role, password))
                print(f"Phase 1 fixture UI acceptance passed: {role}", flush=True)
        finally:
            browser.close()
    (output / "ui.json").write_text(
        json.dumps({"passed": True, "roles": results}, indent=2)
    )


if __name__ == "__main__":
    main()

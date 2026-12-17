"""Fixture UI acceptance for Phase 3 Step 6 (connectivity, moves and removal).

Run a current local frontend on PHASE3_UI_BASE (default http://127.0.0.1:3001), then
source scripts/dev-env.sh and run this script. All API calls are intercepted; no sign-in,
servers or infrastructure are involved. Each role (platform-admin, operator, viewer) checks:
- each SSH result says when and by whom it was produced (the monitor, or a linked operation),
  and a result older than its window reads as unknown;
- SSH liveness, power and Kubernetes node readiness are separate facts;
- the row-actions column stays pinned at the right edge of a table wider than the window;
- the machine page offers the same actions as the list (none for viewers);
- removal says it is record-only; a refusal names its reason; after removal the machine page
  returns to the list.
The only request that is not a GET is the removal under test (refused once, then accepted).
"""

from __future__ import annotations

import importlib.util
import os
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("machines_check", ROOT / "scripts" / "check-phase3-machines.py")
assert _spec and _spec.loader
machines_check = importlib.util.module_from_spec(_spec)
sys.modules["machines_check"] = machines_check
_spec.loader.exec_module(machines_check)
CP, WORKER, VM, DB, CLUSTER = (
    machines_check.CP,
    machines_check.WORKER,
    machines_check.VM,
    machines_check.DB,
    machines_check.CLUSTER,
)
iso, error = machines_check.iso, machines_check.error

BASE = os.environ.get("PHASE3_UI_BASE", "http://127.0.0.1:3001")
ROLES = tuple(os.environ.get("PHASE3_ROLES", "platform-admin,operator,viewer").split(","))
OPERATION = "0e0e0e0e-0000-0000-0000-000000000006"
REFUSAL = (
    'Cannot remove it while "Inspect machine worker-1" is running on worker-1. '
    "Wait for it to finish, or cancel it, then try again."
)


def inventory():
    by_name = {m["name"]: m for m in machines_check.inventory()}
    by_name["cp-1"].update(connectivity_source="monitor", connectivity_operation_id=None)
    # worker-1's last result (by the monitor) is older than its window.
    by_name["worker-1"].update(connectivity_source="monitor", connectivity_operation_id=None)
    by_name["db-1"].update(connectivity_source="operation", connectivity_operation_id=OPERATION)
    return list(by_name.values())


class Fixtures(machines_check.Fixtures):
    def __init__(self, role: str):
        super().__init__(role)
        self.removals: list[str] = []
        self.removed = False

    def route(self, route):
        request = route.request
        split = urlsplit(request.url)
        path = split.path
        if request.method == "DELETE" and path == f"/api/v1/machines/{WORKER}" and self.role != "viewer":
            confirm = parse_qs(split.query).get("confirm", [""])[0]
            self.removals.append(confirm)
            if len(self.removals) == 1:
                route.fulfill(
                    status=409,
                    json={
                        "error": {
                            "code": "conflict",
                            "message": REFUSAL,
                            "details": {"reason": "operation_in_progress", "operation_id": OPERATION},
                        }
                    },
                )
            else:
                self.removed = True
                route.fulfill(status=204, body="")
            return
        if request.method != "GET":
            self.mutations.append(f"{request.method} {path}")
            route.abort()
        elif path == "/api/v1/machines":
            route.fulfill(json=[m for m in inventory() if not (self.removed and m["id"] == WORKER)])
        elif path.startswith("/api/v1/machines/"):
            wanted = path.rsplit("/", 1)[1]
            found = [m for m in inventory() if m["id"] == wanted and not (self.removed and wanted == WORKER)]
            route.fulfill(json=found[0]) if found else route.fulfill(**error(404, "not_found", "Machine not found"))
        else:
            super().route(route)


def row(page, name: str):
    return page.locator("tr[data-machine-id]").filter(has_text=name)


def run(browser, role: str) -> None:
    expect.set_options(timeout=15000)
    writer = role != "viewer"
    # Narrow enough that the machine table is wider than the window.
    context = browser.new_context(viewport={"width": 1000, "height": 900})
    fixtures = Fixtures(role)
    context.route("**/api/v1/**", fixtures.route)
    page = context.new_page()
    page.set_default_navigation_timeout(60000)
    url = f"{BASE}/infrastructure/machines"
    try:
        page.goto(url, wait_until="domcontentloaded")
        cp, worker, db = row(page, "cp-1"), row(page, "worker-1"), row(page, "db-1")

        # Each result: when, and by whom. A stale result reads as unknown.
        expect(cp).to_contain_text("Reachable")
        expect(cp).to_contain_text("by the monitor")
        expect(worker).to_contain_text("Unknown")
        expect(worker).to_contain_text("(too old to trust) by the monitor")
        expect(db).to_contain_text("Host key changed")
        expect(db).to_contain_text("during an operation")
        expect(db.get_by_role("link", name="operation", exact=True)).to_have_attribute(
            "href", f"/operations/{OPERATION}"
        )
        # Node readiness is a separate fact with its own source.
        expect(cp).to_contain_text("Node readiness: on the cluster's page")
        expect(worker).not_to_contain_text("Node readiness")

        # The table is wider than the window; the actions column stays at its right edge.
        container = page.locator("[data-slot=table-container]")
        overflow = container.evaluate("el => el.scrollWidth - el.clientWidth")
        assert overflow > 0, f"the table fits the window ({overflow}px); widen the check"
        header = page.get_by_role("columnheader", name="Actions")
        assert header.evaluate("el => getComputedStyle(el).position") == "sticky"
        right = container.evaluate("el => el.getBoundingClientRect().right")
        if writer:
            button = page.get_by_role("button", name="Actions for cp-1")
            for scroll in (0, overflow // 2):
                container.evaluate(f"el => el.scrollLeft = {scroll}")
                box = button.bounding_box()
                assert box and box["x"] + box["width"] <= right + 1, (scroll, box, right)
                assert box["x"] >= right - 80, (scroll, box, right)
        else:
            expect(page.get_by_role("button", name="Actions for cp-1")).to_have_count(0)

        # The machine page: the same actions as the list, and node readiness as its own fact.
        page.goto(f"{url}/{CP}", wait_until="domcontentloaded")
        expect(page.get_by_role("heading", name="Machine cp-1")).to_be_visible()
        node = page.locator("dl > div").filter(has=page.locator("dt", has_text="Kubernetes node"))
        expect(node.get_by_role("link", name="prod")).to_have_attribute("href", f"/kubernetes/clusters/{CLUSTER}")
        expect(node).to_contain_text("Node readiness is reported by Kubernetes")
        ssh = page.locator("dl > div").filter(has=page.locator("dt", has_text="SSH liveness"))
        expect(ssh).to_contain_text("by the monitor")
        if not writer:
            expect(page.get_by_role("button", name="Actions for cp-1")).to_have_count(0)
            assert not fixtures.mutations, fixtures.mutations
            print(f"PASS {role}: result time and source, stale is unknown, separate node fact, no actions offered")
            return
        page.get_by_role("button", name="Actions for cp-1").click()
        menu = page.get_by_role("menu")
        for item in ("Inspect again", "Accept new host key…"):
            expect(menu.get_by_role("menuitem", name=item)).to_be_enabled()
        # A cluster member cannot be removed; the menu says why.
        expect(menu.get_by_role("menuitem", name="Remove (node of prod)")).to_be_disabled()
        page.keyboard.press("Escape")

        # Removal is record-only and says so; a refusal names its reason.
        page.goto(f"{url}/{WORKER}", wait_until="domcontentloaded")
        page.get_by_role("button", name="Actions for worker-1").click()
        page.get_by_role("menuitem", name="Remove from inventory…").click()
        dialog = page.get_by_role("alertdialog").or_(page.get_by_role("dialog"))
        expect(dialog).to_contain_text("It does not connect to the server")
        expect(dialog).to_contain_text("nothing is changed on the server itself")
        confirm = dialog.get_by_role("button", name="Remove machine")
        expect(confirm).to_be_disabled()
        dialog.get_by_role("textbox").fill("worker-1")
        confirm.click()
        expect(page.get_by_text("Could not remove machine")).to_be_visible()
        expect(page.get_by_text(REFUSAL)).to_be_visible()
        # Refused: the dialog stays open on the same page, so the user can retry or cancel.
        expect(dialog).to_be_visible()
        expect(page).to_have_url(f"{url}/{WORKER}")

        # Accepted: the page returns to the list, which no longer has the machine.
        confirm.click()
        expect(page.get_by_text("Removed worker-1 from the inventory")).to_be_visible()
        expect(page).to_have_url(url)
        expect(row(page, "cp-1")).to_be_visible()
        expect(row(page, "worker-1")).to_have_count(0)
        assert fixtures.removals == ["worker-1", "worker-1"], fixtures.removals

        assert not fixtures.mutations, fixtures.mutations
        print(
            f"PASS {role}: result time and source, stale is unknown, separate node fact, pinned actions, "
            "machine page actions, record-only removal wording, refusal reason, return to list"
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
        finally:
            browser.close()

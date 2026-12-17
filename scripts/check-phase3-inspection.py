"""Read-only fixture UI acceptance for Phase 3 Step 5 (explainable inspection).

Run a current local frontend on PHASE3_UI_BASE (default http://127.0.0.1:3001), then
source scripts/dev-env.sh and run this script. All API calls are intercepted; no sign-in,
servers or infrastructure are involved. The supported-OS matrix and check rules are served
from the backend code itself (app.modules.infrastructure.facts), so the UI is checked
against the published rules. Each role (platform-admin, operator, viewer) checks:
- a failed latest inspection: the inventory and details say so, with the age of the facts;
- a partial inspection: marked, with what could not be read and the rule that applies;
- changes since the previous inspection after an OS upgrade, with the reason;
- per-check rule text and the "Checks and supported systems" reference, and its error state.
Any non-GET request fails the run.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import os
import re
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.modules.infrastructure import facts as facts_mod  # noqa: E402

_spec = importlib.util.spec_from_file_location("machines_check", ROOT / "scripts" / "check-phase3-machines.py")
assert _spec and _spec.loader
machines_check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(machines_check)
CP, WORKER, DB = machines_check.CP, machines_check.WORKER, machines_check.DB
iso, machine, error = machines_check.iso, machines_check.machine, machines_check.error

BASE = os.environ.get("PHASE3_UI_BASE", "http://127.0.0.1:3001")
ROLES = tuple(os.environ.get("PHASE3_ROLES", "platform-admin,operator,viewer").split(","))


def checks(**statuses: tuple[str, str]):
    """All checks passing, except the given ones."""
    labels = {c.key: c.label for c in facts_mod.CHECKS}
    result = [{"key": k, "label": labels[k], "status": "pass", "message": "fine"} for k in facts_mod.CHECK_KEYS]
    for item in result:
        if item["key"] in statuses:
            item["status"], item["message"] = statuses[item["key"]]
    return result


def inventory():
    upgraded = "Fedora Linux 44 (Server Edition) is supported"
    return [
        machine(
            checks=checks(),
            inspection_status="succeeded",
            inspection_attempted_at=iso(-3600),
            inspection_error=None,
            inspection_changes=[
                {
                    "kind": "fact",
                    "key": "pretty_name",
                    "label": "Operating system",
                    "before": "Fedora Linux 42 (Server Edition)",
                    "after": "Fedora Linux 44 (Server Edition)",
                },
                {
                    "kind": "check",
                    "key": "os",
                    "label": "Operating system",
                    "before": "fail",
                    "after": "pass",
                    "reason": upgraded,
                },
            ],
        ),
        machine(
            id=WORKER,
            name="worker-1",
            cluster_role="worker",
            ssh_host="10.0.0.12",
            addresses=[{"type": "primary", "address": "10.0.0.12"}],
            external_id="10.0.0.12:22",
            lifecycle_state="error",
            hardware={"cpu_cores": 4, "memory_mb": None},
            checks=checks(memory=("fail", "the amount of memory could not be determined")),
            inspection_status="partial",
            inspection_attempted_at=iso(-600),
            inspected_at=iso(-600),
            inspection_error="Could not read memory_mb; the inspection output ended early",
            inspection_changes=[],
        ),
        machine(
            id=DB,
            name="db-1",
            cluster_id=None,
            cluster_name=None,
            cluster_role=None,
            ssh_host="10.0.0.14",
            addresses=[{"type": "primary", "address": "10.0.0.14"}],
            external_id="10.0.0.14:22",
            lifecycle_state="unreachable",
            connectivity_status="unreachable",
            connectivity_error="Cannot connect to 10.0.0.14:22: timed out",
            checks=checks(
                swap=("warn", "2048 MB enabled; it is disabled during installation unless the cluster allows swap")
            ),
            inspected_at=iso(-2 * 86400),
            inspection_status="failed",
            inspection_attempted_at=iso(-120),
            inspection_error="Cannot connect to 10.0.0.14:22: timed out",
            inspection_changes=[],
        ),
    ]


def reference():
    return {
        "supported_os": facts_mod.OS_FAMILIES,
        "architectures": sorted(facts_mod.SUPPORTED_ARCH),
        "checks": [dataclasses.asdict(c) for c in facts_mod.CHECKS],
        "required_facts": list(facts_mod.REQUIRED_FACTS),
    }


class Fixtures(machines_check.Fixtures):
    def route(self, route):
        request = route.request
        path = urlsplit(request.url).path
        if request.method != "GET":
            self.mutations.append(f"{request.method} {path}")
            route.abort()
        elif path == "/api/v1/machines":
            route.fulfill(json=inventory())
        elif path.startswith("/api/v1/machines/"):
            found = [m for m in inventory() if m["id"] == path.rsplit("/", 1)[1]]
            route.fulfill(json=found[0]) if found else route.fulfill(**error(404, "not_found", "Machine not found"))
        elif path == "/api/v1/catalog/machine-inspection":
            if self.mode == "reference_failure":
                route.fulfill(**error(503, "unavailable", "Catalog unavailable"))
            else:
                route.fulfill(json=reference())
        else:
            super().route(route)


def row(page, name: str):
    return page.locator("tr[data-machine-id]").filter(has_text=name)


def run(browser, role: str) -> None:
    expect.set_options(timeout=15000)
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    fixtures = Fixtures(role)
    context.route("**/api/v1/**", fixtures.route)
    page = context.new_page()
    page.set_default_navigation_timeout(60000)
    url = f"{BASE}/infrastructure/machines"
    try:
        page.goto(url, wait_until="domcontentloaded")
        # Inventory: the outcome of the latest attempt, and how old the facts are.
        expect(row(page, "db-1")).to_contain_text("Latest inspection failed")
        expect(row(page, "db-1")).to_contain_text("Facts from 2 days ago")
        expect(row(page, "worker-1")).to_contain_text("Partial")
        expect(row(page, "worker-1")).to_contain_text("1 failed")
        expect(row(page, "cp-1")).to_contain_text(f"{len(facts_mod.CHECKS)} checks pass")

        # A failed latest inspection never presents the older facts as current.
        page.goto(f"{url}?machine={DB}", wait_until="domcontentloaded")
        banner = page.get_by_role("status").filter(has_text="The latest inspection failed")
        expect(banner).to_contain_text("The latest inspection failed 2 minutes ago.")
        expect(banner).to_contain_text("The facts below are from 2 days ago and may be out of date.")
        expect(banner).to_contain_text("Cannot connect to 10.0.0.14:22: timed out")
        expect(
            page.get_by_text(re.compile(r"Facts gathered 2 days ago · latest attempt 2 minutes ago failed"))
        ).to_be_visible()
        # A warning carries the rule that applies and says it does not block.
        swap = page.get_by_role("listitem").filter(has_text="Swap:")
        expect(swap).to_contain_text(f"Warns when: {next(c.warns for c in facts_mod.CHECKS if c.key == 'swap')}")
        expect(swap).to_contain_text("This does not block clusters.")

        # A partial inspection says what it could not read; the unread fact is not shown as a value.
        page.goto(f"{url}?machine={WORKER}", wait_until="domcontentloaded")
        banner = page.get_by_role("status").filter(has_text="partial")
        expect(banner).to_contain_text("The latest inspection was partial.")
        expect(banner).to_contain_text("Could not read memory_mb; the inspection output ended early")
        memory = page.get_by_role("listitem").filter(has_text="Memory:")
        expect(memory).to_contain_text("the amount of memory could not be determined")
        expect(memory).to_contain_text(f"Fails when: {next(c.fails for c in facts_mod.CHECKS if c.key == 'memory')}")
        expect(memory).to_contain_text("The machine cannot join a cluster until this passes.")

        # After an OS upgrade: what changed and why the support status changed.
        page.goto(f"{url}?machine={CP}", wait_until="domcontentloaded")
        expect(page.get_by_role("status").filter(has_text="latest inspection")).to_have_count(0)
        expect(page.get_by_text("Changed since the previous inspection")).to_be_visible()
        expect(
            page.get_by_text("Operating system: Fedora Linux 42 (Server Edition) → Fedora Linux 44 (Server Edition)")
        ).to_be_visible()
        expect(
            page.get_by_text("Operating system check: fail → pass (Fedora Linux 44 (Server Edition) is supported)")
        ).to_be_visible()

        # The published matrix and rules, from the backend's own definitions.
        page.get_by_role("button", name="Checks and supported systems").click()
        dialog = page.get_by_role("dialog", name="Checks and supported systems")
        expect(dialog).to_contain_text("Inspection is read-only")
        for family in facts_mod.OS_FAMILIES:
            expect(dialog.get_by_role("row").filter(has_text=family["name"])).to_contain_text(
                ", ".join(family["versions"])
            )
        for check in facts_mod.CHECKS:
            item = dialog.locator("dl > div").filter(has=page.get_by_text(check.label, exact=True))
            expect(item).to_contain_text(check.meaning)
            expect(item).to_contain_text(f"Pass: {check.passes}")
            expect(item).to_contain_text(f"Warn: {check.warns}" if check.warns != "Never." else f"Fail: {check.fails}")
        dialog.get_by_role("button", name="Close").first.click()
        expect(dialog).to_have_count(0)

        # The reference failing to load is an error, not an empty table.
        fixtures.mode = "reference_failure"
        page.goto(f"{url}?machine={CP}", wait_until="domcontentloaded")
        page.get_by_role("button", name="Checks and supported systems").click()
        dialog = page.get_by_role("dialog", name="Checks and supported systems")
        expect(dialog.get_by_text("Could not load data")).to_be_visible(timeout=30000)

        assert not fixtures.mutations, fixtures.mutations
        print(
            f"PASS {role}: failed/partial latest inspection with fact age, per-check rules, "
            "changes after an OS upgrade, published matrix and rules, reference error state; no mutations"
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

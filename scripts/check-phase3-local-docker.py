"""Fixture UI acceptance for Phase 3 Step 9 (Local Docker provider).

Run a current local frontend on PHASE3_UI_BASE (default http://127.0.0.1:3001), then
source scripts/dev-env.sh and run this script. All API calls are intercepted; no sign-in,
Docker or infrastructure is involved. Each role (platform-admin, operator, viewer) checks:
- a Local Docker machine whose last provider check found a problem shows "Needs attention" with
  the reason in the machine list, and its page states the provider check with its time;
- a connection's page shows each owned machine's provider check (matches, needs attention, not
  checked yet); writers can start "Check machines", viewers cannot;
- the provider's machines list says which inventory machines it no longer has.
The only request that is not a GET is the writer's "Check machines".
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


def _load(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / file)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


machines_check = _load("machines_check", "check-phase3-machines.py")
connections_check = _load("connections_check", "check-phase3-connections.py")
iso = machines_check.iso
VM = machines_check.VM
LOCAL = connections_check.LOCAL
DISCOVERY = "d9d9d9d9-0000-0000-0000-000000000009"
BASE = os.environ.get("PHASE3_UI_BASE", "http://127.0.0.1:3001")
ROLES = tuple(os.environ.get("PHASE3_ROLES", "platform-admin,operator,viewer").split(","))
PORT_IN_USE = (
    "The container is exited: A port the machine publishes on 127.0.0.1 is already in use by another program on "
    "the Docker host. Stop that program, then retry; or destroy the machine and provision it again to get new ports."
)


def inventory():
    machines = machines_check.inventory()
    for m in machines:
        if m["id"] == VM:
            m["provider_checked_at"] = iso(-45)
            m["provider_problems"] = [{"code": "port_in_use", "message": PORT_IN_USE}]
    return machines


def local_detail():
    found = connections_check.detail(LOCAL)
    found["capabilities"] = ["delete", "discover", "power", "provision", "status", "validate_connection"]
    found["machines"] = [
        {**found["machines"][0], "provider_checked_at": iso(-30), "provider_problems": []},
        {
            **found["machines"][1],
            "name": "dev-2",
            "provisioned": True,
            "provider_checked_at": iso(-30),
            "provider_problems": [{"code": "address_changed", "message": "The container has 172.28.1.77 instead of its fixed address 172.28.1.11."}],
        },
        {"id": "m-3", "name": "dev-3", "lifecycle_state": "ready", "connectivity_status": "unknown", "provisioned": True, "provider_checked_at": None, "provider_problems": None},
    ]
    found["machine_count"] = 3
    return found


def discovery():
    op = connections_check.discovery()
    op.update(id=DISCOVERY, target_id=LOCAL, title="Discover machines on Workstation", target_name="Workstation")
    op["result"] = {
        "machines": [connections_check.vm("kplatform-dev-1", "dev-1", True, "dev-1")],
        "missing_from_provider": ["dev-3"],
        "discovered_at": iso(-590),
        "identity": {"docker_host": None, "network": "kplatform-local", "subnet": None},
    }
    return op


class Fixtures(connections_check.Fixtures):
    def __init__(self, role: str):
        super().__init__(role)
        self.checks: list[str] = []

    def route(self, route):
        request = route.request
        split = urlsplit(request.url)
        path = split.path
        if request.method == "POST" and path == f"/api/v1/provider-connections/{LOCAL}/check" and self.role != "viewer":
            self.checks.append(path)
            route.fulfill(status=202, json={**discovery(), "id": "op-check", "type": "provider.check", "status": "pending"})
        elif request.method == "GET" and path == "/api/v1/machines":
            route.fulfill(json=inventory())
        elif request.method == "GET" and path == f"/api/v1/machines/{VM}":
            route.fulfill(json=next(m for m in inventory() if m["id"] == VM))
        elif request.method == "GET" and path == f"/api/v1/provider-connections/{LOCAL}":
            route.fulfill(json=local_detail())
        elif request.method == "GET" and path == "/api/v1/operations" and parse_qs(split.query).get("type") == ["provider.discover"]:
            route.fulfill(json={"items": [discovery()], "total": 1, "limit": 100, "offset": 0})
        elif request.method == "GET" and path == f"/api/v1/operations/{DISCOVERY}":
            route.fulfill(json=discovery())
        else:
            super().route(route)


def run(browser, role: str) -> None:
    expect.set_options(timeout=15000)
    writer = role != "viewer"
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    fixtures = Fixtures(role)
    context.route("**/api/v1/**", fixtures.route)
    page = context.new_page()
    page.set_default_navigation_timeout(60000)
    try:
        # The machine list: the problem and its reason under the lifecycle state.
        page.goto(f"{BASE}/infrastructure/machines", wait_until="domcontentloaded")
        vm = machines_check.row(page, "vm-1")
        attention = vm.locator("[data-provider-attention]")
        expect(attention).to_contain_text("Needs attention")
        expect(attention).to_contain_text("already in use by another program")
        expect(attention).to_contain_text("Provider check")
        expect(machines_check.row(page, "cp-1").locator("[data-provider-attention]")).to_have_count(0)

        # The machine page: the provider check stated with its time.
        page.goto(f"{BASE}/infrastructure/machines/{VM}", wait_until="domcontentloaded")
        expect(page.locator("[data-provider-attention]")).to_contain_text("Needs attention")
        fact = page.locator("dt", has_text="Provider check").locator("xpath=following-sibling::dd[1]")
        expect(fact).to_contain_text("already in use by another program")
        expect(fact).to_contain_text("(checked")

        # The connection page: each owned machine's check, and Check machines for writers.
        page.goto(f"{BASE}/infrastructure/providers/connections/{LOCAL}", wait_until="domcontentloaded")
        expect(page.get_by_text("Compared with their containers every minute")).to_be_visible()
        expect(page.locator('[data-provider-check="dev-1"]')).to_contain_text("Matches the provider")
        expect(page.locator('[data-provider-check="dev-2"]')).to_contain_text("Needs attention")
        expect(page.locator('[data-provider-check="dev-2"]')).to_contain_text("instead of its fixed address")
        expect(page.locator('[data-provider-check="dev-3"]')).to_contain_text("Not checked yet")
        if writer:
            page.get_by_role("button", name="Check machines").click()
            expect(page.get_by_text("Checking machines on Workstation")).to_be_visible()
            assert fixtures.checks == [f"/api/v1/provider-connections/{LOCAL}/check"], fixtures.checks
        else:
            expect(page.get_by_role("button", name="Check machines")).to_have_count(0)

        # The provider's machines: inventory machines it no longer has.
        expect(page.get_by_role("status").filter(has_text="not found at the provider")).to_contain_text("dev-3")

        assert not fixtures.mutations, fixtures.mutations
        print(
            f"PASS {role}: needs attention with reason in the list and on the machine page, per-machine provider check "
            + ("and Check machines on the connection page, " if writer else "without Check machines, ")
            + "missing machines in discovery"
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

"""Read-only fixture UI acceptance for Phase 3 Step 2 (machine inventory workspace).

Run a current local frontend on PHASE3_UI_BASE (default http://127.0.0.1:3001), then
source scripts/dev-env.sh and run this script. All API calls are intercepted; no sign-in,
servers, credentials or infrastructure mutations are involved. Each role (platform-admin,
operator, viewer) checks URL-held filters and selection with Back/Forward/reload, the four
separate machine facts, the loading/empty/filtered/denied/failed/last-known states, a missing
or filtered-out selection, cross-links in both directions, and that viewers see no mutating
controls. Any non-GET request is recorded and fails the run.
"""

from __future__ import annotations

import os
import re
import time
import urllib.request
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ORG = "11111111-1111-1111-1111-111111111111"
CLUSTER = "33333333-3333-3333-3333-333333333333"
CP, WORKER, VM = (
    "aaaaaaaa-0000-0000-0000-000000000001",
    "aaaaaaaa-0000-0000-0000-000000000002",
    "aaaaaaaa-0000-0000-0000-000000000003",
)
SSH_CONN, LOCAL_CONN = (
    "cccccccc-0000-0000-0000-000000000001",
    "cccccccc-0000-0000-0000-000000000002",
)
BASE = os.environ.get("PHASE3_UI_BASE", "http://127.0.0.1:3001")
ROLES = tuple(os.environ.get("PHASE3_ROLES", "platform-admin,operator,viewer").split(","))


def iso(delta_seconds: int = 0) -> str:
    return (datetime.now(UTC) + timedelta(seconds=delta_seconds)).isoformat().replace("+00:00", "Z")


def machine(**overrides):
    base = {
        "id": CP,
        "name": "cp-1",
        "lifecycle_state": "ready",
        "connectivity_status": "reachable",
        "connectivity_stale_after_seconds": 90,
        "connectivity_checked_at": iso(-20),
        "connectivity_error": None,
        "last_seen_at": iso(-20),
        "ssh_host": "10.0.0.11",
        "ssh_port": 22,
        "ssh_username": "root",
        "access_credential_id": None,
        "host_key_fingerprint": "SHA256:fixture",
        "addresses": [{"type": "primary", "address": "10.0.0.11"}],
        "os_info": {"pretty_name": "Fedora Linux 44 (Server Edition)"},
        "hardware": {"cpu_cores": 4, "memory_mb": 8192},
        "checks": [{"key": "cpu", "label": "CPU", "status": "pass", "message": "4 cores"}],
        "labels": {},
        "last_error": None,
        "inspected_at": iso(-3600),
        "created_at": iso(-86400),
        "provider_connection_id": SSH_CONN,
        "external_id": "10.0.0.11:22",
        "power_state": "unknown",
        "power_observed_at": None,
        "provisioned": False,
        "requested_spec": {},
        "provider_metadata": {},
        "connection_name": "Linux servers (SSH)",
        "provider_type": "ssh",
        "cluster_id": CLUSTER,
        "cluster_name": "prod",
        "cluster_role": "control_plane",
    }
    return {**base, **overrides}


def inventory():
    return [
        machine(),
        machine(
            id=WORKER,
            name="worker-1",
            ssh_host="10.0.0.12",
            external_id="10.0.0.12:22",
            addresses=[{"type": "primary", "address": "10.0.0.12"}],
            # The server last said reachable, but that check is older than its window.
            connectivity_checked_at=iso(-600),
            cluster_id=None,
            cluster_name=None,
            cluster_role=None,
        ),
        machine(
            id=VM,
            name="vm-1",
            ssh_host="127.0.0.1",
            ssh_port=2201,
            external_id="kplatform-vm-1",
            addresses=[],
            provider_type="local",
            provider_connection_id=LOCAL_CONN,
            connection_name="Local Docker",
            provisioned=True,
            power_state="stopped",
            power_observed_at=iso(-300),
            lifecycle_state="error",
            last_error="Container stopped",
            connectivity_status="unreachable",
            checks=[],
            inspected_at=None,
            cluster_id=None,
            cluster_name=None,
            cluster_role=None,
        ),
    ]


def error(status: int, code: str, message: str):
    return {"status": status, "json": {"error": {"code": code, "message": message}}}


class Fixtures:
    def __init__(self, role: str):
        self.role = role
        self.mode = "normal"
        self.mutations: list[str] = []
        self.held = []

    def session(self):
        permissions = ["clusters.read", "catalog.read", "system.read", "operations.read", "infrastructure.read"]
        if self.role != "viewer":
            permissions += ["clusters.write", "infrastructure.write", "credentials.read"]
        return {
            "authenticated": True,
            "auth_mode": "dev",
            "login_url": "/",
            "user": {"id": ORG, "subject": "fixture", "display_name": "Inventory fixture", "is_platform_admin": False},
            "organizations": [],
            "context": {"organization_id": ORG, "project_id": None, "roles": [self.role], "permissions": permissions},
        }

    def route(self, route):
        request = route.request
        path = urlsplit(request.url).path
        if request.method != "GET":
            self.mutations.append(f"{request.method} {path}")
            route.abort()
            return
        if path.endswith("/auth/session"):
            route.fulfill(json=self.session())
        elif path == "/api/v1/machines":
            if self.mode == "hold":
                self.held.append(route)
            elif self.mode == "empty":
                route.fulfill(json=[])
            elif self.mode == "denied":
                route.fulfill(**error(403, "forbidden", "Your role does not allow infrastructure.read"))
            elif self.mode == "failure":
                route.fulfill(**error(503, "database_unavailable", "Inventory store unavailable"))
            else:
                route.fulfill(json=inventory())
        elif path.startswith("/api/v1/machines/"):
            found = [m for m in inventory() if m["id"] == path.rsplit("/", 1)[1]]
            if found and self.mode == "normal":
                route.fulfill(json=found[0])
            else:
                route.fulfill(**error(404, "not_found", "Machine not found"))
        elif path == "/api/v1/catalog/providers":
            route.fulfill(
                json=[
                    {
                        "type": kind,
                        "display_name": name,
                        "description": "",
                        "category": "infrastructure",
                        "implementation_status": "implemented",
                        "planned_phase": None,
                        "capabilities": caps,
                        "planned_capabilities": [],
                        "planned_capabilities_phase": None,
                        "credential_kinds": [],
                        "credential_required": False,
                        "config_schema": {"type": "object", "properties": {}},
                    }
                    for kind, name, caps in [
                        ("ssh", "Linux servers (SSH)", ["inspect"]),
                        ("local", "Local Docker", ["provision", "power", "delete", "inspect"]),
                    ]
                ]
            )
        elif path == "/api/v1/provider-connections":
            route.fulfill(
                json=[
                    {
                        "id": cid,
                        "name": name,
                        "provider_type": kind,
                        "provider_name": name,
                        "category": "infrastructure",
                        "implementation_status": "implemented",
                        "capabilities": [],
                        "config": {},
                        "credential_id": None,
                        "status": "connected",
                        "status_message": None,
                        "last_validated_at": iso(-60),
                        "created_at": iso(-86400),
                        "machine_count": count,
                    }
                    for cid, name, kind, count in [
                        (SSH_CONN, "Linux servers (SSH)", "ssh", 2),
                        (LOCAL_CONN, "Local Docker", "local", 1),
                    ]
                ]
            )
        elif path == "/api/v1/credentials":
            route.fulfill(json={"items": [], "total": 0, "limit": 500, "offset": 0})
        elif path.endswith("/operations"):
            route.fulfill(json={"items": [], "total": 0, "limit": 20, "offset": 0})
        elif path == "/api/v1/clusters":
            route.fulfill(json=[])
        else:
            route.fulfill(**error(404, "fixture_unavailable", "No fixture for optional source"))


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
        # Separate facts, each with its own time; a stale SSH check reads as unknown.
        page.goto(url, wait_until="domcontentloaded")
        expect(page.get_by_text("3 of 3 machines")).to_be_visible()
        for header in ("Lifecycle", "Inspection", "SSH liveness", "Power"):
            expect(page.get_by_role("columnheader", name=header, exact=True)).to_be_visible()
        cp, worker, vm = row(page, "cp-1"), row(page, "worker-1"), row(page, "vm-1")
        expect(cp).to_contain_text("1 checks pass")
        expect(cp).to_contain_text("Inspected 1 hour ago")
        expect(cp).to_contain_text("Reachable")
        expect(cp).to_contain_text("Not managed")
        expect(worker).to_contain_text("Unknown")
        expect(worker).to_contain_text("too old to trust")
        expect(vm).to_contain_text("Not inspected")
        expect(vm).to_contain_text("Stopped")
        expect(vm).to_contain_text("Reported by the provider 5 minutes ago")
        expect(vm).to_contain_text("Not ready")

        # Links out: cluster, connection and the machine page.
        expect(cp.get_by_role("link", name="prod")).to_have_attribute("href", f"/kubernetes/clusters/{CLUSTER}")
        # Registered servers use the built-in SSH connection, which is not a managed provider
        # connection; provisioned machines link to theirs.
        expect(cp.get_by_role("link", name="Linux servers (SSH)")).to_have_count(0)
        expect(vm.get_by_role("link", name="Local Docker")).to_have_attribute(
            "href", f"/infrastructure/providers#connection-{LOCAL_CONN}"
        )
        expect(worker).to_contain_text("Unassigned")

        # Viewers get no mutating controls.
        mutating = 0 if role == "viewer" else 1
        expect(page.get_by_role("button", name="Register machine")).to_have_count(mutating)
        expect(page.get_by_role("button", name="Actions for cp-1")).to_have_count(mutating)

        # Filters live in the URL (replaced, not pushed) and survive reload.
        search = page.get_by_label("Search machines")
        search.fill("worker")
        expect(page).to_have_url(re.compile(r"[?&]q=worker"))
        expect(page.get_by_text("1 of 3 machines")).to_be_visible()
        page.reload(wait_until="domcontentloaded")
        expect(page.get_by_label("Search machines")).to_have_value("worker")
        expect(row(page, "cp-1")).to_have_count(0)
        page.get_by_role("button", name="Clear filters").first.click()
        expect(page).to_have_url(url)
        page.goto(f"{url}?cluster=unassigned&connection={SSH_CONN}", wait_until="domcontentloaded")
        expect(page.get_by_text("1 of 3 machines")).to_be_visible()
        expect(row(page, "worker-1")).to_be_visible()
        page.goto(f"{url}?q=zzz", wait_until="domcontentloaded")
        expect(page.get_by_text("No machines match these filters")).to_be_visible()

        # Selection is pushed: Back and Forward restore it; reload keeps it; keyboard opens it.
        page.goto(url, wait_until="domcontentloaded")
        row(page, "cp-1").focus()
        page.keyboard.press("Enter")
        expect(page).to_have_url(re.compile(f"machine={CP}"))
        expect(page.get_by_text("Kubernetes prerequisites")).to_be_visible()
        expect(page.get_by_role("link", name="Open machine page")).to_have_attribute(
            "href", f"/infrastructure/machines/{CP}"
        )
        page.go_back(wait_until="domcontentloaded")
        expect(page.get_by_text("Kubernetes prerequisites")).to_have_count(0)
        page.go_forward(wait_until="domcontentloaded")
        expect(page.get_by_text("Kubernetes prerequisites")).to_be_visible()
        page.reload(wait_until="domcontentloaded")
        expect(row(page, "cp-1")).to_have_attribute("aria-expanded", "true")

        # A selection hidden by filters, or no longer present, is reported and never swapped.
        page.goto(f"{url}?machine={CP}&provider=local", wait_until="domcontentloaded")
        expect(page.get_by_text("is hidden by the filters", exact=False)).to_be_visible()
        expect(page.locator("tr[aria-expanded=true]")).to_have_count(0)
        page.goto(f"{url}?machine=aaaaaaaa-0000-0000-0000-00000000dead", wait_until="domcontentloaded")
        expect(page.get_by_text("The selected machine is no longer in this inventory")).to_be_visible()
        expect(page.locator("tr[aria-expanded=true]")).to_have_count(0)

        # Loading, empty, denied and failed are distinct.
        fixtures.mode = "hold"
        page.goto(url, wait_until="domcontentloaded")
        expect(page.get_by_label("Loading", exact=True)).to_be_visible()
        expect(page.get_by_text("No machines yet")).to_have_count(0)
        for held in fixtures.held:
            held.abort()
        fixtures.held.clear()
        for mode, text in [
            ("empty", "No machines yet"),
            ("denied", "You do not have access to machines"),
            ("failure", "Could not load data"),
        ]:
            fixtures.mode = mode
            page.goto(url, wait_until="domcontentloaded")
            expect(page.get_by_text(text)).to_be_visible(timeout=30000)
            expect(page.locator("tr[data-machine-id]")).to_have_count(0)

        # A failed refresh keeps the last-known list, labelled as such.
        fixtures.mode = "normal"
        page.goto(url, wait_until="domcontentloaded")
        expect(row(page, "cp-1")).to_be_visible()
        fixtures.mode = "failure"
        expect(page.get_by_text("Showing the last list loaded", exact=False)).to_be_visible(timeout=45000)
        expect(row(page, "cp-1")).to_be_visible()

        # The machine page shows the same four facts; a removed machine is reported.
        fixtures.mode = "normal"
        page.goto(f"{url}/{CP}", wait_until="domcontentloaded")
        expect(page.get_by_role("heading", name="Machine cp-1")).to_be_visible()
        for label in ("Lifecycle", "Inspection", "SSH liveness", "Power"):
            expect(page.locator("dt", has_text=label).first).to_be_visible()
        expect(page.get_by_role("link", name="prod")).to_have_attribute("href", f"/kubernetes/clusters/{CLUSTER}")
        expect(page.get_by_role("link", name="Open in machine inventory")).to_have_attribute(
            "href", f"/infrastructure/machines?machine={CP}"
        )
        page.goto(f"{url}/aaaaaaaa-0000-0000-0000-00000000dead", wait_until="domcontentloaded")
        expect(page.get_by_text("Machine not found")).to_be_visible()

        # Back from a connection: its machine count opens the filtered inventory.
        page.goto(f"{BASE}/infrastructure/providers", wait_until="domcontentloaded")
        link = page.locator(f"#connection-{LOCAL_CONN}").get_by_role("link", name="1", exact=True)
        expect(link).to_have_attribute("href", f"/infrastructure/machines?connection={LOCAL_CONN}")
        link.click()
        expect(page).to_have_url(f"{url}?connection={LOCAL_CONN}")
        expect(page.get_by_text("1 of 3 machines")).to_be_visible()
        expect(row(page, "vm-1")).to_be_visible()

        page.set_viewport_size({"width": 390, "height": 844})
        expect(row(page, "vm-1")).to_be_visible()
        assert not fixtures.mutations, fixtures.mutations
        print(
            f"PASS {role}: URL filters/selection with history, four separate facts, distinct states, "
            "missing/hidden selection, cross-links both ways, role controls; no mutations"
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

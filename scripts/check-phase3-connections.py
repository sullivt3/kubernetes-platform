"""Fixture UI acceptance for Phase 3 Step 8 (provider connections).

Run a current local frontend on PHASE3_UI_BASE (default http://127.0.0.1:3001), then
source scripts/dev-env.sh and run this script. All API calls are intercepted; no sign-in,
provider, credential or infrastructure is involved. Each role (platform-admin, operator, viewer)
checks:
- the list shows each connection's provider and preview badge, credential (name and kind),
  endpoint and TLS mode, and a status that says what is true: Connected, the failure's reason,
  Validating only while a validation runs, Not validated otherwise;
- a connection's page shows the failure's explanation, what validation reached, the locked
  identity fields, the machines it owns with their lifecycle control, and the provider's machines
  with their ownership marker;
- writers: Delete is unavailable while machines belong to the connection and says why, Provision
  waits for a passing validation, the editor locks identity fields while machines exist (and warns
  when an edit would change one otherwise), and an import of an unmarked machine says it gets SSH
  only; the actions column stays pinned at the right edge;
- viewers see no actions.
The only request that is not a GET is the writer's save of a non-identity setting.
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
iso, error = machines_check.iso, machines_check.error

BASE = os.environ.get("PHASE3_UI_BASE", "http://127.0.0.1:3001")
ROLES = tuple(os.environ.get("PHASE3_ROLES", "platform-admin,operator,viewer").split(","))
LOCAL, REFUSED, NEW, BUSY, PVE = (f"c0c0c0c0-0000-0000-0000-00000000000{n}" for n in range(1, 6))
DISCOVERY = "d1d1d1d1-0000-0000-0000-000000000001"
PIN = ":".join(["AB"] * 32)

LOCAL_SCHEMA = {
    "type": "object",
    "properties": {
        "docker_host": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "description": "Docker socket"},
        "network": {"type": "string", "default": "kplatform-local", "description": "Docker network"},
        "subnet": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None},
        "enforce_resources": {"type": "boolean", "default": True, "description": "Apply CPU and memory limits"},
    },
}
PROXMOX_SCHEMA = {
    "type": "object",
    "required": ["api_url", "token_id", "node", "template_vmid"],
    "properties": {
        "api_url": {"type": "string"},
        "token_id": {"type": "string"},
        "node": {"type": "string"},
        "template_vmid": {"type": "integer"},
    },
}


def provider(kind: str, name: str, status: str, category: str, schema: dict, kinds: list[str]) -> dict:
    return {
        "type": kind,
        "display_name": name,
        "description": f"{name} machines",
        "category": category,
        "implementation_status": status,
        "planned_phase": None,
        "capabilities": ["validate_connection", "discover", "provision", "power", "delete"],
        "planned_capabilities": [],
        "planned_capabilities_phase": None,
        "credential_kinds": kinds,
        "credential_required": bool(kinds),
        "config_schema": schema,
    }


def connection(cid: str, name: str, kind: str, **fields) -> dict:
    local = kind == "local"
    base = {
        "id": cid,
        "name": name,
        "provider_type": kind,
        "provider_name": "Local (Docker)" if local else "Proxmox VE",
        "category": "local" if local else "virtualization",
        "implementation_status": "available" if local else "preview",
        "capabilities": ["delete", "discover", "power", "provision", "validate_connection"],
        "config": {"network": "kplatform-local"}
        if local
        else {"api_url": "https://pve.lab:8006/", "token_id": "platform@pve!kplatform", "node": "pve1", "template_vmid": 9000},
        "credential_id": None if local else "cred-pve",
        "credential": None if local else {"id": "cred-pve", "name": "pve-token", "kind": "proxmox_api_token"},
        "endpoint": "Default Docker socket (DOCKER_HOST or the system default)" if local else "https://pve.lab:8006/ (node pve1)",
        "tls_mode": "local_socket" if local else "pinned",
        "tls_detail": "Network kplatform-local" if local else f"SHA-256 {PIN}",
        "identity_fields": ["docker_host", "network", "subnet"] if local else ["api_url", "node"],
        "validated_identity": None,
        "status": "connected",
        "status_code": None,
        "status_message": None,
        "last_validated_at": iso(-300),
        "validation": {"operation_id": f"op-{cid}", "status": "succeeded", "created_at": iso(-310), "finished_at": iso(-300)},
        "created_at": iso(-86400),
        "machine_count": 0,
        "machines": None,
    }
    base.update(fields)
    return base


def connections() -> list[dict]:
    return [
        connection(
            LOCAL,
            "Workstation",
            "local",
            status_message="Docker 29.0.0 on Docker Desktop",
            validated_identity={"engine_id": "ABCD:EF01"},
            machine_count=2,
        ),
        connection(
            REFUSED,
            "Proxmox lab",
            "proxmox",
            status="error",
            status_code="auth_failed",
            status_message="Read Proxmox version: access denied (401) authentication failure",
            validation={"operation_id": "op-refused", "status": "failed", "created_at": iso(-70), "finished_at": iso(-60)},
        ),
        connection(NEW, "Proxmox new", "proxmox", status="unknown", last_validated_at=None, validation=None),
        connection(
            BUSY,
            "Proxmox busy",
            "proxmox",
            status="unknown",
            last_validated_at=None,
            validation={"operation_id": "op-busy", "status": "running", "created_at": iso(-5), "finished_at": None},
        ),
        connection(PVE, "Proxmox prod", "proxmox"),
    ]


def detail(cid: str) -> dict | None:
    found = next((c for c in connections() if c["id"] == cid), None)
    if found is None:
        return None
    found["machines"] = (
        [
            {"id": "m-1", "name": "dev-1", "lifecycle_state": "ready", "connectivity_status": "reachable", "provisioned": True},
            {"id": "m-2", "name": "legacy", "lifecycle_state": "ready", "connectivity_status": "reachable", "provisioned": False},
        ]
        if cid == LOCAL
        else []
    )
    return found


def vm(external_id: str, name: str, managed: bool, inventory: str | None = None) -> dict:
    return {
        "external_id": external_id,
        "name": name,
        "addresses": [{"type": "internal", "address": "10.0.0.20"}],
        "power_state": "running",
        "hardware": {"cpu_cores": 2, "memory_mb": 4096},
        "os": None,
        "provider_metadata": {"node": "pve1"},
        "ssh_endpoint": None,
        "kube_api_endpoint": None,
        "importable": True,
        "managed": managed,
        "inventory_machine": inventory,
    }


def discovery() -> dict:
    return {
        "id": DISCOVERY,
        "type": "provider.discover",
        "title": "Discover machines on Proxmox prod",
        "status": "succeeded",
        "target_type": "provider_connection",
        "target_id": PVE,
        "target_name": "Proxmox prod",
        "progress": 1.0,
        "attempt": 1,
        "recovery_count": 0,
        "requested_by_subject": "fixture",
        "error": None,
        "created_at": iso(-600),
        "queued_at": iso(-600),
        "started_at": iso(-600),
        "finished_at": iso(-590),
        "params": {},
        "result": {
            "machines": [vm("pve1/121", "kplatform-node", True), vm("pve1/120", "legacy-db", False)],
            "discovered_at": iso(-590),
            "identity": {"api_url": "https://pve.lab:8006/", "node": "pve1"},
        },
        "steps": [],
    }


class Fixtures(machines_check.Fixtures):
    def __init__(self, role: str):
        super().__init__(role)
        self.saved: list[dict] = []

    def route(self, route):
        request = route.request
        split = urlsplit(request.url)
        path = split.path
        writer = self.role != "viewer"
        if request.method == "PUT" and path == f"/api/v1/provider-connections/{LOCAL}" and writer:
            self.saved.append(request.post_data_json)
            route.fulfill(
                json={
                    "connection": connections()[0],
                    "operation": {**discovery(), "id": "op-save", "type": "provider.validate", "status": "pending"},
                }
            )
            return
        if request.method != "GET":
            self.mutations.append(f"{request.method} {path}")
            route.abort()
        elif path == "/api/v1/catalog/providers":
            route.fulfill(
                json=[
                    provider("local", "Local (Docker)", "available", "local", LOCAL_SCHEMA, []),
                    provider("proxmox", "Proxmox VE", "preview", "virtualization", PROXMOX_SCHEMA, ["proxmox_api_token"]),
                ]
            )
        elif path == "/api/v1/provider-connections":
            route.fulfill(json=connections())
        elif path.startswith("/api/v1/provider-connections/"):
            found = detail(path.rsplit("/", 1)[1])
            route.fulfill(json=found) if found else route.fulfill(**error(404, "not_found", "Provider connection not found"))
        elif path == "/api/v1/credentials":
            item = {"id": "cred-pve", "name": "pve-token", "kind": "proxmox_api_token"}
            route.fulfill(json={"items": [item], "total": 1, "limit": 500, "offset": 0})
        elif path == "/api/v1/operations" and parse_qs(split.query).get("type") == ["provider.discover"]:
            route.fulfill(json={"items": [discovery()], "total": 1, "limit": 100, "offset": 0})
        elif path == f"/api/v1/operations/{DISCOVERY}":
            route.fulfill(json=discovery())
        else:
            super().route(route)


def row(page, name: str):
    return page.locator("tr").filter(has=page.get_by_role("link", name=name, exact=True))


def run(browser, role: str) -> None:
    expect.set_options(timeout=15000)
    writer = role != "viewer"
    context = browser.new_context(viewport={"width": 1000, "height": 900})
    fixtures = Fixtures(role)
    context.route("**/api/v1/**", fixtures.route)
    page = context.new_page()
    page.set_default_navigation_timeout(60000)
    try:
        page.goto(f"{BASE}/infrastructure/providers", wait_until="domcontentloaded")
        local, refused, new, busy = (row(page, n) for n in ("Workstation", "Proxmox lab", "Proxmox new", "Proxmox busy"))
        # Status says what is true.
        expect(local).to_contain_text("Connected")
        expect(local).to_contain_text("Docker 29.0.0 on Docker Desktop")
        expect(refused).to_contain_text("Credential refused")
        expect(refused).to_contain_text("access denied (401)")
        expect(new).to_contain_text("Not validated")
        expect(new).to_contain_text("Never validated")
        expect(busy).to_contain_text("Validating")
        expect(new).not_to_contain_text("Validating")
        # Provider, preview, credential, endpoint and TLS.
        expect(refused).to_contain_text("Preview")
        expect(refused).to_contain_text("pve-token")
        expect(refused).to_contain_text("Proxmox API token")
        expect(refused).to_contain_text("https://pve.lab:8006/ (node pve1)")
        expect(refused).to_contain_text("Pinned certificate")
        expect(local).to_contain_text("Local socket (no TLS)")
        expect(local).to_contain_text("None")
        expect(local.get_by_role("link", name="2")).to_have_attribute("href", f"/infrastructure/machines?connection={LOCAL}")

        if writer:
            # The actions column stays at the right edge of a table wider than the window.
            container = page.locator("[data-slot=table-container]").first
            overflow = container.evaluate("el => el.scrollWidth - el.clientWidth")
            header = page.get_by_role("columnheader", name="Actions")
            assert header.evaluate("el => getComputedStyle(el).position") == "sticky"
            button = page.get_by_role("button", name="Actions for Workstation")
            right = container.evaluate("el => el.getBoundingClientRect().right")
            for scroll in (0, max(0, overflow)):
                container.evaluate(f"el => el.scrollLeft = {scroll}")
                box = button.bounding_box()
                assert box and right - 80 <= box["x"] and box["x"] + box["width"] <= right + 1, (scroll, box, right)
            container.evaluate("el => el.scrollLeft = 0")

            button.click()
            expect(page.get_by_role("menuitem", name="Delete (owns 2 machines)")).to_be_disabled()
            page.keyboard.press("Escape")
            page.get_by_role("button", name="Actions for Proxmox lab").click()
            expect(page.get_by_role("menuitem", name="Provision (validate first)")).to_be_disabled()
            expect(page.get_by_role("menuitem", name="Delete connection…")).to_be_enabled()
            page.keyboard.press("Escape")
            page.get_by_role("button", name="Actions for Proxmox busy").click()
            expect(page.get_by_role("menuitem", name="Validating…")).to_be_disabled()
            page.keyboard.press("Escape")

            # Editing: identity fields locked while machines exist; other settings save and re-validate.
            page.get_by_role("button", name="Actions for Workstation").click()
            page.get_by_role("menuitem", name="Edit connection…").click()
            dialog = page.get_by_role("dialog", name="Edit Workstation")
            expect(dialog).to_contain_text("2 machines belong to this connection, so Docker host, Network, Subnet cannot change")
            expect(dialog.get_by_label("Network")).to_be_disabled()
            expect(dialog.get_by_label("Docker host")).to_be_disabled()
            expect(dialog.get_by_text("Locked while machines belong to this connection.").first).to_be_visible()
            dialog.get_by_text("Enforce resources").click()
            dialog.get_by_role("button", name="Save and validate").click()
            expect(dialog).to_have_count(0)
            assert fixtures.saved == [{"config": {"network": "kplatform-local", "enforce_resources": False}}], fixtures.saved
        else:
            expect(page.get_by_role("button", name="Actions for Workstation")).to_have_count(0)
            expect(page.get_by_role("button", name="Add connection")).to_have_count(0)

        # A connection's own page: what it owns, what validation reached, what is locked.
        page.goto(f"{BASE}/infrastructure/providers/connections/{LOCAL}", wait_until="domcontentloaded")
        expect(page.get_by_role("heading", name="Workstation")).to_be_visible()
        expect(page.get_by_text("Reached: Engine id ABCD:EF01")).to_be_visible()
        expect(page.get_by_text("Docker host, Network, Subnet cannot change while machines belong")).to_be_visible()
        owned = page.locator("tr").filter(has=page.get_by_role("link", name="dev-1", exact=True))
        expect(owned).to_contain_text("Platform-created")
        expect(owned.get_by_role("link", name="dev-1")).to_have_attribute("href", "/infrastructure/machines/m-1")
        expect(page.locator("tr").filter(has_text="legacy")).to_contain_text("Imported: inspect and SSH only")
        expect(page.get_by_text("Default Docker socket (DOCKER_HOST or the system default)")).to_be_visible()
        expect(page.get_by_role("button", name="Actions for Workstation")).to_have_count(1 if writer else 0)

        page.goto(f"{BASE}/infrastructure/providers/connections/{REFUSED}", wait_until="domcontentloaded")
        expect(page.get_by_text("The provider rejected the credential or it lacks a permission")).to_be_visible()
        expect(page.get_by_text("Preview: implemented against the provider")).to_be_visible()
        expect(page.get_by_text(f"SHA-256 {PIN}")).to_be_visible()
        expect(page.get_by_text("None. A connection without machines can be edited freely or deleted.")).to_be_visible()

        # The provider's machines, with their ownership marker.
        page.goto(f"{BASE}/infrastructure/providers/connections/{PVE}", wait_until="domcontentloaded")
        ours = page.locator("tr").filter(has_text="kplatform-node")
        foreign = page.locator("tr").filter(has_text="legacy-db")
        expect(ours).to_contain_text("Platform-created")
        expect(foreign).to_contain_text("Not created by the platform")
        if writer:
            foreign.get_by_role("button", name="Import").click()
            dialog = page.get_by_role("dialog", name="Import legacy-db")
            expect(dialog).to_contain_text("This machine was not created by the platform")
            expect(dialog).to_contain_text("will not power it on or off, reconfigure or destroy it")
            dialog.get_by_role("button", name="Cancel").click()
            ours.get_by_role("button", name="Import").click()
            dialog = page.get_by_role("dialog", name="Import kplatform-node")
            expect(dialog).not_to_contain_text("not created by the platform")
            dialog.get_by_role("button", name="Cancel").click()

            # An edit that would change where a connection without machines points is announced.
            page.get_by_role("button", name="Actions for Proxmox prod").click()
            page.get_by_role("menuitem", name="Edit connection…").click()
            dialog = page.get_by_role("dialog", name="Edit Proxmox prod")
            expect(dialog.get_by_label("Node")).to_be_enabled()
            dialog.get_by_label("Node").fill("pve2")
            expect(dialog).to_contain_text("Changing Node points this connection somewhere else")
            dialog.get_by_role("button", name="Cancel").click()
        else:
            expect(page.get_by_role("button", name="Import")).to_have_count(0)

        assert not fixtures.mutations, fixtures.mutations
        print(
            f"PASS {role}: status/credential/endpoint/TLS per connection, explained failure, owned machines, "
            + (
                "ownership in discovery, locked identity editing, delete/provision guards, pinned actions"
                if writer
                else "no actions"
            )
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

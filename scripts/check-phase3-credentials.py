"""Read-only fixture UI acceptance for Phase 3 Step 4 (credential lifecycle).

Run a current local frontend on PHASE3_UI_BASE (default http://127.0.0.1:3001), then
source scripts/dev-env.sh and run this script. All API calls are intercepted; no sign-in,
servers, credentials or infrastructure are involved. Each role (platform-admin, operator,
viewer) checks:
- where each credential is used, with each user's state and a link to it;
- unused, refused and needs-a-check credentials, and the usage filter;
- that deleting a credential in use shows its users instead of attempting the delete;
- replacing a secret (any kind) and re-validating its users afterwards;
- that viewers read metadata only and get no mutating controls.

The only requests allowed besides GET are the replace (PUT .../secret) and re-validate
(POST .../revalidate) submissions by writers; both are captured and checked. Anything else
fails the run.
"""

from __future__ import annotations

import os
import time
import urllib.request
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ORG = "11111111-1111-1111-1111-111111111111"
CLUSTER = "33333333-3333-3333-3333-333333333333"
CP, DB = "aaaaaaaa-0000-0000-0000-000000000001", "aaaaaaaa-0000-0000-0000-000000000004"
PVE_CONN = "cccccccc-0000-0000-0000-000000000003"
HOOK = "dddddddd-0000-0000-0000-000000000001"
FLEET, PVE, HOOK_TOKEN, SPARE = (
    "eeeeeeee-0000-0000-0000-000000000001",
    "eeeeeeee-0000-0000-0000-000000000002",
    "eeeeeeee-0000-0000-0000-000000000003",
    "eeeeeeee-0000-0000-0000-000000000004",
)
OPERATION = "ffffffff-0000-0000-0000-000000000001"
TYPED_SECRET = "fixture-new-token-value-0b7e"
BASE = os.environ.get("PHASE3_UI_BASE", "http://127.0.0.1:3001")
ROLES = tuple(os.environ.get("PHASE3_ROLES", "platform-admin,operator,viewer").split(","))


def iso(delta_seconds: int = 0) -> str:
    return (datetime.now(UTC) + timedelta(seconds=delta_seconds)).isoformat().replace("+00:00", "Z")


def credential(cid: str, name: str, kind: str, usage: tuple[int, int, int], **overrides):
    total, failing, needs_check = usage
    return {
        "id": cid,
        "name": name,
        "kind": kind,
        "description": None,
        "public_metadata": {"username": "ops"} if kind.startswith("ssh") else {},
        "secret_backend": "fernet",
        "key_id": "k1",
        "project_id": None,
        "created_at": iso(-86400),
        "updated_at": iso(-3600),
        "rotated_at": None,
        "last_used_at": iso(-120),
        "usage": {"total": total, "failing": failing, "needs_check": needs_check},
        **overrides,
    }


def usage(kind: str, uid: str, name: str, state: str, message=None, **overrides):
    return {
        "kind": kind,
        "id": uid,
        "name": name,
        "project_id": None,
        "state": state,
        "message": message,
        "checked_at": iso(-60),
        "revalidatable": kind != "notification_destination",
        "cluster_id": None,
        "cluster_name": None,
        **overrides,
    }


def credentials():
    return [
        credential(FLEET, "fleet-key", "ssh_private_key", (2, 1, 0)),
        credential(PVE, "pve-token", "proxmox_api_token", (1, 0, 1), rotated_at=iso(-300)),
        credential(HOOK_TOKEN, "hook-token", "generic_token", (1, 0, 1)),
        credential(SPARE, "spare-key", "ssh_private_key", (0, 0, 0), last_used_at=None),
    ]


USAGES = {
    FLEET: [
        usage("machine", CP, "cp-1", "ok"),
        usage("machine", DB, "db-1", "failing", "SSH login was refused; check the saved credential and username"),
    ],
    PVE: [usage("provider_connection", PVE_CONN, "pve", "needs_check", "The secret was replaced after the last validation")],
    HOOK_TOKEN: [
        usage(
            "notification_destination",
            HOOK,
            "hook",
            "needs_check",
            "The secret changed after approval; review the destination again before it delivers",
            cluster_id=CLUSTER,
            cluster_name="prod",
            checked_at=None,
        )
    ],
    SPARE: [],
}


def error(status: int, code: str, message: str):
    return {"status": status, "json": {"error": {"code": code, "message": message}}}


class Fixtures:
    def __init__(self, role: str):
        self.role = role
        self.mode = "normal"
        self.mutations: list[str] = []
        self.replaced: list[dict] = []
        self.revalidated: list[str] = []

    def session(self):
        permissions = ["clusters.read", "catalog.read", "system.read", "operations.read", "infrastructure.read"]
        permissions.append("credentials.read")
        if self.role != "viewer":
            permissions += ["clusters.write", "infrastructure.write", "credentials.write"]
        return {
            "authenticated": True,
            "auth_mode": "dev",
            "login_url": "/",
            "user": {"id": ORG, "subject": "fixture", "display_name": "Credential fixture", "is_platform_admin": False},
            "organizations": [],
            "context": {"organization_id": ORG, "project_id": None, "roles": [self.role], "permissions": permissions},
        }

    def route(self, route):
        request = route.request
        path = urlsplit(request.url).path
        writer = self.role != "viewer"
        if writer and request.method == "PUT" and path == f"/api/v1/credentials/{PVE}/secret":
            self.replaced.append(request.post_data_json)
            route.fulfill(json=credential(PVE, "pve-token", "proxmox_api_token", (1, 0, 1), rotated_at=iso(0)))
            return
        if writer and request.method == "POST" and path.endswith("/revalidate"):
            cid = path.split("/")[-2]
            self.revalidated.append(cid)
            results = [
                {
                    "kind": u["kind"],
                    "id": u["id"],
                    "name": u["name"],
                    "status": "started" if u["name"] == "cp-1" or u["kind"] == "provider_connection" else "skipped",
                    "operation_id": OPERATION if u["name"] == "cp-1" or u["kind"] == "provider_connection" else None,
                    "reason": None if u["name"] == "cp-1" or u["kind"] == "provider_connection" else "Another operation is running on db-1",
                }
                for u in USAGES[cid]
            ]
            route.fulfill(status=202, json={"results": results})
            return
        if request.method != "GET":
            self.mutations.append(f"{request.method} {path}")
            route.abort()
            return
        if path.endswith("/auth/session"):
            route.fulfill(json=self.session())
        elif path == "/api/v1/credentials":
            if self.mode == "failure":
                route.fulfill(**error(503, "database_unavailable", "Credential store unavailable"))
            else:
                items = credentials()
                route.fulfill(json={"items": items, "total": len(items), "limit": 500, "offset": 0})
        elif path.startswith("/api/v1/credentials/"):
            cid = path.rsplit("/", 1)[1]
            found = [c for c in credentials() if c["id"] == cid]
            if not found:
                route.fulfill(**error(404, "not_found", "Credential not found"))
                return
            usages = USAGES[cid]
            labels = [f"{u['kind'].replace('_', ' ')} '{u['name']}'" for u in usages]
            route.fulfill(json={**found[0], "used_by": labels, "usages": usages})
        elif path.endswith("/operations"):
            route.fulfill(json={"items": [], "total": 0, "limit": 20, "offset": 0})
        elif path == "/api/v1/clusters":
            route.fulfill(json=[])
        else:
            route.fulfill(**error(404, "fixture_unavailable", "No fixture for optional source"))


def row(page, name: str):
    return page.get_by_role("row").filter(has_text=name)


def run(browser, role: str) -> None:
    expect.set_options(timeout=15000)
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    fixtures = Fixtures(role)
    context.route("**/api/v1/**", fixtures.route)
    page = context.new_page()
    page.set_default_navigation_timeout(60000)
    url = f"{BASE}/security/credentials"
    writer = role != "viewer"
    try:
        page.goto(url, wait_until="domcontentloaded")
        fleet, pve, hook, spare = (row(page, n) for n in ("fleet-key", "pve-token", "hook-token", "spare-key"))
        expect(fleet).to_contain_text("2 users")
        expect(fleet).to_contain_text("1 refused")
        expect(pve).to_contain_text("1 user")
        expect(pve).to_contain_text("1 need a check")
        expect(pve).to_contain_text("Replaced 5 minutes ago")
        expect(spare).to_contain_text("Unused")

        # Unused, refused and needs-a-check credentials can be listed on their own.
        page.get_by_label("Filter credentials").click()
        page.get_by_role("option", name="Unused (1)").click()
        expect(spare).to_be_visible()
        expect(fleet).to_have_count(0)
        page.get_by_label("Filter credentials").click()
        page.get_by_role("option", name="Refused somewhere (1)").click()
        expect(fleet).to_be_visible()
        expect(spare).to_have_count(0)
        page.get_by_label("Filter credentials").click()
        page.get_by_role("option", name="Needs a check (2)").click()
        expect(pve).to_be_visible()
        expect(hook).to_be_visible()
        expect(fleet).to_have_count(0)
        page.get_by_label("Filter credentials").click()
        page.get_by_role("option", name="All credentials (4)").click()

        # Where it is used: each user, its state and a link to it.
        page.get_by_role("button", name="Where fleet-key is used").click()
        dialog = page.get_by_role("dialog", name='Where "fleet-key" is used')
        users = dialog.get_by_role("list", name="Credential users")
        expect(users.get_by_role("link", name="cp-1")).to_have_attribute("href", f"/infrastructure/machines/{CP}")
        expect(users.get_by_role("listitem").filter(has_text="cp-1")).to_contain_text("Working")
        refused = users.get_by_role("listitem").filter(has_text="db-1")
        expect(refused).to_contain_text("Refused")
        expect(refused).to_contain_text("SSH login was refused")
        revalidate = dialog.get_by_role("button", name="Re-validate 2 items")
        if writer:
            revalidate.click()
            expect(dialog.get_by_role("link", name="Check started")).to_have_attribute("href", f"/operations/{OPERATION}")
            expect(dialog.get_by_text("Not checked: Another operation is running on db-1")).to_be_visible()
            assert fixtures.revalidated == [FLEET], fixtures.revalidated
        else:
            expect(revalidate).to_have_count(0)
        dialog.get_by_role("button", name="Close").first.click()

        # A notification destination says which cluster to review it in.
        page.get_by_role("button", name="Where hook-token is used").click()
        dialog = page.get_by_role("dialog", name='Where "hook-token" is used')
        expect(dialog.get_by_role("link", name="hook")).to_have_attribute("href", "/ops/alerts")
        expect(dialog).to_contain_text("on cluster prod")
        expect(dialog).to_contain_text("review it under Alerts → Notifications")
        expect(dialog.get_by_role("button", name="Re-validate", exact=False)).to_have_count(0)
        dialog.get_by_role("button", name="Close").first.click()

        # Viewers read metadata only: no add, replace, delete or re-validate.
        controls = 1 if writer else 0
        expect(page.get_by_role("button", name="Add credential")).to_have_count(controls)
        for name in ("fleet-key", "pve-token", "hook-token", "spare-key"):
            expect(page.get_by_role("button", name=f"Replace {name}")).to_have_count(controls)
            expect(page.get_by_role("button", name=f"Delete {name}")).to_have_count(controls)

        if writer:
            # Deleting a credential in use shows its users; no delete is attempted.
            page.get_by_role("button", name="Delete fleet-key").click()
            dialog = page.get_by_role("dialog", name='"fleet-key" is in use')
            expect(dialog).to_contain_text("cannot be deleted")
            expect(dialog.get_by_role("link", name="db-1")).to_be_visible()
            expect(dialog.get_by_role("button", name="Re-validate", exact=False)).to_have_count(0)
            dialog.get_by_role("button", name="Close").first.click()
            # An unused one goes to the typed confirmation (cancelled here).
            page.get_by_role("button", name="Delete spare-key").click()
            confirm = page.get_by_role("alertdialog").or_(page.get_by_role("dialog"))
            expect(confirm.get_by_text('Delete credential "spare-key"?')).to_be_visible()
            page.keyboard.press("Escape")

            # Replace works for any kind and offers to re-validate what uses it.
            page.get_by_role("button", name="Replace pve-token").click()
            dialog = page.get_by_role("dialog", name="Replace credential")
            dialog.get_by_label("New secret value").fill(TYPED_SECRET)
            submit = dialog.get_by_role("button", name="Replace secret")
            expect(submit).to_be_disabled()
            dialog.get_by_label("Type pve-token to confirm").fill("pve-token")
            submit.click()
            after = page.get_by_role("dialog", name="Secret replaced")
            expect(after).to_contain_text("last checked with the old secret")
            expect(after.get_by_role("link", name="pve")).to_have_attribute("href", "/infrastructure/providers")
            after.get_by_role("button", name="Re-validate 1 item").click()
            expect(after.get_by_role("link", name="Check started")).to_be_visible()
            assert fixtures.replaced == [{"secret_value": TYPED_SECRET}], fixtures.replaced
            assert fixtures.revalidated == [FLEET, PVE], fixtures.revalidated
            after.get_by_role("button", name="Close").first.click()
            # The typed value is gone from the page once replaced.
            assert TYPED_SECRET not in page.content()

        # A failed load is an error, not an empty list.
        fixtures.mode = "failure"
        page.goto(url, wait_until="domcontentloaded")
        expect(page.get_by_text("Could not load data")).to_be_visible(timeout=30000)
        expect(page.get_by_text("No credentials stored")).to_have_count(0)

        page.set_viewport_size({"width": 390, "height": 844})
        assert not fixtures.mutations, fixtures.mutations
        print(
            f"PASS {role}: usage with states and links, unused/refused/needs-check filters, "
            "delete shows users, replace + re-validate (writers), viewer metadata only; no other mutations"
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

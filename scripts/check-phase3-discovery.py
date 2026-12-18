"""Fixture UI acceptance for Phase 3 Step 7 (network discovery).

Run a current local frontend on PHASE3_UI_BASE (default http://127.0.0.1:3001), then
source scripts/dev-env.sh and run this script. All API calls are intercepted; no sign-in,
servers, scans or infrastructure are involved. Each role (platform-admin, operator, viewer) checks:
- the scan limits, served by the server, are shown;
- a complete scan lists found servers with port, banner OS hint and inventory match, and every
  other target by outcome;
- a cancelled scan is labelled partial, with the probes done and the targets never probed;
- a running scan can be cancelled (writers), and starting another is refused with the reason;
- Register from a result opens the normal registration with only the address and port filled
  in, and says nothing is trusted from the banner;
- the Register column stays pinned at the right edge; viewers see no scan, cancel or register
  controls.
The only requests that are not a GET are the cancel and the refused scan (writers).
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
CP = machines_check.CP
iso, error = machines_check.iso, machines_check.error

BASE = os.environ.get("PHASE3_UI_BASE", "http://127.0.0.1:3001")
ROLES = tuple(os.environ.get("PHASE3_ROLES", "platform-admin,operator,viewer").split(","))
RUNNING, PARTIAL, COMPLETE = (
    "0d0d0d0d-0000-0000-0000-000000000001",
    "0d0d0d0d-0000-0000-0000-000000000002",
    "0d0d0d0d-0000-0000-0000-000000000003",
)
LIMITS = {
    "max_probes": 8192,
    "max_ranges": 32,
    "max_ports": 8,
    "default_ports": [22],
    "timeout_seconds": {"min": 0.2, "max": 10.0, "default": 1.5},
    "concurrency": 128,
    "scans_per_user": 1,
    "public_ranges_allowed": False,
    "credentials_sent": False,
}
REFUSAL = (
    'You already have a scan running ("Network discovery 10.0.0.0/24"). Wait for it to finish or cancel it, '
    "then start another (limit: 1 running scan per user)."
)


def host(address: str, port: int, banner: str, hint: str | None, inventory=None, hostname=None):
    return {
        "address": address,
        "port": port,
        "banner": banner,
        "os_hint": hint,
        "hostname": hostname,
        "inventory": inventory,
        "registered_as": inventory["name"] if inventory and inventory["match"] == "endpoint" else None,
    }


def operation(op_id: str, title: str, status: str, created: int, result=None, progress=1.0):
    return {
        "id": op_id,
        "type": "network.discover",
        "title": f"Network discovery {title}",
        "status": status,
        "target_type": "network",
        "target_id": "discovery",
        "target_name": "Network discovery",
        "progress": progress,
        "current_step": "scan" if status in ("running", "cancelling") else None,
        "attempt": 1,
        "recovery_count": 0,
        "requested_by_subject": "fixture",
        "error": None,
        "created_at": iso(created),
        "queued_at": iso(created),
        "started_at": iso(created),
        "finished_at": None if status in ("running", "cancelling") else iso(created + 30),
        "params": {},
        "result": result,
        "worker_id": None,
        "heartbeat_at": None,
        "cancel_requested_at": iso(-5) if status == "cancelling" else None,
        "parent_operation_id": None,
        "steps": [],
    }


def complete_result():
    hosts = [
        host(
            "10.0.0.11",
            22,
            "SSH-2.0-OpenSSH_9.9",
            "Linux/Unix (OpenSSH)",
            {"machine_id": CP, "name": "cp-1", "match": "endpoint"},
        ),
        host(
            "10.0.0.11",
            2222,
            "SSH-2.0-OpenSSH_9.6p1 Ubuntu-3ubuntu13.5",
            "Ubuntu",
            {"machine_id": CP, "name": "cp-1", "match": "address"},
        ),
        host("10.0.0.40", 22, "SSH-2.0-OpenSSH_9.2p1 Debian-2+deb12u3", "Debian", hostname="db-2.lab.example"),
    ]
    targets = {
        "refused": ["10.0.0.12:2222"],
        "timed_out": [f"10.0.0.{i}:{p}" for i in range(13, 40) for p in (22, 2222)],
        "unreachable": [],
        "not_ssh": ["10.0.0.20:2222"],
        "skipped": [],
    }
    targets["timed_out"].remove("10.0.0.20:2222")
    counts = {"ssh": 3, **{k: len(v) for k, v in targets.items()}}
    total = sum(counts.values())
    return {
        "hosts": hosts,
        "targets": targets,
        "counts": counts,
        "scanned": total,
        "total": total,
        "complete": True,
        "ranges": ["10.0.0.11-40"],
        "ports": [22, 2222],
        "timeout_seconds": 1.5,
    }


def partial_result():
    targets = {
        "refused": [],
        "timed_out": [f"192.168.5.{i}:22" for i in range(1, 8)],
        "unreachable": [],
        "not_ssh": [],
        "skipped": [f"192.168.5.{i}:22" for i in range(9, 41)],
    }
    return {
        "hosts": [host("192.168.5.8", 22, "SSH-2.0-OpenSSH_9.9", "Linux/Unix (OpenSSH)")],
        "targets": targets,
        "counts": {"ssh": 1, **{k: len(v) for k, v in targets.items()}},
        "scanned": 8,
        "total": 40,
        "complete": False,
        "stopped": "cancelled",
        "ranges": ["192.168.5.1-40"],
        "ports": [22],
        "timeout_seconds": 1.5,
    }


class Fixtures(machines_check.Fixtures):
    def __init__(self, role: str):
        super().__init__(role)
        self.cancelled: list[str] = []
        self.scans: list[dict] = []

    def operations(self):
        running = operation(
            RUNNING, "10.0.0.0/24", "cancelling" if self.cancelled else "running", -20, progress=0.35
        )
        return [
            running,
            operation(PARTIAL, "192.168.5.1-40", "cancelled", -3600, partial_result(), progress=0.2),
            operation(COMPLETE, "10.0.0.11-40", "succeeded", -7200, complete_result()),
        ]

    def route(self, route):
        request = route.request
        split = urlsplit(request.url)
        path = split.path
        writer = self.role != "viewer"
        if request.method == "POST" and path == f"/api/v1/operations/{RUNNING}/cancel" and writer:
            self.cancelled.append(path)
            route.fulfill(json=self.operations()[0])
            return
        if request.method == "POST" and path == "/api/v1/network-discovery" and writer:
            self.scans.append(request.post_data_json)
            route.fulfill(
                status=409,
                json={
                    "error": {
                        "code": "conflict",
                        "message": REFUSAL,
                        "details": {"reason": "scan_limit", "limit": 1, "operation_id": RUNNING},
                    }
                },
            )
            return
        if request.method != "GET":
            self.mutations.append(f"{request.method} {path}")
            route.abort()
        elif path == "/api/v1/network-discovery/limits":
            route.fulfill(json=LIMITS)
        elif path == "/api/v1/operations" and parse_qs(split.query).get("type") == ["network.discover"]:
            items = self.operations()
            route.fulfill(json={"items": items, "total": len(items), "limit": 10, "offset": 0})
        elif path.startswith("/api/v1/operations/"):
            found = [o for o in self.operations() if o["id"] == path.rsplit("/", 1)[1]]
            route.fulfill(json=found[0]) if found else route.fulfill(**error(404, "not_found", "Not found"))
        else:
            super().route(route)


def scan_button(page, title: str):
    return page.get_by_role("button").filter(has_text=title)


def run(browser, role: str) -> None:
    expect.set_options(timeout=15000)
    writer = role != "viewer"
    context = browser.new_context(viewport={"width": 1000, "height": 900})
    fixtures = Fixtures(role)
    context.route("**/api/v1/**", fixtures.route)
    page = context.new_page()
    page.set_default_navigation_timeout(60000)
    try:
        page.goto(f"{BASE}/infrastructure/discovery", wait_until="domcontentloaded")
        # The bounds, as the server reports them.
        limits = page.get_by_role("list", name="Scan limits")
        for text in (
            "Private, loopback and link-local ranges only",
            "Up to 8,192 probes",
            "32 ranges, 8 ports at most",
            "Timeout 0.2–10 s per probe",
            "128 probes at once",
            "1 running scan per user",
            "No credentials are sent",
        ):
            expect(limits).to_contain_text(text)

        # A complete scan: found servers with port, OS hint and inventory match.
        scan_button(page, "10.0.0.11-40").click()
        found = page.locator("tr[data-host]")
        expect(found).to_have_count(3)
        known = page.locator('tr[data-host="10.0.0.11:22"]')
        expect(known).to_contain_text("Linux/Unix (OpenSSH)")
        expect(known).to_contain_text("Registered at this address and port")
        expect(known.get_by_role("link", name="cp-1")).to_have_attribute("href", f"/infrastructure/machines/{CP}")
        other_port = page.locator('tr[data-host="10.0.0.11:2222"]')
        expect(other_port).to_contain_text("Ubuntu")
        expect(other_port).to_contain_text("A known address of this machine, on another endpoint")
        new = page.locator('tr[data-host="10.0.0.40:22"]')
        expect(new).to_contain_text("Debian")
        expect(new).to_contain_text("db-2.lab.example")
        expect(new).to_contain_text("Not in the inventory")
        expect(page.get_by_text(f"3 SSH servers in {complete_result()['total']} probes")).to_be_visible()
        # Every other target, by outcome.
        outcomes = page.get_by_role("group", name="Show targets by outcome")
        outcomes.get_by_role("button", name="Refused").click()
        expect(page.get_by_role("list", name="Refused targets")).to_have_text("10.0.0.12:2222")
        outcomes.get_by_role("button", name="No SSH greeting").click()
        expect(page.get_by_role("list", name="No SSH greeting targets")).to_have_text("10.0.0.20:2222")
        outcomes.get_by_role("button", name="Timed out").click()
        expect(page.get_by_role("list", name="Timed out targets").locator("li")).to_have_count(53)
        outcomes.get_by_role("button", name="SSH found").click()

        if writer:
            # The Register column stays at the right edge of a table wider than the window.
            container = page.locator("[data-slot=table-container]")
            overflow = container.evaluate("el => el.scrollWidth - el.clientWidth")
            header = page.get_by_role("columnheader", name="Actions")
            assert header.evaluate("el => getComputedStyle(el).position") == "sticky"
            register = page.get_by_role("button", name="Register 10.0.0.40:22", exact=True)
            right = container.evaluate("el => el.getBoundingClientRect().right")
            for scroll in (0, max(0, overflow) // 2):
                container.evaluate(f"el => el.scrollLeft = {scroll}")
                box = register.bounding_box()
                assert box and right - 140 <= box["x"] and box["x"] + box["width"] <= right + 1, (scroll, box, right)
            # Registered endpoints have no Register button.
            expect(page.get_by_role("button", name="Register 10.0.0.11:22", exact=True)).to_have_count(0)
            expect(page.get_by_role("button", name="Register 10.0.0.11:2222", exact=True)).to_have_count(1)

            # Register from a result: only the address and port come from the scan.
            register.click()
            dialog = page.get_by_role("dialog", name="Register machine")
            expect(dialog).to_contain_text("Found by a network scan")
            expect(dialog).to_contain_text("nothing is trusted from it")
            expect(dialog.get_by_label("Host or IP address")).to_have_value("10.0.0.40")
            expect(dialog.get_by_label("SSH port")).to_have_value("22")
            expect(dialog.get_by_label("Name", exact=True)).to_have_value("db-2")
            # No fingerprint is taken from the scan: the key is checked at first contact.
            expect(dialog.get_by_label("Expected host key fingerprint (optional)")).to_have_value("")
            dialog.get_by_role("button", name="Cancel").click()
            expect(dialog).to_have_count(0)
        else:
            expect(page.get_by_role("button", name="Register 10.0.0.40:22", exact=True)).to_have_count(0)
            expect(page.get_by_role("columnheader", name="Actions")).to_have_count(0)

        # A cancelled scan is partial: probes done, and the targets never probed.
        scan_button(page, "192.168.5.1-40").click()
        expect(page.get_by_text("Partial", exact=True)).to_be_visible()
        banner = page.get_by_role("status").filter(has_text="stopped")
        expect(banner).to_contain_text("This scan was stopped after 8 of 40 probes. The results below are partial.")
        expect(banner).to_contain_text("32 targets were not probed")
        expect(page.get_by_text("1 SSH server in 8 of 40 probes")).to_be_visible()
        page.get_by_role("group", name="Show targets by outcome").get_by_role("button", name="Not probed").click()
        skipped = page.get_by_role("list", name="Not probed targets").locator("li")
        expect(skipped).to_have_count(32)
        expect(skipped.first).to_have_text("192.168.5.9:22")

        # A running scan: cancel (writers); a second scan is refused with the reason.
        scan_button(page, "10.0.0.0/24").click()
        expect(page.get_by_text("35% probed")).to_be_visible()
        if writer:
            page.get_by_role("button", name="Cancel scan").click()
            expect(page.get_by_text("Stopping the scan after the probes in flight")).to_be_visible()
            expect(page.get_by_role("button", name="Stopping…")).to_be_disabled()
            assert fixtures.cancelled == [f"/api/v1/operations/{RUNNING}/cancel"]

            page.get_by_label("Address ranges").fill("10.1.0.0/24")
            expect(page.get_by_text("254 addresses × 1 port = 254 probes.")).to_be_visible()
            page.get_by_label("Address ranges").fill("10.1.0.0/18")
            expect(page.get_by_text("16,382 addresses × 1 port = 16,382 probes (more than 8,192")).to_be_visible()
            expect(page.get_by_role("button", name="Scan", exact=True)).to_be_disabled()
            page.get_by_label("Address ranges").fill("10.1.0.0/24")
            page.get_by_label("Timeout (s)").fill("20")
            expect(page.get_by_role("button", name="Scan", exact=True)).to_be_disabled()
            page.get_by_label("Timeout (s)").fill("0.5")
            page.get_by_role("button", name="Scan", exact=True).click()
            expect(page.get_by_role("alert").filter(has_text="You already have")).to_have_text(REFUSAL)
            assert fixtures.scans == [{"ranges": ["10.1.0.0/24"], "ports": [22], "timeout_seconds": 0.5}], fixtures.scans
        else:
            expect(page.get_by_role("button", name="Cancel scan")).to_have_count(0)
            expect(page.get_by_label("Address ranges")).to_have_count(0)
            expect(page.get_by_text("Your role can view scans and their results")).to_be_visible()

        assert not fixtures.mutations, fixtures.mutations
        print(
            f"PASS {role}: limits shown, outcomes per target, inventory matches, partial scan, "
            + (
                "cancel, refused second scan, probe estimate, pinned Register, registration trusts nothing"
                if writer
                else "no scan/cancel/register controls"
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

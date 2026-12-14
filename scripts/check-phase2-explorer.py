"""Fixture-only browser acceptance for the Phase 2 Step 10 API explorer and schema-driven editing.

Every API request is intercepted; nothing reaches FastAPI or a cluster. Requires a current UI
on PHASE2_UI_BASE (default http://127.0.0.1:3001). Source scripts/dev-env.sh first.
"""

from __future__ import annotations

import copy
import json
import os
import re
import runpy
import time
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import yaml
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
WORKSPACES = runpy.run_path(str(ROOT / "scripts/check-phase2-workspaces.py"))
A, B = WORKSPACES["A"], WORKSPACES["B"]
BASE = os.environ.get("PHASE2_UI_BASE", "http://127.0.0.1:3001")
ROLES = tuple(os.environ.get("PHASE2_ROLES", "platform-admin,operator,viewer").split(","))
SENTINEL = "fixture-revealed-content-sentinel"
GROUP = "validation.example.com"
WRITE = ["create", "update", "merge_patch", "delete"]


def policy(role, *, mode=None, content="withheld", reason="Not classified for generic changes; inspect only", key=None):
    actions = WRITE if mode else []
    writable = role != "viewer"
    return {
        "list": True,
        "get": True,
        "content": content,
        "registry_key": key,
        "mutations": {
            "mode": mode,
            "enabled": bool(actions) and writable,
            "actions": actions if writable else [],
            "reason": None if mode and writable else ("Changes require cluster write permission" if mode else reason),
        },
        "subresources": "Subresources are listed for information only and cannot be addressed here.",
    }


def descriptor(role, group, version, resource, kind, *, namespaced=True, source="api", schema="openapi_v3", preferred=True, **pol):
    return {
        "group": group,
        "version": version,
        "group_version": f"{group}/{version}" if group else version,
        "resource": resource,
        "kind": kind,
        "namespaced": namespaced,
        "verbs": ["create", "delete", "get", "list", "patch", "update", "watch"],
        "short_names": [],
        "preferred_version": "v1",
        "preferred": preferred,
        "source": source,
        "schema": schema,
        "subresources": ["status"] if source == "crd" else [],
        "crd_definition": f"{resource}.{group}" if source == "crd" else None,
        "policy": policy(role, **pol),
    }


def row(name, namespace="apps", uid=None, controller=None, **extra):
    return {
        "name": name,
        "namespace": namespace,
        "uid": uid or f"uid-{name}",
        "resource_version": "5",
        "generation": 1,
        "observed_generation": 1,
        "created_at": "2026-12-10T10:00:00Z",
        "deletion_timestamp": None,
        "conditions": [{"type": "Ready", "status": "True", "last_transition_time": "2026-12-10T10:00:00Z"}],
        "finalizer_count": 0,
        "owner_count": 1 if controller else 0,
        "kind": extra.pop("kind", "Widget"),
        "label_count": 0,
        "controller": controller,
        **extra,
    }


WIDGET_SCHEMA = {
    "type": "object",
    "required": ["metadata", "spec"],
    "properties": {
        "apiVersion": {"type": "string", "x-kplatform-fixed": True},
        "kind": {"type": "string", "x-kplatform-fixed": True},
        "metadata": {
            "type": "object",
            "required": ["name"],
            "x-kplatform-metadata": True,
            "properties": {
                "name": {"type": "string", "maxLength": 253},
                "namespace": {"type": "string", "maxLength": 63},
                "labels": {"type": "object", "additionalProperties": {"type": "string"}},
                "annotations": {"type": "object", "additionalProperties": {"type": "string"}},
            },
        },
        "spec": {
            "type": "object",
            "required": ["size"],
            "properties": {
                "size": {"type": "integer", "minimum": 1, "description": "Replica-like size."},
                "mode": {"type": "string", "enum": ["Fast", "Safe"]},
                "enabled": {"type": "boolean"},
                "note": {"type": "string", "nullable": True},
                "port": {"x-kubernetes-int-or-string": True},
                "tags": {"type": "array", "items": {"type": "string"}, "x-kubernetes-list-type": "set"},
                "rules": {
                    "type": "array",
                    "items": {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}, "weight": {"type": "integer"}}},
                },
                "limits": {"type": "object", "additionalProperties": {"type": "integer"}},
                "raw": {"x-kplatform-unsupported": "preserve_unknown"},
                "guarded": {"type": "string", "x-kplatform-validation-rules": 1},
            },
        },
    },
}
EXISTING = {
    "apiVersion": f"{GROUP}/v1",
    "kind": "Widget",
    "metadata": {"name": "proof", "namespace": "apps"},
    "spec": {"size": 1, "future": "keep-me", "raw": {"anything": [1, "two"]}, "flag": "on"},
}


class Fixtures(WORKSPACES["Fixtures"]):
    def __init__(self, role):
        super().__init__(role)
        self.posts: list[tuple[str, dict]] = []
        self.created = False
        self.versions: dict[str, int] = {}  # name -> resourceVersion, bumped by every executed change

    def rv(self, name):
        return str(self.versions.get(name, 5))

    def catalog(self):
        r = self.role
        return {
            "descriptors": [
                descriptor(r, "apps", "v1", "deployments", "Deployment", mode="workload", content="registry", key="deployments"),
                descriptor(r, "coordination.k8s.io", "v1", "leases", "Lease"),
                descriptor(r, "", "v1", "secrets", "Secret", content="secret_reveal", reason="Secrets use the Secret form and audited reveal; values never pass through the explorer"),
                descriptor(r, GROUP, "v1", "widgets", "Widget", source="crd", schema="structural", mode="custom_resource"),
                descriptor(r, GROUP, "v1beta1", "widgets", "Widget", source="crd", schema="none", preferred=False, mode="custom_resource"),
            ],
            "partial": [{"source": "metrics.k8s.io/v1beta1", "reason": "unavailable"}],
            "truncated": False,
            "rejected_entries": 0,
            "requests": 9,
            "bytes": 4096,
            "fetched_at": "2026-12-10T12:00:00Z",
            "cache": {"source": "live", "age_seconds": 0},
            "limits": {"descriptors": 1024},
        }

    def ident(self, data):
        return next(
            d for d in self.catalog()["descriptors"]
            if (d["group"], d["version"], d["resource"]) == (data.get("group", ""), data["version"], data["resource"])
        )

    def route(self, route):
        request = route.request
        url = urlsplit(request.url)
        path, query = url.path, {k: v[0] for k, v in parse_qs(url.query).items()}
        if "/explorer/" not in path:
            return super().route(route)
        tail = path.split("/explorer/")[1]
        if request.method == "POST":
            body = request.post_data_json
            self.posts.append((tail, body))
            return self.post(route, tail, body)
        if tail == "catalog":
            return route.fulfill(json=self.catalog())
        d = self.ident(query)
        if tail == "resources":
            return self.listing(route, d, query)
        if tail == "resource":
            return self.detail(route, d, query)
        route.fulfill(status=404, json={"error": {"code": "not_found", "message": "No fixture"}})

    def listing(self, route, d, query):
        ns = query.get("namespace")
        if ns == "denied":
            return route.fulfill(status=403, json={"error": {"code": "permission_denied", "message": "Kubernetes denied this read (credentials or RBAC)"}})
        if d["resource"] == "leases":
            items = [row("lock", kind="Lease", controller={"kind": "Deployment", "name": "web"})]
            token = None
        elif d["resource"] == "widgets" and ns == "empty":
            items, token = [], None
        elif d["resource"] == "widgets" and not ns:
            start = 0 if not query.get("continue_token") else 100
            count = 100 if start == 0 else 20
            items = [row(f"w{i:03}") for i in range(start, start + count)]
            if start == 0:
                items[0] = row("proof")
                items[1] = row("owned", controller={"kind": "Gadget", "name": "g1"})
            token = "page-2" if start == 0 else None
        else:
            items, token = [row("proof"), *([row("made")] if self.created else [])], None
        route.fulfill(json={
            "descriptor": d, "policy": d["policy"], "items": items, "continue_token": token,
            "coverage": {"returned": len(items), "seen": len(items), "remaining_item_count": 20 if token else None, "complete": token is None, "truncated": False, "logical_limit": 2000},
            "observed_at": "2026-12-10T12:00:00Z",
        })

    def detail(self, route, d, query):
        name = query["name"]
        if name == "replaced" or (query.get("expected_uid") and query["expected_uid"] != f"uid-{name}"):
            return route.fulfill(status=409, json={"error": {"code": "conflict", "message": "The object was replaced; refresh the selection"}})
        controller = {"kind": "Gadget", "name": "g1"} if name == "owned" else None
        body = {"descriptor": d, "policy": d["policy"], "summary": row(name, kind=d["kind"], controller=controller, resource_version=self.rv(name)), "observed_at": "2026-12-10T12:00:00Z"}
        if d["policy"]["content"] == "registry":
            body["yaml"] = "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: web\n"
        else:
            body["notice"] = "Content is withheld until an authorized, audited reveal."
        route.fulfill(json=body)

    def post(self, route, tail, body):
        if tail == "reveal":
            assert body["expected_uid"] == f"uid-{body['name']}", body
            edit = copy.deepcopy(EXISTING)
            edit["metadata"]["name"] = body["name"]
            text = yaml.safe_dump(edit, sort_keys=False)
            return route.fulfill(json={"yaml": text + f"# {SENTINEL}\n", "edit_yaml": text, "uid": f"uid-{body['name']}", "resource_version": self.rv(body["name"])})
        if tail == "schema":
            available = body["version"] == "v1"
            return route.fulfill(json={
                "group_version": f"{GROUP}/{body['version']}", "resource": body["resource"], "kind": "Widget", "source": "crd",
                "status": "available" if available else "missing",
                "reason": None if available else "This CRD version publishes no OpenAPI schema",
                "schema": WIDGET_SCHEMA if available else None,
                "unsupported": [{"path": "$.spec.raw", "reason": "preserve_unknown"}] if available else [],
                "withheld": {"defaults": 1, "examples": 0, "validation_rules": 1} if available else {"defaults": 0, "examples": 0, "validation_rules": 0},
                "limits": {},
            })
        if tail == "reviews":
            if body["name"] == "owned" and not body.get("acknowledge_controller"):
                return route.fulfill(status=428, json={"error": {"code": "confirmation_required", "message": "This object is managed by Gadget g1. Acknowledge the controller to continue.", "details": {"controller": {"kind": "Gadget", "name": "g1"}}}})
            if body["action"] != "create" and body.get("expected_resource_version") != self.rv(body["name"]):
                return route.fulfill(status=409, json={"error": {"code": "conflict", "message": "The selected object changed or is missing; refresh it and review again"}})
            review_id = f"00000000-0000-0000-0000-{len(self.posts):012}"
            return route.fulfill(json={
                "id": review_id, "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(), "action": body["action"],
                "group_version": f"{GROUP}/v1", "resource": "widgets", "kind": "Widget", "namespace": body.get("namespace"), "name": body["name"],
                "fields": ["change /spec/size"] if body["action"] != "delete" else [], "confirm": body["name"],
                "notice": "Server dry run passed. Field paths only; values and raw admission responses are withheld.",
            })
        if tail == "execute":
            review = next(b for t, b in reversed(self.posts) if t == "reviews")
            if review["action"] == "create":
                self.created = True
            else:
                self.versions[review["name"]] = int(self.rv(review["name"])) + 1
            return route.fulfill(json={
                "action": review["action"], "status": {"create": "created", "update": "updated", "merge_patch": "patched", "delete": "deletion_requested"}[review["action"]],
                "uid": f"uid-{review['name']}", "group_version": f"{GROUP}/v1", "resource": "widgets", "kind": "Widget", "namespace": review.get("namespace"), "name": review["name"],
            })
        route.fulfill(status=404, json={"error": {"code": "not_found", "message": "No fixture"}})

    def last(self, tail):
        return next(b for t, b in reversed(self.posts) if t == tail)


def editor_text(scope):
    return scope.locator(".cm-content").first.inner_text()


def set_editor(scope, text):
    content = scope.locator(".cm-content").first
    content.click()
    content.press("ControlOrMeta+a")
    content.press("Delete")
    content.fill(text)


def confirm(page, name, label):
    alert = page.get_by_role("alertdialog")
    alert.locator("#confirm-text").fill(name)
    alert.get_by_role("button", name=label, exact=True).click()


def run(browser, role):
    expect.set_options(timeout=15000)
    context = browser.new_context(viewport={"width": 1400, "height": 950})
    fixtures = Fixtures(role)
    context.route("**/api/v1/**", fixtures.route)
    context.add_init_script(f"localStorage.setItem('kplatform.selectedCluster', '{B}')")
    page = context.new_page()
    page.set_default_navigation_timeout(60000)
    try:
        # Catalog coverage, search and selection identity.
        page.goto(f"{BASE}/kubernetes/explorer?cluster={A}", wait_until="domcontentloaded")
        status = page.get_by_label("Catalog coverage")
        expect(status).to_contain_text("5 resource types discovered")
        expect(status).to_contain_text("metrics.k8s.io/v1beta1 (API unavailable)")
        expect(page.get_by_text("Choose a resource type", exact=True)).to_be_visible()
        page.get_by_label("Search resource types").fill("lease")
        expect(page).to_have_url(re.compile("q=lease"))
        page.get_by_role("button", name=re.compile("^Lease")).click()
        expect(page).to_have_url(re.compile(r"api=coordination\.k8s\.io%2Fv1&res=leases"))
        expect(page.get_by_label("Resource type", exact=True)).to_contain_text("Not classified for generic changes; inspect only")
        # Owner navigation to the dedicated workspace; built-in outside the registry is inspectable.
        expect(page.get_by_role("link", name="Deployment/web")).to_have_attribute("href", re.compile("/workloads/deployments\\?"))
        page.get_by_role("button", name="lock", exact=True).click()
        dialog = page.get_by_role("dialog", name="Lease lock")
        expect(dialog).to_be_visible()
        expect(page).to_have_url(re.compile("obj=lock&objNs=apps&uid=uid-lock&tab=overview"))
        dialog.get_by_role("tab", name="Content").click()
        expect(page).to_have_url(re.compile("tab=content"))
        if role == "viewer":
            expect(dialog.get_by_text("Revealing content needs the secrets.reveal permission.")).to_be_visible()
        else:
            dialog.get_by_role("button", name="Reveal content (audited)").click()
            expect(dialog.locator(".cm-content")).to_contain_text(SENTINEL)
        dialog.get_by_role("tab", name="Change").click()
        expect(dialog.get_by_text("Not classified for generic changes; inspect only")).to_be_visible()
        # Tabs replace the history entry: Back leaves the object, Forward restores it on the last tab.
        page.go_back(wait_until="domcontentloaded")
        expect(page.get_by_role("dialog")).to_have_count(0)
        expect(page).not_to_have_url(re.compile("obj="))
        page.go_forward(wait_until="domcontentloaded")
        expect(page).to_have_url(re.compile("obj=lock.*tab=change"))
        expect(page.get_by_role("dialog", name="Lease lock")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.get_by_role("dialog")).to_have_count(0)
        expect(page).not_to_have_url(re.compile("obj="))
        expect(page).to_have_url(re.compile("res=leases"))

        # Selections missing from the catalog are kept and explained, never switched.
        page.goto(f"{BASE}/kubernetes/explorer?cluster={A}&api=metrics.k8s.io/v1beta1&res=nodes", wait_until="domcontentloaded")
        expect(page.get_by_label("Selection not in catalog")).to_contain_text("discovery of metrics.k8s.io/v1beta1 was incomplete (API unavailable)")
        page.goto(f"{BASE}/kubernetes/explorer?cluster={A}&api={GROUP}/v2&res=widgets", wait_until="domcontentloaded")
        missing = page.get_by_label("Selection not in catalog")
        expect(missing).to_contain_text("does not serve this group, version and resource")
        expect(missing.get_by_role("button", name=f"{GROUP}/v1beta1")).to_be_visible()
        expect(page).to_have_url(re.compile(r"api=validation\.example\.com(%2F|/)v2"))
        page.goto(f"{BASE}/kubernetes/explorer?cluster={A}&api=Bad/v1&res=widgets", wait_until="domcontentloaded")
        expect(page.get_by_text("The link's resource identity is malformed and was ignored.")).to_be_visible()

        # Bounded paging, denied and empty states, filter retention.
        page.goto(f"{BASE}/kubernetes/explorer?cluster={A}&api={GROUP}/v1&res=widgets", wait_until="domcontentloaded")
        objects = page.get_by_label("Widget objects")
        expect(objects).to_contain_text("100 loaded · about 20 more")
        objects.get_by_role("button", name="Load next 100 objects").click()
        expect(objects).to_contain_text("120 loaded (complete)")
        expect(objects.get_by_role("button", name="Load next 100 objects")).to_have_count(0)
        expect(objects.get_by_text("Gadget/g1")).to_be_visible()  # ambiguous/unknown owner kinds stay text
        objects.get_by_label("Filter by name").fill("w11")
        expect(page).to_have_url(re.compile("filter=w11"))
        expect(objects.get_by_role("button", name=re.compile("^w11"))).to_have_count(10)
        page.goto(f"{BASE}/kubernetes/explorer?cluster={A}&api={GROUP}/v1&res=widgets&ns=denied", wait_until="domcontentloaded")
        expect(page.get_by_text("Kubernetes denied listing this resource")).to_be_visible()
        expect(page.get_by_label("Namespace", exact=True)).to_have_value("denied")
        expect(page.get_by_role("option", name="denied (not returned)")).to_have_count(1)
        page.goto(f"{BASE}/kubernetes/explorer?cluster={A}&api={GROUP}/v1&res=widgets&ns=empty", wait_until="domcontentloaded")
        expect(page.get_by_text("Nothing in namespace empty.")).to_be_visible()

        # A replaced object hides every control for the stale identity.
        page.goto(f"{BASE}/kubernetes/explorer?cluster={A}&api={GROUP}/v1&res=widgets&ns=apps&obj=proof&objNs=apps&uid=stale&tab=change", wait_until="domcontentloaded")
        replaced = page.get_by_role("dialog", name="Widget proof")
        expect(replaced.get_by_text("deleted and recreated since the link was made")).to_be_visible()
        expect(replaced.get_by_role("tab")).to_have_count(0)

        if role == "viewer":
            page.goto(f"{BASE}/kubernetes/explorer?cluster={A}&api={GROUP}/v1&res=widgets&ns=apps", wait_until="domcontentloaded")
            expect(page.get_by_text("Changes require cluster write permission").first).to_be_visible()
            expect(page.get_by_role("button", name="Create Widget")).to_have_count(0)
            page.get_by_role("button", name="proof", exact=True).click()
            page.get_by_role("dialog", name="Widget proof").get_by_role("tab", name="Change").click()
            expect(page.get_by_role("dialog").get_by_text("Changes require cluster write permission")).to_be_visible()
            assert not fixtures.posts, fixtures.posts
            print("PASS viewer: catalog/partial/retained selections, paging, denied/empty/replaced states, no reveal or change requests")
            return

        # Schema-driven create: identity only pre-filled, nothing invented, typed input never coerced.
        page.goto(f"{BASE}/kubernetes/explorer?cluster={A}&api={GROUP}/v1&res=widgets&ns=apps", wait_until="domcontentloaded")
        page.get_by_role("button", name="Create Widget").click()
        create = page.get_by_label("Create Widget", exact=True)
        expect(create.get_by_role("button", name="Review create")).to_be_disabled()  # labelled create before a name exists
        create.get_by_role("button", name="Generated form").click()
        expect(create.get_by_label("Unset apiVersion")).to_have_count(0)  # fixed identity cannot be unset
        expect(create.get_by_label("Unset kind")).to_have_count(0)
        expect(create.get_by_text("Withheld from the form: 1 default and 0 examples (nothing is pre-filled); 1 server validation rule run during review.")).to_be_visible()
        expect(create.get_by_text("$.spec: Required")).to_be_visible()
        form = create.get_by_label("Generated resource form")
        form.get_by_label("name", exact=True).fill("made")
        form.get_by_role("button", name="Add spec").click()
        size = form.get_by_label("size", exact=True)
        size.fill("3.5")
        expect(form.get_by_text("Not applied: Enter a whole number.")).to_be_visible()
        expect(create.get_by_role("button", name="Review create")).to_be_disabled()
        size.fill("3")
        form.get_by_label("mode", exact=True).select_option("Fast")
        form.get_by_role("button", name="Add tags list").click()
        form.get_by_label("New item value").first.fill("blue")
        form.get_by_role("button", name="Add item").first.click()
        form.get_by_role("button", name="Add limits").click()
        form.get_by_label("New entry key").last.fill("cpu")
        form.get_by_label("New entry value").last.fill("4")
        form.get_by_role("button", name="Add entry").last.click()
        form.get_by_role("button", name="Add rules list").click()
        form.get_by_role("button", name="Add item").last.click()
        expect(create.get_by_text("$.spec.rules[0].name: Required")).to_be_visible()
        form.get_by_label("Remove rules item 1").click()
        form.get_by_label("port", exact=True).fill("8080")
        expect(create.get_by_text("Not editable in the form (free-form content (unknown fields preserved))", exact=False)).to_be_visible()
        create.get_by_role("button", name="Reviewed YAML").click()
        text = editor_text(create)
        assert "made" in text and "size: 3" in text, text
        create.get_by_role("button", name="Review create").click()
        manifest = yaml.safe_load(fixtures.last("reviews")["manifest"])
        assert manifest == {
            "apiVersion": f"{GROUP}/v1",
            "kind": "Widget",
            "metadata": {"name": "made", "namespace": "apps"},
            "spec": {"size": 3, "mode": "Fast", "tags": ["blue"], "limits": {"cpu": 4}, "rules": [], "port": 8080},
        }, manifest
        create.get_by_role("button", name="Confirm reviewed create").click()
        confirm(page, "made", "Execute create")
        expect(page.get_by_role("dialog", name="Widget made")).to_be_visible()
        expect(page).to_have_url(re.compile("obj=made&objNs=apps&uid=uid-made"))
        page.keyboard.press("Escape")

        # Conversions that could change meaning stay in YAML.
        page.get_by_role("button", name="Create Widget").click()
        create = page.get_by_label("Create Widget", exact=True)
        set_editor(create, "apiVersion: validation.example.com/v1\nkind: Widget\nmetadata: &m\n  name: x\nspec: *m\n")
        create.get_by_role("button", name="Generated form").click()
        expect(create.get_by_text("Staying in YAML: The YAML uses anchors or aliases; keep editing in YAML.")).to_be_visible()
        create.get_by_role("button", name="Close").click()

        # Missing schema: no falsely complete form.
        page.goto(f"{BASE}/kubernetes/explorer?cluster={A}&api={GROUP}/v1beta1&res=widgets&all=1&ns=apps", wait_until="domcontentloaded")
        page.get_by_role("button", name="Create Widget").click()
        create = page.get_by_label("Create Widget", exact=True)
        create.get_by_role("button", name="Generated form").click()
        expect(create.get_by_text("No schema is published for this type: This CRD version publishes no OpenAPI schema.", exact=False)).to_be_visible()
        expect(create.get_by_label("Manifest YAML editor")).to_be_visible()
        expect(create.get_by_label("Generated resource form")).to_have_count(0)

        # Edit through the form keeps undescribed and YAML-only fields and YAML 1.1 strings.
        page.goto(f"{BASE}/kubernetes/explorer?cluster={A}&api={GROUP}/v1&res=widgets&ns=apps&obj=proof&objNs=apps&uid=uid-proof&tab=change", wait_until="domcontentloaded")
        dialog = page.get_by_role("dialog", name="Widget proof")
        dialog.get_by_role("button", name="Load content for editing (audited)").click()
        dialog.get_by_role("button", name="Generated form").click()
        form = dialog.get_by_label("Generated resource form")
        expect(form.get_by_label("name", exact=True)).to_have_count(0)  # identity is locked
        expect(dialog.get_by_text("Kept as-is (not described by the schema; edit in YAML): future, flag")).to_be_visible()
        form.get_by_label("size", exact=True).fill("2")
        dialog.get_by_role("button", name="Review edit (replace)").click()
        sent = fixtures.last("reviews")
        assert sent["expected_uid"] == "uid-proof" and sent["expected_resource_version"] == "5", sent
        edited = yaml.safe_load(sent["manifest"])
        assert edited["spec"] == {"size": 2, "future": "keep-me", "raw": {"anything": [1, "two"]}, "flag": "on"}, edited
        assert "status" not in edited and edited["metadata"] == {"name": "proof", "namespace": "apps"}, edited
        dialog.get_by_role("button", name="Confirm reviewed edit (replace)").click()
        confirm(page, "proof", "Execute edit (replace)")
        expect(page.get_by_text("Widget proof updated")).to_be_visible()

        # Merge patch and delete through reviews.
        dialog.get_by_label("Change type").select_option("merge_patch")
        set_editor(dialog.get_by_label("Merge patch editor"), "metadata:\n  labels:\n    tier: gold\n")
        dialog.get_by_role("button", name="Review merge patch").click()
        assert yaml.safe_load(fixtures.last("reviews")["patch"]) == {"metadata": {"labels": {"tier": "gold"}}}
        expect(dialog.get_by_label("Reviewed change")).to_contain_text("change /spec/size")
        set_editor(dialog.get_by_label("Merge patch editor"), "metadata:\n  labels:\n    tier: silver\n")
        expect(dialog.get_by_text("Changed since the review; review again.")).to_be_visible()
        dialog.get_by_label("Change type").select_option("delete")
        dialog.get_by_role("button", name="Review delete").click()
        dialog.get_by_role("button", name="Confirm reviewed delete").click()
        confirm(page, "proof", "Execute delete")
        expect(page.get_by_text("Deletion requested for proof")).to_be_visible()
        expect(page.get_by_role("dialog", name="Widget proof")).to_have_count(0)

        # Controller-managed objects need an explicit acknowledgement.
        page.goto(f"{BASE}/kubernetes/explorer?cluster={A}&api={GROUP}/v1&res=widgets&obj=owned&objNs=apps&tab=change", wait_until="domcontentloaded")
        dialog = page.get_by_role("dialog", name="Widget owned")
        expect(page).to_have_url(re.compile("uid=uid-owned"))  # a UID-less link pins the first verified object
        dialog.get_by_label("Change type").select_option("delete")
        dialog.get_by_role("button", name="Review delete").click()
        expect(dialog.get_by_text("Acknowledge the controller to continue.", exact=False)).to_be_visible()
        dialog.get_by_role("checkbox").check()
        dialog.get_by_role("button", name="Review delete").click()
        assert fixtures.last("reviews")["acknowledge_controller"] is True
        expect(dialog.get_by_label("Reviewed change")).to_be_visible()

        # Changing cluster clears the explorer identity and closes the dialog.
        page.evaluate(f"localStorage.setItem('kplatform.selectedCluster', '{B}'); window.dispatchEvent(new Event('kplatform:selected-cluster'))")
        expect(page).to_have_url(f"{BASE}/kubernetes/explorer?cluster={B}")
        expect(page.get_by_role("dialog")).to_have_count(0)
        expect(page.get_by_text("Choose a resource type", exact=True)).to_be_visible()
        schema_reads = [b for t, b in fixtures.posts if t == "schema"]
        assert len(schema_reads) >= 2, schema_reads
        print(f"PASS {role}: catalog/partial/retained selections, paging, states, schema form create/edit, YAML fallback, patch/delete, controller ack, context reset")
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
    results = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            for role in ROLES:
                run(browser, role)
                results.append(role)
        finally:
            browser.close()
    print(json.dumps({"passed_roles": results}))

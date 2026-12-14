"""Fixture-only browser acceptance for Phase 2 Step 11: actions, logs, events and pod terminals.

Every API request and terminal WebSocket is intercepted; nothing reaches FastAPI or a cluster.
Requires a current UI on PHASE2_UI_BASE (default http://127.0.0.1:3001). Source
scripts/dev-env.sh first. Fixture transport success is not live workload qualification.
"""

from __future__ import annotations

import json
import os
import re
import runpy
import time
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
WORKSPACES = runpy.run_path(str(ROOT / "scripts/check-phase2-workspaces.py"))
MUTATIONS = runpy.run_path(str(ROOT / "scripts/check-phase2-mutations.py"))
A = WORKSPACES["A"]
BASE = os.environ.get("PHASE2_UI_BASE", "http://127.0.0.1:3001")
ROLES = tuple(os.environ.get("PHASE2_ROLES", "platform-admin,operator,viewer").split(","))
NODE_PORT = "outside the cluster's valid node port range (30000-32767)"


def coverage(**sources):
    merged = {"objects": {"state": "complete", "truncated": False}, **sources}
    return {
        "observed_at": "2026-12-14T12:00:00Z",
        "partial": any(s["state"] != "complete" for s in merged.values()),
        "sources": merged,
    }


def error(status, code, message, **details):
    return {"status": status, "json": {"error": {"code": code, "message": message, "details": details}}}


CONTAINERS = [
    {"name": "setup", "type": "init", "state": "terminated", "reason": "Completed", "started": True, "previous_logs": False, "restarts": 0},
    {"name": "app", "type": "regular", "state": "running", "reason": None, "started": True, "previous_logs": True, "restarts": 2},
    {"name": "sidecar", "type": "regular", "state": "waiting", "reason": "ContainerCreating", "started": False, "previous_logs": False, "restarts": 0},
]
EVENTS = [
    {"namespace": "apps", "type": "Warning", "reason": "BackOff", "message": "Back-off restarting failed container", "object": "Pod/web-1",
     "count": 5, "first_seen": "2026-12-14T11:40:00Z", "last_seen": "2026-12-14T11:58:00Z", "source": "kubelet"},
    {"namespace": "apps", "type": "Normal", "reason": "Pulled", "message": "Container image already present", "object": "Pod/web-1",
     "count": None, "first_seen": None, "last_seen": "2026-12-14T11:30:00Z", "source": None},
]


class Fixtures(WORKSPACES["Fixtures"]):
    def __init__(self, role):
        super().__init__(role)
        self.logs = []
        self.streams = []
        self.held_streams = []
        self.writes = []
        self.events_mode = "truncated"
        self.logs_mode = "normal"
        self.stream_mode = "end"
        self.trigger_tokens = []
        self.web = {"generation": 5, "observed": 5, "rv": 11}
        self.restart_conflict = True

    # ------------------------------------------------------------------ objects
    def pod(self):
        events = {
            "truncated": {"state": "partial", "truncated": True},
            "denied": {"state": "unavailable", "reason": "denied", "message": "Kubernetes denied reading events for this object"},
            "failed": {"state": "unavailable", "reason": "failed", "message": "Events could not be read; the object details are still current"},
        }[self.events_mode]
        meta = {"name": "web-1", "namespace": "apps", "uid": "pod-uid", "resourceVersion": "3"}
        return {
            "kind": "Pod",
            "summary": {"name": "web-1", "namespace": "apps", "uid": "pod-uid", "labels": {}, "owners": [], "created": None, "status": "Running", "phase": "Running", "restarts": 2},
            "object": {"apiVersion": "v1", "kind": "Pod", "metadata": meta, "spec": {"containers": [{"name": "app"}, {"name": "sidecar"}], "initContainers": [{"name": "setup"}]}},
            "yaml": "apiVersion: v1\nkind: Pod\nmetadata:\n  name: web-1\n  namespace: apps\n",
            "events": [] if self.events_mode != "truncated" else EVENTS,
            "coverage": coverage(events=events),
            "capabilities": {"scale": False, "restart": False, "delete": True, "namespaced": True},
            "containers": ["app", "sidecar"],
            "init_containers": ["setup"],
            "container_states": CONTAINERS,
        }

    def deployment(self, name):
        foreign = name == "api"
        meta = {"name": name, "namespace": "apps", "uid": f"{name}-uid", "resourceVersion": str(self.web["rv"] if name == "web" else 4), "generation": self.web["generation"] if name == "web" else 2}
        autoscalers = [{"name": "api-keda", "uid": "hpa-uid", "managed_by_platform": False, "minimum": 2, "maximum": 6, "current_replicas": 3, "desired_replicas": 4,
                        "able_to_scale": "True", "scaling_limited": False, "limited_reason": None}] if foreign else []
        return {
            "kind": "Deployment",
            "summary": {"name": name, "namespace": "apps", "uid": f"{name}-uid", "labels": {}, "owners": [], "created": None, "replicas": 2, "ready": "2/2"},
            "object": {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": meta, "spec": {"replicas": 2},
                       "status": {"observedGeneration": self.web["observed"] if name == "web" else 2}},
            "yaml": f"apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: {name}\n  namespace: apps\nspec:\n  replicas: 2\n",
            "events": [],
            "coverage": coverage(events={"state": "complete", "truncated": False}, scaling_policy={"state": "complete", "truncated": False}),
            "capabilities": {"scale": True, "restart": True, "delete": True, "namespaced": True},
            "scaling_policy": None,
            "autoscalers": autoscalers,
            "rollout": {"state": "progressing", "message": "1 of 2 replicas updated"} if self.web["observed"] < 6 or name != "web" else {"state": "complete", "message": "All 2 replicas updated and available"},
            "history": [],
            "pods": [],
            "services": [],
        }

    # ------------------------------------------------------------------ routing
    def route(self, route):
        request = route.request
        url = urlsplit(request.url)
        path, query = url.path, {k: v[0] for k, v in parse_qs(url.query).items()}
        if path.endswith("/resources/pods/apps/web-1") and request.method == "GET":
            return route.fulfill(json=self.pod())
        if re.search(r"/resources/deployments/apps/(web|api)$", path) and request.method == "GET":
            return route.fulfill(json=self.deployment(path.rsplit("/", 1)[1]))
        if path.endswith("/resources/cronjobs/apps/nightly") and request.method == "GET":
            return route.fulfill(json=MUTATIONS["live_cronjob"](False))
        if path.endswith("/pods/apps/web-1/logs"):
            return self.snapshot(route, query)
        if path.endswith("/pods/apps/web-1/logs/stream"):
            return self.stream(route, query)
        if request.method != "GET":
            return self.write(route, path, request)
        return super().route(route)

    def snapshot(self, route, query):
        self.logs.append(query)
        assert query.get("uid") == "pod-uid", query
        if self.logs_mode == "denied":
            return route.fulfill(**error(403, "permission_denied", "Kubernetes denied reading this container's log", log_state="denied"))
        container = query.get("container")
        if container == "sidecar":
            return route.fulfill(**error(409, "invalid_state", "Container 'sidecar' has not started yet (ContainerCreating), so it has no log", log_state="not_started"))
        if container == "setup" and query.get("previous") == "true":
            return route.fulfill(**error(409, "invalid_state", "Container 'setup' has no previous instance: it has not restarted since this Pod started", log_state="no_previous"))
        text = {"app": "app line 1\napp line 2\n", "setup": ""}[container]
        if query.get("previous") == "true":
            text = "previous crash: exit 1\n"
        headers = {"x-log-container": container, "x-log-truncated": "true" if self.logs_mode == "truncated" else "false"}
        route.fulfill(status=200, body=text, content_type="text/plain", headers=headers)

    def stream(self, route, query):
        self.streams.append(query)
        if self.stream_mode == "hold":
            self.held_streams.append(route)
            return None
        body = (
            f"event: open\ndata: {json.dumps({'container': query.get('container'), 'pod_uid': 'pod-uid'})}\n\n"
            'event: line\ndata: "live line 1"\n\n'
            'event: line\ndata: "live line 2"\n\n'
            'event: end\ndata: {"reason": "time"}\n\n'
        )
        return route.fulfill(status=200, body=body, content_type="text/event-stream")

    def write(self, route, path, request):
        assert self.role != "viewer", f"Viewer attempted {request.method} {path}"
        data = request.post_data_json if request.post_data else {}
        self.writes.append((request.method, path, data))
        if path.endswith("/resources/deployments/apps/web/scale"):
            assert data["expected_target"] == {"uid": "web-uid", "resource_version": str(self.web["rv"])}, data
            self.web.update(generation=6, rv=self.web["rv"] + 1)
            return route.fulfill(json={"replicas": data["replicas"], "previous": 2, "generation": 6, "observed_generation": 5, "resource_version": str(self.web["rv"])})
        if path.endswith("/resources/deployments/apps/web/restart"):
            return route.fulfill(**error(409, "conflict", "Action target changed or was replaced; refresh its details before trying again"))
        if path.endswith("/cronjobs/apps/nightly/trigger"):
            token = data.get("run_token")
            assert token and re.fullmatch(r"[a-z0-9]{12}", token), data
            self.trigger_tokens.append(token)
            if len(self.trigger_tokens) == 1:
                return route.fulfill(**error(409, "mutation_outcome_unknown", "Action outcome is uncertain; inspect live state before retrying"))
            return route.fulfill(json={"job": f"nightly-manual-{token}", "namespace": "apps", "uid": "manual-uid", "owner": {"kind": "CronJob", "name": "nightly", "uid": "cron-uid"}, "repeated": True})
        if path.endswith("/cronjobs/apps/nightly/suspend"):
            return route.fulfill(json={"suspend": data["suspend"], "active_jobs": ["nightly-28900000"]})
        if path.endswith("/apply"):
            if data.get("dry_run", True):
                return route.fulfill(json={"dry_run": True, "ok": True, "review_id": "00000000-0000-0000-0000-000000000011", "expires_at": "2099-01-01T00:00:00+00:00",
                                           "results": [{"kind": "Deployment", "name": "web", "namespace": "apps", "action": "update", "applied": False, "diff": "change /spec/replicas"}]})
            message = f"Kubernetes rejected the change (validation or admission): spec.ports[0].nodePort: {NODE_PORT}. Submitted values and raw messages are withheld."
            return route.fulfill(json={"dry_run": False, "ok": False, "review_id": "00000000-0000-0000-0000-000000000011", "results": [{
                "kind": "Deployment", "name": "web", "namespace": "apps", "action": "error", "applied": False, "error": message,
                "causes": [{"field": "spec.ports[0].nodePort", "reason": "FieldValueInvalid", "message": NODE_PORT}],
                "note": "Request rejected. Earlier successful objects remain applied."}]})
        raise AssertionError(f"unexpected write {request.method} {path}")


UIDS = {"web-1": "pod-uid", "web": "web-uid", "api": "api-uid", "nightly": "cron-uid"}


def open_detail(page, kind, name, tab=None):
    suffix = f"&detailTab={tab}" if tab else ""
    page.goto(f"{BASE}/workloads/{kind}?cluster={A}&resource={name}&resourceNamespace=apps&uid={UIDS[name]}{suffix}", wait_until="domcontentloaded")
    singular = {"pods": "Pod", "deployments": "Deployment", "cronjobs": "CronJob"}[kind]
    dialog = page.get_by_role("dialog", name=f"{singular} {name}", exact=True)
    expect(dialog).to_be_visible()
    return dialog


def check_logs(page, fixture):
    dialog = open_detail(page, "pods", "web-1", tab="logs")
    logs = dialog.get_by_label("Log output")
    expect(logs).to_contain_text("app line 2")
    assert fixture.logs[-1]["container"] == "app" and fixture.logs[-1]["tail"] == "500", fixture.logs[-1]
    dialog.get_by_label("previous instance").check()
    expect(logs).to_contain_text("previous crash: exit 1")
    assert fixture.logs[-1]["previous"] == "true"
    expect(dialog.get_by_role("button", name="Follow", exact=True)).to_be_disabled()  # a stopped instance cannot be followed
    dialog.get_by_label("previous instance").uncheck()
    # Container chooser: init and waiting containers are labeled; a waiting one reports why it has no log.
    dialog.get_by_role("combobox", name="Container").click()
    expect(page.get_by_role("option", name="setup (init) · Completed")).to_be_visible()
    page.get_by_role("option", name="sidecar · ContainerCreating").click()
    expect(dialog.get_by_role("status").filter(has_text="has not started yet (ContainerCreating)")).to_be_visible()
    expect(logs).not_to_contain_text("app line")
    dialog.get_by_role("combobox", name="Container").click()
    page.get_by_role("option", name="setup (init) · Completed").click()
    expect(logs).to_contain_text("The container has written no log output in this range.")
    assert fixture.logs[-1]["container"] == "setup"
    dialog.get_by_label("previous instance").check()
    expect(dialog.get_by_role("status").filter(has_text="has no previous instance")).to_be_visible()
    dialog.get_by_label("previous instance").uncheck()
    dialog.get_by_role("combobox", name="Container").click()
    page.get_by_role("option", name="app", exact=True).click()
    expect(logs).to_contain_text("app line 1")
    # Denied and truncated snapshots are explicit, never "no output".
    fixture.logs_mode = "denied"
    dialog.get_by_role("button", name="Refresh", exact=True).click()
    expect(dialog.get_by_role("status").filter(has_text="Kubernetes denied reading this container's log")).to_be_visible()
    expect(logs).not_to_contain_text("no log output")
    fixture.logs_mode = "truncated"
    dialog.get_by_role("button", name="Refresh", exact=True).click()
    expect(dialog.get_by_text("Only the most recent 2 MiB of this log were returned", exact=False)).to_be_visible()
    fixture.logs_mode = "normal"
    expect(dialog.get_by_text("may contain sensitive data; the platform does not filter them", exact=False)).to_be_visible()
    # Follow honors the chosen tail and timestamps, and reports why it ended.
    dialog.get_by_role("combobox", name="Lines").click()
    page.get_by_role("option", name="last 2000").click()
    dialog.get_by_label("timestamps").check()
    dialog.get_by_role("button", name="Follow", exact=True).click()
    expect(logs).to_contain_text("live line 2")
    expect(dialog.get_by_text("15-minute session limit", exact=False)).to_be_visible()
    assert fixture.streams[-1] == {"container": "app", "tail": "2000", "timestamps": "true", "uid": "pod-uid"}, fixture.streams[-1]
    expect(dialog.get_by_role("button", name="Follow", exact=True)).to_be_visible()  # no automatic reconnect
    assert len(fixture.streams) == 1
    # Changing tab closes a live stream (the browser cancels the upstream request).
    fixture.stream_mode = "hold"
    dialog.get_by_role("button", name="Follow", exact=True).click()
    expect(dialog.get_by_text("live", exact=True)).to_be_visible()
    deadline = time.time() + 10
    while not fixture.held_streams and time.time() < deadline:
        page.wait_for_timeout(100)
    assert fixture.held_streams, "follow request was not issued"
    with page.expect_event("requestfailed", predicate=lambda r: "/logs/stream" in r.url):
        dialog.get_by_role("tab", name="Overview", exact=True).click()
    fixture.stream_mode = "end"
    return dialog


def check_events(page, fixture):
    fixture.events_mode = "truncated"
    dialog = open_detail(page, "pods", "web-1", tab="events")
    expect(dialog.get_by_text("More events exist than were read; showing the 2 most recent.")).to_be_visible()
    events = dialog.get_by_role("list", name="Events")
    expect(events).to_contain_text("BackOff")
    expect(events).to_contain_text("5 times since")
    expect(events).to_contain_text("kubelet")
    pulled = events.get_by_role("listitem").filter(has_text="Pulled")
    expect(pulled).not_to_contain_text("times")  # no invented count
    for mode, text in (("denied", "Kubernetes denied reading this object's events."), ("failed", "Events could not be read right now.")):
        fixture.events_mode = mode
        dialog = open_detail(page, "pods", "web-1", tab="events")
        expect(dialog.get_by_role("status").filter(has_text=text)).to_be_visible()
        dialog.get_by_role("tab", name="Overview", exact=True).click()
        expect(dialog.get_by_text("restarts", exact=False).first).to_be_visible()  # object details stay readable
    fixture.events_mode = "truncated"


def check_terminal(page, context, fixture, role):
    sockets = []

    def handler(ws):
        query = {k: v[0] for k, v in parse_qs(urlsplit(ws.url).query).items()}
        sockets.append(query)
        if query.get("container") == "sidecar":
            ws.close(code=4409, reason="Container 'sidecar' is not running (ContainerCreating)")
            return

        def on_message(message):
            data = json.loads(message)
            if data.get("type") == "input" and "\r" in data.get("data", ""):
                ws.send(json.dumps({"type": "output", "data": "bin  etc  usr\r\n"}))
                ws.send(json.dumps({"type": "exit", "status": "Success", "message": ""}))
                ws.close(code=1000)

        ws.on_message(on_message)

    context.route_web_socket(re.compile(r".*/pods/apps/web-1/exec.*"), handler)
    dialog = open_detail(page, "pods", "web-1")
    if role == "viewer":
        expect(dialog.get_by_role("tab", name="Terminal", exact=True)).to_have_count(0)
        return
    dialog.get_by_role("tab", name="Terminal", exact=True).click()
    dialog.get_by_role("combobox", name="Shell container").click()
    expect(page.get_by_role("option")).to_have_count(2)  # init containers are not offered
    page.get_by_role("option", name="sidecar · ContainerCreating").click()
    expect(dialog.get_by_text("This container is ContainerCreating; the shell is refused until it runs.")).to_be_visible()
    dialog.get_by_role("button", name="Open shell", exact=True).click()
    expect(dialog.get_by_role("status").filter(has_text="Refused: Container 'sidecar' is not running")).to_be_visible()
    expect(dialog.get_by_text("refused", exact=True)).to_be_visible()
    assert sockets[-1] == {"container": "sidecar", "uid": "pod-uid"}, sockets
    dialog.get_by_role("combobox", name="Shell container").click()
    page.get_by_role("option", name="app", exact=True).click()
    dialog.get_by_role("button", name="Open shell", exact=True).click()
    expect(dialog.get_by_text("open", exact=True)).to_be_visible()
    dialog.locator(".xterm-helper-textarea").focus()
    page.keyboard.type("ls")
    page.keyboard.press("Enter")
    expect(dialog.get_by_role("status").filter(has_text="Session ended: Success.")).to_be_visible()
    expect(dialog.get_by_text("ended", exact=True)).to_be_visible()
    assert sockets[-1] == {"container": "app", "uid": "pod-uid"} and len(sockets) == 2  # no automatic reconnect
    page.wait_for_timeout(500)
    assert len(sockets) == 2


def check_actions(page, fixture, role):
    dialog = open_detail(page, "deployments", "api")
    expect(dialog.get_by_role("region", name="Autoscalers")).to_contain_text("api-keda (managed outside this platform) sets replicas between 2 and 6; now 3, wants 4")
    if role == "viewer":
        expect(dialog.get_by_role("button", name="Scale", exact=True)).to_have_count(0)
        return
    expect(dialog.get_by_role("button", name="Scale", exact=True)).to_be_disabled()
    expect(dialog.get_by_role("button", name="Autoscale", exact=True)).to_be_disabled()
    # An accepted scale is shown apart from the controller's observed progress.
    dialog = open_detail(page, "deployments", "web")
    expect(dialog.get_by_role("region", name="Autoscalers")).to_have_count(0)
    dialog.get_by_role("button", name="Scale", exact=True).click()
    scale = page.get_by_role("dialog", name="Scale web", exact=True)
    scale.get_by_label("Replicas", exact=True).fill("3")
    scale.get_by_role("button", name="Scale to 3", exact=True).click()
    notice = dialog.get_by_role("status").filter(has_text="Scale to 3: Kubernetes accepted the request (generation 6)")
    expect(notice).to_contain_text("Waiting for the controller to observe it; acceptance is not a completed rollout.")
    fixture.web["observed"] = 6
    dialog.get_by_role("button", name="Refresh resource details", exact=True).click()
    expect(notice).to_contain_text("The controller has observed it; rollout:")
    expect(notice).to_contain_text("All 2 replicas updated and available")
    # A stale target is refused with the server's reason; nothing is reported as done.
    dialog.get_by_role("button", name="Restart", exact=True).click()
    page.get_by_role("alertdialog", name="Restart web?", exact=True).get_by_role("button", name="Restart", exact=True).click()
    expect(page.get_by_text("Action target changed or was replaced; refresh its details before trying again")).to_be_visible()
    expect(page.get_by_role("alertdialog", name="Restart web?", exact=True)).to_have_count(0)  # a refused restart is not left open for a blind retry
    # A rejected apply names the field and the reason, never the submitted value.
    dialog.get_by_role("tab", name="YAML", exact=True).click()
    dialog.get_by_role("button", name="Dry run & diff", exact=True).click()
    MUTATIONS["confirm_apply"](dialog.page)
    expect(dialog.get_by_text(f"spec.ports[0].nodePort: {NODE_PORT}", exact=True)).to_be_visible()
    expect(dialog.get_by_text("Request rejected. Earlier successful objects remain applied.")).to_be_visible()
    # Run now: confirmed, and a retry after an uncertain outcome reuses the same run.
    dialog = open_detail(page, "cronjobs", "nightly")
    dialog.get_by_role("button", name="Run now", exact=True).click()
    confirm = page.get_by_role("alertdialog", name="Run nightly now?", exact=True)
    confirm.get_by_role("button", name="Run now", exact=True).click()
    expect(page.get_by_text("Action outcome is uncertain; inspect live state before retrying").first).to_be_visible()
    confirm.get_by_role("button", name="Retry this run", exact=True).click()
    expect(confirm).to_have_count(0)
    assert len(fixture.trigger_tokens) == 2 and fixture.trigger_tokens[0] == fixture.trigger_tokens[1], fixture.trigger_tokens
    expect(dialog.get_by_role("status").filter(has_text="no second run was started")).to_be_visible()
    dialog.get_by_role("button", name="Suspend", exact=True).click()
    suspend = page.get_by_role("alertdialog", name="Suspend nightly?", exact=True)
    suspend.get_by_role("button", name="Cancel", exact=True).click()
    assert not any(path.endswith("/suspend") for _, path, _ in fixture.writes)  # cancel sends nothing
    dialog.get_by_role("button", name="Suspend", exact=True).click()
    suspend.get_by_role("button", name="Suspend", exact=True).click()
    expect(page.get_by_text("1 running Job(s) continue: nightly-28900000", exact=False)).to_be_visible()


def run(browser, role):
    expect.set_options(timeout=15000)
    context = browser.new_context(viewport={"width": 1280, "height": 960})
    fixture = Fixtures(role)
    context.route("**/api/v1/**", fixture.route)
    context.add_init_script(f"localStorage.setItem('kplatform.selectedCluster', '{A}')")
    page = context.new_page()
    page.set_default_navigation_timeout(60000)
    try:
        check_logs(page, fixture)
        check_events(page, fixture)
        check_terminal(page, context, fixture, role)
        check_actions(page, fixture, role)
        if role == "viewer":
            assert not fixture.writes and not fixture.mutations, (fixture.writes, fixture.mutations)
        shared = ("container-exact logs/previous/not-started/denied/truncated, bounded follow with tail/timestamps and tab-close, "
                  "UID events with denied/failed/truncated states")
        if role == "viewer":
            print(f"PASS viewer: {shared}, no terminal tab, autoscaler shown without Scale; zero writes", flush=True)
        else:
            print(f"PASS {role}: {shared}, terminal container/refusal/exit, autoscaler conflict, accepted-vs-observed actions, "
                  "stale refusal, rejection field+reason, confirmed Run now retry without a second run", flush=True)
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

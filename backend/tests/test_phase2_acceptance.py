"""Phase 2 acceptance boundaries for every workload and explorer route, through real authorization.

Authentication (signed OIDC access tokens), memberships, organization/project scope and the API
policies are real and run against the isolated PostgreSQL test database. Only the identity
provider's HTTP and the Kubernetes transport are fixtures. The route table below must equal the
routes the application serves, so a new Phase 2 route cannot be added without these checks.
"""

import ast
import re
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.routing import APIWebSocketRoute

from app.api.routes.workloads import router as workloads_router
from app.api.routes.workloads import terminal_router
from app.db.session import get_session_factory
from app.modules.organizations.models import Organization, OrganizationMembership, Project
from tests.fake_kube import kubeconfig_text
from tests.test_identity import identity  # noqa: F401
from tests.test_workload_operations import parse_sse, terminal_close
from tests.test_workloads import store  # noqa: F401

API = "/api/v1"
TARGET = {"uid": "uid-1", "resource_version": "1"}
EXPLORER = {"group": "apps", "version": "v1", "resource": "deployments"}
OBJECT = {**EXPLORER, "namespace": "apps", "name": "web"}
MANIFEST = "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: acceptance\n"

# (method, path below /clusters/{cluster_id}, query, body, viewer may call it)
ROUTES: list[tuple[str, str, dict[str, Any], dict[str, Any] | None, bool]] = [
    ("GET", "/resources/{kind}", {}, None, True),
    ("GET", "/resources/{kind}/{namespace}/{name}", {}, None, True),
    (
        "DELETE",
        "/resources/{kind}/{namespace}/{name}",
        {"confirm": "web", "expected_uid": "uid-1", "expected_resource_version": "1"},
        None,
        False,
    ),
    ("POST", "/resources/{kind}/{namespace}/{name}/scale", {}, {"replicas": 2, "expected_target": TARGET}, False),
    ("POST", "/resources/{kind}/{namespace}/{name}/restart", {}, {"expected_target": TARGET}, False),
    (
        "PUT",
        "/deployments/{namespace}/{name}/scaling-policy",
        {},
        {"expected_target": TARGET, "minimum": 1, "maximum": 3, "metric": "cpu", "target_utilization": 70},
        False,
    ),
    (
        "DELETE",
        "/deployments/{namespace}/{name}/scaling-policy",
        {},
        {"expected_target": TARGET, "related_target": TARGET, "confirm": "web"},
        False,
    ),
    ("POST", "/deployments/{namespace}/{name}/rollback", {}, {"revision": 1, "expected_target": TARGET}, False),
    ("POST", "/cronjobs/{namespace}/{name}/trigger", {}, {"expected_target": TARGET, "run_token": "abcd1234"}, False),
    ("POST", "/cronjobs/{namespace}/{name}/suspend", {}, {"suspend": True, "expected_target": TARGET}, False),
    ("POST", "/apply", {}, {"manifest": MANIFEST, "namespace": "apps", "dry_run": True}, False),
    ("POST", "/secrets/{namespace}/{name}/reveal", {}, None, False),
    ("GET", "/pods/{namespace}/{name}/logs", {"container": "app"}, None, True),
    ("GET", "/pods/{namespace}/{name}/logs/stream", {"container": "app"}, None, True),
    ("GET", "/pods", {}, None, True),
    ("GET", "/events", {}, None, True),
    ("GET", "/namespaces", {}, None, True),
    ("GET", "/explorer/catalog", {}, None, True),
    ("GET", "/explorer/resources", EXPLORER, None, True),
    ("GET", "/explorer/resource", {**EXPLORER, "namespace": "apps", "name": "web"}, None, True),
    ("POST", "/explorer/reveal", {}, OBJECT, False),
    ("POST", "/explorer/schema", {}, EXPLORER, False),  # schemas may carry values: secrets.reveal
    ("POST", "/explorer/reviews", {}, {**OBJECT, "action": "delete"}, False),
    ("POST", "/explorer/execute", {}, {"review_id": str(uuid.uuid4()), "confirm": "web"}, False),
]
SHARED_READS = {"/pods", "/events", "/namespaces"}  # Phase 1 read paths the workspaces depend on
STREAM = "/pods/{namespace}/{name}/logs/stream"
EXEC = "/pods/{namespace}/{name}/exec"


def url(cluster_id: str, path: str) -> str:
    filled = path.format(kind="deployments", namespace="apps", name="web")
    if path.startswith("/secrets"):
        filled = path.format(namespace="apps", name="web")
    return f"{API}/clusters/{cluster_id}{filled}"


def call(client, cluster_id: str, route, headers: dict[str, str]) -> tuple[int, str]:
    method, path, query, body, _ = route
    if path == STREAM:
        with client.stream("GET", url(cluster_id, path), params=query, headers=headers) as response:
            text = "".join(response.iter_text())
        events = parse_sse(text) if response.status_code == 200 else []
        if events and events[0][0] == "error":  # stream refusals arrive as events, then end
            return int({"not_found": 404, "denied": 403}.get(events[0][1].get("log_state"), 500)), text
        return response.status_code, text
    response = client.request(method, url(cluster_id, path), params=query, json=body, headers=headers)
    return response.status_code, response.text


def register(identity, name: str, headers: dict[str, str]) -> str:
    response = identity.client.post(
        API + "/clusters/import", headers=headers, json={"name": name, "kubeconfig": kubeconfig_text()}
    )
    assert response.status_code == 202, response.text
    return response.json()["cluster_id"]


def test_route_table_equals_the_served_phase2_routes(identity):
    served = set()
    for path, operations in identity.client.app.openapi()["paths"].items():
        relative = path.removeprefix(API + "/clusters/{cluster_id}")
        for method, operation in operations.items():
            phase2 = operation.get("tags", [""])[0] in {"workloads", "explorer"} or relative in SHARED_READS
            if relative != path and phase2:
                served.add((method.upper(), relative))
    assert served == {(method, path) for method, path, *_ in ROUTES}
    # The only Phase 2 socket is the pod terminal, mounted on its own router (it authenticates after accept).
    assert [route.path for route in terminal_router.routes] == ["/clusters/{cluster_id}" + EXEC]
    assert not [route for route in workloads_router.routes if isinstance(route, APIWebSocketRoute)]


def test_other_projects_and_organizations_withhold_every_route_before_transport(identity, store):
    headers = {**identity.bearer(), "X-Organization-ID": str(identity.organization_id)}
    with get_session_factory()() as db:
        foreign = Organization(name="Phase 2 peer", slug="phase2-peer")
        peer_project = Project(organization_id=identity.organization_id, name="Phase 2 peer", slug="phase2-peer")
        db.add_all([foreign, peer_project])
        db.flush()
        db.add(OrganizationMembership(organization_id=foreign.id, user_id=identity.user_id, role="operator"))
        db.commit()
        foreign_id, peer_id = foreign.id, peer_project.id
    first = {**headers, "X-Project-ID": str(identity.project_id)}
    peer = {**headers, "X-Project-ID": str(peer_id)}
    other = {**headers, "X-Organization-ID": str(foreign_id)}
    # The same name in two organizations: identity is the registration, never its name.
    clusters = {
        "first": (register(identity, "phase2-shared", first), first),
        "peer": (register(identity, "phase2-peer", peer), peer),  # credential names are unique per organization
        "other": (register(identity, "phase2-shared", other), other),
    }
    for label, (_, context) in clusters.items():
        for hidden_label, (hidden, _) in clusters.items():
            if hidden_label == label:
                continue
            store.requests.clear()
            for route in ROUTES:
                status, text = call(identity.client, hidden, route, context)
                assert status == 404, f"{label} reached {hidden_label} via {route[0]} {route[1]}: {status} {text[:200]}"
            code, _ = terminal_close(identity.client, url(hidden, EXEC) + "?container=app", headers=context)
            assert code == 4404, f"{label} reached {hidden_label}'s terminal: {code}"
            assert store.requests == [], f"{label} reached the Kubernetes transport of {hidden_label}"


@pytest.mark.parametrize("role", ["viewer", "operator", "platform-admin"])
def test_roles_reach_reads_and_only_writers_reach_writes_reveal_and_exec(identity, store, role):
    headers = identity.bearer()
    cluster = register(identity, "phase2-roles", headers)
    identity.role(role)
    for route in ROUTES:
        method, path, _, _, viewer_allowed = route
        store.requests.clear()
        status, text = call(identity.client, cluster, route, headers)
        # Every body is valid, so authorization (not validation) decides: 401/403/422 never hide a pass.
        if role == "viewer" and not viewer_allowed:
            assert status == 403, f"viewer {method} {path}: {status} {text[:200]}"
            assert store.requests == [], f"viewer {method} {path} reached Kubernetes: {store.requests}"
        else:
            assert status not in (401, 403, 422), f"{role} {method} {path}: {status} {text[:200]}"
    store.requests.clear()
    code, reason = terminal_close(identity.client, url(cluster, EXEC) + "?container=app", headers=headers)
    if role == "viewer":
        assert code == 4403 and store.requests == [], (code, reason)
    else:
        assert code not in (4401, 4403), (code, reason)  # the fixture Pod is absent, so 4404 is expected


REPO = Path(__file__).resolve().parents[2]
MAP = REPO / "documentation/phase-2-automated-acceptance.md"
CHECKLIST = REPO / "documentation/phase-2-acceptance-checklist.md"
NOT_AUTOMATED = {"14c", "14d"}  # Step 13 live gate and Step 14 closure review


def defined_tests(path: Path) -> set[str]:
    """`test` and `Class::test` names defined in a pytest file."""
    names: set[str] = set()
    for node in ast.parse(path.read_text()).body:
        if isinstance(node, ast.FunctionDef):
            names.add(node.name)
        elif isinstance(node, ast.ClassDef):
            names.update(f"{node.name}::{item.name}" for item in node.body if isinstance(item, ast.FunctionDef))
    return names


def test_acceptance_map_names_existing_tests():
    if not MAP.exists() or not (REPO / "frontend/tests").is_dir():
        pytest.skip("needs the repository checkout (documentation and frontend tests)")
    criteria = re.findall(r"^- \[[ x]\] \*\*(\d\d[a-h]):\*\*", CHECKLIST.read_text(), re.M)
    assert len(criteria) == 56 and len(set(criteria)) == 56
    rows = re.findall(r"^\| (\d\d[a-h]) \|(.*)$", MAP.read_text(), re.M)
    assert [criterion for criterion, _ in rows] == criteria, "map rows must list every criterion once, in order"
    unresolved = []
    for criterion, cells in rows:
        references = 0
        for ref in re.findall(r"`([^`]+)`", cells):
            if match := re.fullmatch(r"(test_\w+\.py)::(.+)", ref):
                path = REPO / "backend/tests" / match[1]
                found = path.exists() and match[2] in defined_tests(path)
            elif match := re.fullmatch(r"(check-[\w-]+\.py)::(\w+)", ref):
                path = REPO / "scripts" / match[1]
                found = path.exists() and re.search(rf"^def {match[2]}\(", path.read_text(), re.M) is not None
            elif match := re.fullmatch(r'([\w-]+\.test\.ts) \u203a "(.+)"', ref):
                path = REPO / "frontend/tests" / match[1]
                found = path.exists() and f'it("{match[2]}"' in path.read_text()
            else:
                continue  # prose in code formatting, not a reference
            references += 1
            if not found:
                unresolved.append(f"{criterion}: {ref}")
        if criterion not in NOT_AUTOMATED:
            assert references, f"{criterion} names no automated test"
    assert not unresolved, "\n".join(unresolved)

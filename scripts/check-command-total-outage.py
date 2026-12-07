"""Observe real ten-minute Command Center backstops during total local manager loss.

The Fedora API stays up. Only the isolated local API/worker/beat are stopped;
Redis/PostgreSQL/Keycloak and the UI stay running. Tokens remain in memory only.
A token-free control pod separates activeDeadlineSeconds from runtime sleep exit.
Run from the repo after sourcing scripts/dev-env.sh; never on a shared manager.
"""

from __future__ import annotations

import argparse
import base64
import copy
import json
import os
import runpy
import subprocess
import sys
import time
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from app.core.config import get_settings
from app.core.secrets import get_secret_store
from app.db import models  # noqa: F401
from app.db.session import get_session_factory
from app.modules.cluster_lifecycle.models import Cluster, ClusterOrigin
from app.modules.command_center import sessions
from app.modules.command_center.session_models import CommandSession
from app.modules.kubernetes import client as kc
from app.modules.kubernetes.service import connection_target
from app.modules.observability.models import ObservabilitySchedule
from app.orchestration.models import ACTIVE_STATUSES, Operation
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import func, select
from sqlalchemy.engine import make_url


def stamp():
    return datetime.now(UTC).isoformat()


def terminal(pod):
    return pod.get("status", {}).get("phase") in {"Failed", "Succeeded"}


def pod_summary(pod):
    status = pod.get("status", {})
    return {
        "uid": pod["metadata"]["uid"],
        "phase": status.get("phase"),
        "reason": status.get("reason"),
        "start_time": status.get("startTime"),
        "deadline_seconds": pod["spec"].get("activeDeadlineSeconds"),
        "containers": [
            {
                key: c.get("state", {}).get("terminated", {}).get(key)
                for key in ("reason", "exitCode", "finishedAt")
            }
            for c in status.get("containerStatuses", [])
        ],
    }


def review_token(api, token):
    # Never persist or print token/request/response bodies or arbitrary server errors.
    status, raw = api.request(
        "POST",
        "/apis/authentication.k8s.io/v1/tokenreviews",
        body=json.dumps(
            {
                "apiVersion": "authentication.k8s.io/v1",
                "kind": "TokenReview",
                "spec": {"token": token},
            }
        ).encode(),
    )
    assert status == 201, "TokenReview request failed"
    result = json.loads(raw).get("status", {})
    error = result.get("error", "").lower()
    category = (
        "expired"
        if "expired" in error
        else "bound_object_invalid"
        if "invalidated" in error or "deleted" in error
        else "other"
        if error
        else None
    )
    return {
        "authenticated": result.get("authenticated", False),
        "error_category": category,
    }


def access_status(client):
    try:
        return client.request("GET", "/api/v1/nodes")[0]
    except kc.ClusterAuthError:
        return 401


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cluster", required=True)
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--allow-local-test-disruptions", action="store_true")
    args = parser.parse_args()
    assert args.preflight_only or args.allow_local_test_disruptions, (
        "Explicit isolated local outage acknowledgement required"
    )
    os.umask(0o077)
    root = Path(__file__).resolve().parents[1]
    os.chdir(root / "backend")
    settings = get_settings()
    database = make_url(settings.database_url)
    broker = urlsplit(settings.redis_url)
    assert database.host in {"localhost", "127.0.0.1"} and database.port == 55432
    assert broker.hostname in {"localhost", "127.0.0.1"} and broker.port == 56379
    assert (
        subprocess.check_output(
            [
                "docker",
                "inspect",
                "--format",
                '{{index .Config.Labels "com.docker.compose.project"}}',
                "kplatform-test-redis-1",
            ],
            text=True,
        ).strip()
        == "kplatform-test"
    ), "Redis must belong to the isolated test Compose project"
    assert sessions.LIFETIME == 600, "Do not shorten normal lifetime for this drill"
    old = runpy.run_path(str(root / "scripts/check-command-recovery.py"))
    processes = old["LocalProcesses"](root)
    until = old["until"]
    private = root / ".tools/command-total-outage"
    private.mkdir(mode=0o700, exist_ok=True)
    assert args.preflight_only or not (private / "state.json").exists(), (
        "Inspect an existing drill journal before rerunning"
    )
    report = {
        "cluster": args.cluster,
        "profile": "admin",
        "started_at": stamp(),
        "passed": False,
        "samples": [],
    }

    def save():
        temporary = private / "state.tmp"
        temporary.write_text(json.dumps(report, indent=2) + "\n")
        temporary.replace(private / "state.json")

    with get_session_factory()() as db:
        assert not db.scalar(
            select(CommandSession.id).where(CommandSession.status != "closed").limit(1)
        )
        assert not db.scalar(
            select(Operation.id).where(Operation.status.in_(ACTIVE_STATUSES)).limit(1)
        )
        assert not db.scalar(
            select(ObservabilitySchedule.id)
            .where(ObservabilitySchedule.enabled.is_(True))
            .limit(1)
        ), "Leave backup schedules paused"
        source = db.scalars(select(Cluster).where(Cluster.name == args.cluster)).one()
        target = connection_target(db, get_secret_store(), source)
        api = kc.KubeClient(target)
        nodes = kc.get_json(api, "/api/v1/nodes")["items"]
        assert len(nodes) == 2 and all(
            any(
                c["type"] == "Ready" and c["status"] == "True"
                for c in n["status"]["conditions"]
            )
            for n in nodes
        )
        if args.preflight_only:
            api.close()
            print(
                "Read-only total-outage preflight passed: isolated roles, idle sessions/operations, paused backups, two Ready nodes."
            )
            return
        fixture = Cluster(
            organization_id=source.organization_id,
            project_id=source.project_id,
            name="command-total-outage-" + uuid.uuid4().hex[:10],
            distribution=source.distribution,
            origin=ClusterOrigin.IMPORTED,
            lifecycle_state=source.lifecycle_state,
            kubernetes_version=source.kubernetes_version,
            access_credential_id=source.access_credential_id,
            api_server_override=source.api_server_override,
            tls_server_name=source.tls_server_name,
            spec={},
            status_detail={},
        )
        db.add(fixture)
        db.commit()
        cid, name = fixture.id, fixture.name
    report.update(fixture_cluster_id=str(cid), original_processes=processes.pids.copy())
    save()
    harness = runpy.run_path(str(root / "scripts/check-oidc.py"))
    path = harness["API"] + f"/clusters/{cid}/command-sessions"
    sid = None
    delegated = None
    runtime_ns = None
    original_session = None

    def record():
        with get_session_factory()() as db:
            row = db.get(CommandSession, sid)
            return row.status if row else None

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                ctx, page, _ = harness["login"](
                    browser,
                    "platform-admin",
                    os.environ["KPLATFORM_TEST_USER_PASSWORD"],
                )
                response = ctx.request.post(
                    path,
                    headers=harness["mutation_headers"](ctx),
                    data={"confirm": name, "acknowledge_cluster_admin": True},
                )
                assert response.status == 202, "Session creation failed"
                sid = uuid.UUID(response.json()["id"])
                report["session_id"] = str(sid)
                save()
                until(lambda: record() == "ready", 150)
                with get_session_factory()() as db:
                    original_session = db.get(CommandSession, sid)
                    runtime_ns = sessions.namespace(original_session)
                    expires_at = original_session.specification["token_expires_at"]
                    report["lease_expires_at"] = original_session.expires_at.isoformat()
                prefix = "/api/v1/namespaces/" + runtime_ns
                namespace = kc.get_json(api, "/api/v1/namespaces/" + runtime_ns)
                binding_path = (
                    "/apis/rbac.authorization.k8s.io/v1/clusterrolebindings/"
                    + runtime_ns
                )
                binding = kc.get_json(api, binding_path)
                pod = kc.get_json(api, prefix + "/pods/runtime")
                assert pod["spec"]["activeDeadlineSeconds"] == 600
                secret = kc.get_json(api, prefix + "/secrets/credentials")
                token = yaml.safe_load(base64.b64decode(secret["data"]["kubeconfig"]))[
                    "users"
                ][0]["user"]["token"]
                del secret
                claims = json.loads(
                    base64.urlsafe_b64decode(token.split(".")[1] + "==")
                )
                assert claims["exp"] - claims["iat"] == 600
                expected_expiry = datetime.fromisoformat(expires_at).timestamp()
                assert abs(expected_expiry - claims["exp"]) < 2
                delegated = kc.KubeClient(
                    replace(
                        target,
                        kubeconfig=replace(
                            target.kubeconfig,
                            token=token,
                            client_cert_pem=None,
                            client_key_pem=None,
                        ),
                        token_provider=None,
                    )
                )
                assert access_status(delegated) == 200
                assert review_token(api, token)["authenticated"]
                report.update(
                    namespace=runtime_ns,
                    namespace_uid=namespace["metadata"]["uid"],
                    binding_uid=binding["metadata"]["uid"],
                    runtime_initial=pod_summary(pod),
                    token_issued_at=datetime.fromtimestamp(
                        claims["iat"], UTC
                    ).isoformat(),
                    token_expires_at=expires_at,
                    token_lifetime_seconds=600,
                )
                # Only this isolated token-free pod differs from the actual product runtime.
                control_spec = copy.deepcopy(pod["spec"])
                for key in ("nodeName", "volumes", "hostAliases", "imagePullSecrets"):
                    control_spec.pop(key, None)
                control_spec["serviceAccountName"] = "default"
                control_spec["automountServiceAccountToken"] = False
                container = control_spec["containers"][0]
                container.pop("volumeMounts", None)
                container["command"] = ["/bin/sh", "-c", "sleep 1200"]
                control = sessions.request(
                    api,
                    "POST",
                    prefix + "/pods",
                    body={
                        "apiVersion": "v1",
                        "kind": "Pod",
                        "metadata": {
                            "name": "deadline-control",
                            "labels": {"kplatform.io/outage-drill": str(sid)},
                        },
                        "spec": control_spec,
                    },
                )
                report["control_uid"] = control["metadata"]["uid"]
                save()
                until(
                    lambda: (
                        kc.get_json(api, prefix + "/pods/deadline-control")
                        .get("status", {})
                        .get("phase")
                        == "Running"
                    ),
                    90,
                )
                page.evaluate(
                    '(id)=>localStorage.setItem("kplatform.selectedCluster",id)',
                    str(cid),
                )
                page.goto(harness["BASE"] + "/ops/command-center")
                page.get_by_role(
                    "button", name="Open interactive terminal", exact=True
                ).click()
                expect(
                    page.get_by_text("Interactive session: open", exact=True)
                ).to_be_visible(timeout=30000)
                until(lambda: record() == "active")
                report["browser_attached"] = True
                save()
                # Stop cleanup consumers before the API so browser disconnect cannot race cleanup.
                for role in ("worker", "beat", "api"):
                    processes.stop(role)
                    report["stopped_processes"] = sorted(processes.stopped)
                    save()
                report["outage_started_at"] = stamp()
                assert not processes.healthy("/api/v1/health/live")
                assert access_status(delegated) == 200
                save()
                print(
                    "All three management roles are down; live delegated access initially works. Waiting for real ten-minute bounds.",
                    flush=True,
                )
                end = time.monotonic() + 780
                last_message = -100.0
                first_expired = None
                first_terminal = None
                first_control = None
                while time.monotonic() < end:
                    runtime = kc.get_json(api, prefix + "/pods/runtime")
                    control = kc.get_json(api, prefix + "/pods/deadline-control")
                    assert runtime["metadata"]["uid"] == pod["metadata"]["uid"]
                    assert control["metadata"]["uid"] == report["control_uid"]
                    grant = kc.get_json(api, binding_path)
                    assert (
                        grant["metadata"]["uid"] == binding["metadata"]["uid"]
                        and grant["subjects"] == binding["subjects"]
                    )
                    assert (
                        kc.get_json(api, "/api/v1/namespaces/" + runtime_ns)[
                            "metadata"
                        ]["uid"]
                        == namespace["metadata"]["uid"]
                    )
                    assert not processes.healthy("/api/v1/health/live")
                    assert all(
                        role in processes.stopped for role in ("api", "worker", "beat")
                    )
                    for role, pid in report["original_processes"].items():
                        try:
                            os.kill(pid, 0)
                        except ProcessLookupError:
                            continue
                        raise AssertionError(
                            "An original manager process unexpectedly exists: " + role
                        )
                    token_state = review_token(api, token)
                    status = access_status(delegated)
                    sample = {
                        "at": stamp(),
                        "token": token_state,
                        "delegated_http_status": status,
                        "runtime": pod_summary(runtime),
                        "control": pod_summary(control),
                        "grant_unchanged": True,
                    }
                    report["samples"].append(sample)
                    if terminal(runtime) and first_terminal is None:
                        first_terminal = sample["at"]
                    if terminal(control) and first_control is None:
                        first_control = sample["at"]
                    if (
                        not token_state["authenticated"]
                        and status == 401
                        and first_expired is None
                    ):
                        first_expired = {
                            "at": sample["at"],
                            "seconds_after_claim_expiry": round(
                                time.time() - expected_expiry, 3
                            ),
                            "reason": token_state["error_category"],
                        }
                    report.update(
                        first_runtime_terminal_at=first_terminal,
                        first_control_terminal_at=first_control,
                        first_token_denial=first_expired,
                    )
                    save()
                    if first_expired and first_terminal and first_control:
                        assert token_state["error_category"] == "expired", (
                            "Cannot independently attribute token denial to expiration"
                        )
                        assert (
                            control.get("status", {}).get("reason")
                            == "DeadlineExceeded"
                        ), "Control did not prove kubelet deadline enforcement"
                        report.update(
                            outage_verified=True,
                            runtime_final=pod_summary(runtime),
                            control_final=pod_summary(control),
                            outage_ended_at=stamp(),
                        )
                        save()
                        print(
                            "Actual token expiration and 600-second kubelet deadline verified with unchanged grant and all managers still down.",
                            flush=True,
                        )
                        break
                    if time.monotonic() - last_message >= 45:
                        print(
                            "Outage observation: runtime="
                            + str(runtime.get("status", {}).get("phase"))
                            + ", control="
                            + str(control.get("status", {}).get("phase"))
                            + ", credential="
                            + (
                                "accepted" if token_state["authenticated"] else "denied"
                            ),
                            flush=True,
                        )
                        last_message = time.monotonic()
                    # Short waits keep the driver interruptible; credential sampling is denser near expiry.
                    time.sleep(3 if time.time() >= expected_expiry - 25 else 10)
                else:
                    raise AssertionError(
                        "Ten-minute backstops were not all observed within the bounded outage window"
                    )
            finally:
                browser.close()
    finally:
        processes.restore()
        # Preserve the native-service PID convention used by subsequent tasks.
        pids = {
            "api": processes.pids["api"],
            "worker": processes.pids["worker"],
            "scheduler": processes.pids["beat"],
        }
        (root / ".tools/notifications-validation/local-pids.json").write_text(
            json.dumps(pids)
        )
        report["restored_processes"] = pids
        save()
        if sid is not None:
            # Observe real scheduler cleanup before a fallback cleanup request.
            cleanup_automatic = False
            try:
                until(lambda: record() == "closed", 100)
                cleanup_automatic = True
            finally:
                if record() != "closed":
                    sessions.mark_closing(sid, "total_outage_drill_finally")
                    until(lambda: sessions.cleanup(sid), 120)
            report["automatic_scheduler_cleanup"] = cleanup_automatic
            if runtime_ns:
                assert api.request("GET", "/api/v1/namespaces/" + runtime_ns)[0] == 404
                assert (
                    api.request(
                        "GET",
                        "/apis/rbac.authorization.k8s.io/v1/clusterrolebindings/"
                        + runtime_ns,
                    )[0]
                    == 404
                )
            if delegated:
                assert access_status(delegated) == 401
                delegated.close()
            report["owned_namespace_and_grant_absent"] = True
            save()
        with get_session_factory()() as db:
            fixture = db.get(Cluster, cid)
            if fixture:
                assert not db.scalar(
                    select(CommandSession.id).where(
                        CommandSession.cluster_id == cid,
                        CommandSession.status != "closed",
                    )
                )
                db.delete(fixture)
                db.commit()
        assert processes.healthy("/api/v1/health/ready")
        final_nodes = kc.get_json(api, "/api/v1/nodes")["items"]
        assert len(final_nodes) == 2 and all(
            any(
                c["type"] == "Ready" and c["status"] == "True"
                for c in n["status"]["conditions"]
            )
            for n in final_nodes
        )
        pods = kc.get_json(api, "/api/v1/pods")["items"]
        active = [
            p
            for p in pods
            if p.get("status", {}).get("phase") not in {"Succeeded", "Failed"}
        ]
        assert len(active) == 17 and all(
            any(
                c["type"] == "Ready" and c["status"] == "True"
                for c in p["status"].get("conditions", [])
            )
            for p in active
        )
        with get_session_factory()() as db:
            assert (
                db.scalar(
                    select(func.count())
                    .select_from(CommandSession)
                    .where(CommandSession.status != "closed")
                )
                == 0
            )
            assert not db.scalar(
                select(ObservabilitySchedule.id)
                .where(ObservabilitySchedule.enabled.is_(True))
                .limit(1)
            )
        api.close()
        report.update(
            final_nodes_ready=2, final_healthy_active_pods=17, finished_at=stamp()
        )
        save()
    assert report["outage_verified"] and report["automatic_scheduler_cleanup"]
    report["passed"] = True
    save()
    print(
        "PASS: full real-time outage backstops, automatic recovery cleanup, healthy manager and original Fedora workload state.",
        flush=True,
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001 -- never expose credential-bearing request exceptions
        # Browser/request exceptions can contain credential-bearing request dumps.
        print(
            "Drill stopped: "
            + type(error).__name__
            + "; private request diagnostics withheld.",
            flush=True,
        )
        if isinstance(error, AssertionError):
            print(str(error), flush=True)
        sys.exit(1)

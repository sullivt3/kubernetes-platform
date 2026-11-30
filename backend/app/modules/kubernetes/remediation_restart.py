"""Opt-in, human-approved stateless Deployment restart with durable bounded attempts."""

from __future__ import annotations

import json
import time
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text

from app.core.errors import InvalidStateError
from app.core.secrets import SealedSecret
from app.modules.cluster_lifecycle.models import Cluster
from app.modules.custom_workflows import rollout
from app.modules.custom_workflows import service as mutations
from app.modules.custom_workflows.inputs import Step
from app.modules.kubernetes import client as kc
from app.modules.kubernetes import remediation as r
from app.modules.kubernetes.remediation_models import DeploymentRestartRequest as Request
from app.modules.kubernetes.reviewed_operations import safe_step
from app.modules.kubernetes.service import api_for
from app.modules.organizations.identity import resolve_principal
from app.modules.organizations.models import User
from app.modules.organizations.policy import require
from app.modules.workloads.summaries import deployment_rollout
from app.orchestration.models import Operation
from app.orchestration.workflow import OperationTarget, StepDefinition, WorkflowDefinition, workflow_registry

WORKFLOW = "cluster.remediation.restart_deployment"
OPEN = {"observing", "pending", "approved", "running"}


def items(api, path):
    values, truncated = kc.list_items(api, path, max_items=1000)
    if truncated:
        raise InvalidStateError("Incomplete inventory; restart eligibility cannot be established")
    return values


def matches(selector, labels):
    """Conservatively reject ambiguous selectors, including future rollout hash labels."""
    if selector is None:
        return False
    if not isinstance(selector, dict) or set(selector) - {"matchLabels", "matchExpressions"}:
        return True
    expressions = selector.get("matchExpressions") or []
    if "pod-template-hash" in (selector.get("matchLabels") or {}) or any(
        e.get("key") == "pod-template-hash" for e in expressions
    ):
        return True
    if any(labels.get(k) != v for k, v in (selector.get("matchLabels") or {}).items()):
        return False
    for expression in expressions:
        key, op, values = expression.get("key"), expression.get("operator"), expression.get("values", [])
        if op == "In" and labels.get(key) not in values:
            return False
        if op == "NotIn" and labels.get(key) in values:
            return False
        if op == "Exists" and key not in labels:
            return False
        if op == "DoesNotExist" and key in labels:
            return False
        if op not in {"In", "NotIn", "Exists", "DoesNotExist"}:
            return True
    return True


def ready(pod):
    return not pod["metadata"].get("deletionTimestamp") and any(
        c.get("type") == "Ready" and c.get("status") == "True" for c in pod.get("status", {}).get("conditions", [])
    )


def healthy_cluster(api):
    status, _ = api.request("GET", "/readyz")
    nodes = items(api, "/api/v1/nodes")
    if status != 200 or not nodes or not all(ready(node) for node in nodes):
        raise InvalidStateError("Cluster API and all nodes must be Ready")


def snapshot(api, deployment, policy):
    """Pin a stable owner chain and every affected pod; never persist raw pod specs."""
    # Typed list items omit TypeMeta on real Kubernetes; bind the same content as an item GET.
    deployment = {"apiVersion": "apps/v1", "kind": "Deployment", **deployment}
    meta, spec, status = deployment["metadata"], deployment["spec"], deployment.get("status", {})
    namespace, uid = meta["namespace"], meta["uid"]
    strategy = spec.get("strategy", {})
    rolling = strategy.get("rollingUpdate", {})
    surge = rolling.get("maxSurge", "25%")
    surge_ok = (type(surge) is int and surge > 0) or (
        isinstance(surge, str) and surge.endswith("%") and surge[:-1].isdecimal() and 0 < int(surge[:-1]) <= 100
    )
    desired = spec.get("replicas", 1)
    if (
        namespace not in policy.namespaces
        or namespace.startswith("kube-")
        or namespace == "kplatform-monitoring"
        or meta.get("deletionTimestamp")
        or spec.get("paused")
        or desired < 2
        or strategy.get("type", "RollingUpdate") != "RollingUpdate"
        or rolling.get("maxUnavailable") not in (0, "0%")
        or not surge_ok
        or status.get("observedGeneration", 0) < meta["generation"]
        or status.get("updatedReplicas", 0) != desired
        or status.get("replicas", 0) != desired
    ):
        raise InvalidStateError(
            "Restart requires a stable two-replica RollingUpdate with zero unavailable and positive surge"
        )
    sets = [
        rs
        for rs in items(api, f"/apis/apps/v1/namespaces/{namespace}/replicasets")
        if rollout.owned(rs, deployment) and rs.get("spec", {}).get("replicas", 0) > 0
    ]
    if (
        len(sets) != 1
        or sets[0]["spec"].get("replicas") != desired
        or rollout.template_hash(sets[0]) != rollout.template_hash(deployment)
    ):
        raise InvalidStateError("An existing rollout or changed owner chain prevents restart")
    rs = sets[0]
    pods = [
        pod
        for pod in items(api, f"/api/v1/namespaces/{namespace}/pods")
        if any(
            owner.get("controller") and owner.get("uid") == rs["metadata"]["uid"]
            for owner in pod["metadata"].get("ownerReferences", [])
        )
    ]
    if len(pods) != desired or not any(ready(pod) and not r.failing_reason(pod) for pod in pods):
        raise InvalidStateError("A healthy sibling and exactly the desired current pods are required")
    r.snapshot(api, {"metadata": pods[0]["metadata"], "spec": spec["template"]["spec"]})
    for pod in pods:
        if pod.get("spec", {}).get("ephemeralContainers"):
            raise InvalidStateError("Debug containers require manual investigation")
        owner = r.snapshot(api, pod)
        if owner["deployment_uid"] != uid or owner["replicaset_uid"] != rs["metadata"]["uid"]:
            raise InvalidStateError("Affected pod ownership changed")
    # Deployment rolling updates bypass eviction/PDB enforcement. Refuse matching PDBs.
    labels = [spec["template"].get("metadata", {}).get("labels", {})] + [p["metadata"].get("labels", {}) for p in pods]
    if any(
        matches(pdb.get("spec", {}).get("selector"), label)
        for pdb in items(api, f"/apis/policy/v1/namespaces/{namespace}/poddisruptionbudgets")
        for label in labels
    ):
        raise InvalidStateError(
            "Matching disruption budgets require manual rollout planning; this runbook refuses them"
        )
    failed = sorted(p["metadata"]["uid"] for p in pods if r.failing_reason(p))
    return {
        "deployment_uid": uid,
        "deployment_name": meta["name"],
        "before": rollout.fingerprint(deployment),
        "pod_uids": sorted(p["metadata"]["uid"] for p in pods),
        "failed_uids": failed,
        "replicas": desired,
        "healthy_replicas": sum(ready(p) and not r.failing_reason(p) for p in pods),
        "policy": r.digest(policy.model_dump()),
    }


def attempts(session, cluster_id, uid, exclude=None):
    return sum(
        row.id != exclude
        for row in session.scalars(
            select(Request).where(
                Request.cluster_id == cluster_id,
                Request.deployment_uid == uid,
                Request.approved_at > datetime.now(UTC) - timedelta(hours=24),
            )
        )
    )


def within_limits(session, cluster_id, uid, policy, exclude=None):
    if r.cooldown(session, cluster_id, uid, policy.cooldown_minutes, exclude=exclude):
        raise InvalidStateError("Deployment remediation cooldown is active")
    if attempts(session, cluster_id, uid, exclude) >= policy.restart_attempts_per_day:
        raise InvalidStateError("Deployment restart attempt budget exhausted; investigate manually")


def scan(factory, store, cluster_id):
    with factory() as lock:
        # Lock the cluster for proposal creation separately from the legacy pod scanner.
        if not lock.scalar(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": "restart:" + str(cluster_id)}
        ):
            return None
        with factory() as session:
            cluster = session.get(Cluster, cluster_id)
            if not cluster or cluster.lifecycle_state in r.INACTIVE:
                return None
            policy = r.RemediationPolicy.model_validate(cluster.remediation_policy or {})
            if not policy.enabled or not policy.restart_deployments:
                return None
            config = cluster.remediation_policy
            api = api_for(session, store, cluster)
        candidates = []
        try:
            healthy_cluster(api)
            for namespace in policy.namespaces:
                for deployment in items(api, f"/apis/apps/v1/namespaces/{namespace}/deployments"):
                    try:
                        observed = snapshot(api, deployment, policy)
                    except (InvalidStateError, kc.NotFoundInClusterError):
                        continue
                    if observed["failed_uids"]:
                        candidates.append((deployment, observed))
                    if len(candidates) > 50:
                        raise InvalidStateError("Too many restart candidates; narrow namespace scope")
        finally:
            api.close()
        now, blocked = datetime.now(UTC), 0
        with factory() as session:
            cluster = session.scalar(select(Cluster).where(Cluster.id == cluster_id).with_for_update())
            if not cluster or cluster.remediation_policy != config or cluster.lifecycle_state in r.INACTIVE:
                return None
            rows = list(
                session.scalars(
                    select(Request).where(Request.cluster_id == cluster_id).order_by(Request.created_at.desc())
                )
            )
            seen = set()
            for deployment, observed in candidates:
                uid = observed["deployment_uid"]
                seen.add(uid)
                row = next((row for row in rows if row.deployment_uid == uid), None)
                if row and row.status in {"approved", "running"}:
                    continue
                if row and row.status == "dismissed" and row.snapshot == observed:
                    continue
                if (
                    row
                    and row.status in {"observing", "pending"}
                    and (row.snapshot != observed or now - row.last_seen_at > timedelta(seconds=180))
                ):
                    row.status = "revoked"
                if not row or row.status not in {"observing", "pending"}:
                    try:
                        within_limits(session, cluster_id, uid, policy)
                    except InvalidStateError:
                        blocked += 1
                        continue
                    row = Request(
                        organization_id=cluster.organization_id,
                        project_id=cluster.project_id,
                        cluster_id=cluster_id,
                        namespace=deployment["metadata"]["namespace"],
                        deployment_name=deployment["metadata"]["name"],
                        deployment_uid=uid,
                        snapshot=observed,
                        first_seen_at=now,
                        last_seen_at=now,
                        status="observing",
                        progress={},
                    )
                    session.add(row)
                row.last_seen_at = now
                if row.status == "pending" and (row.expires_at is None or row.expires_at < now):
                    row.status = "expired"
                elif row.status == "observing" and now - row.first_seen_at >= timedelta(seconds=policy.grace_seconds):
                    row.status, row.expires_at = "pending", now + timedelta(minutes=15)
            for row in rows:
                if row.status in {"observing", "pending"} and row.deployment_uid not in seen:
                    row.status = "resolved"
            cluster.status_detail = {
                **(cluster.status_detail or {}),
                "remediation_restarts": {
                    "checked_at": now.isoformat(),
                    "status": "ok",
                    "candidates": len(candidates),
                    "blocked_by_limits": blocked,
                },
            }
            session.commit()
        return {"candidates": len(candidates), "blocked_by_limits": blocked}


def validate_policy(cluster, row):
    policy = r.RemediationPolicy.model_validate(cluster.remediation_policy or {})
    if (
        cluster.lifecycle_state in r.INACTIVE
        or not policy.enabled
        or not policy.restart_deployments
        or row.namespace not in policy.namespaces
        or row.snapshot["policy"] != r.digest(policy.model_dump())
        or row.status in {"revoked", "dismissed", "resolved", "expired"}
    ):
        raise InvalidStateError("Restart authority was revoked or the remediation policy changed")
    return policy


def prepare(service, principal, cluster, row):
    require(principal, "clusters.write")
    policy = validate_policy(cluster, row)
    now = datetime.now(UTC)
    if (
        row.status != "pending"
        or not row.expires_at
        or row.expires_at < now
        or now - row.last_seen_at > timedelta(seconds=180)
    ):
        raise InvalidStateError("Restart proposal expired or observation is stale; scan again")
    within_limits(service.session, cluster.id, row.deployment_uid, policy)
    api = api_for(service.session, service.secret_store, cluster)
    try:
        healthy_cluster(api)
        path = f"/apis/apps/v1/namespaces/{row.namespace}/deployments/{row.deployment_name}"
        live = kc.get_json(api, path)
        if snapshot(api, live, policy) != row.snapshot:
            raise InvalidStateError("Restart target changed or recovered; scan again")
        item, _ = mutations.prepare_mutation(
            api,
            Step(action="resource.restart", kind="Deployment", namespace=row.namespace, name=row.deployment_name),
            live,
            "remediation:" + str(row.id),
        )
    finally:
        api.close()
    sealed = service.secret_store.seal(json.dumps(item).encode())
    row.key_id, row.ciphertext = sealed.key_id, sealed.ciphertext
    row.status, row.approved_by, row.approved_at = "approved", principal.subject, now


def access(ctx):
    ctx.check_cancelled()
    with ctx.db() as session:
        row = session.scalar(select(Request).where(Request.id == ctx.params.request_id).with_for_update())
        cluster = session.get(Cluster, ctx.params.cluster_id)
        operation = session.get(Operation, ctx.operation_id)
        if (
            not row
            or not cluster
            or not operation
            or row.cluster_id != cluster.id
            or row.operation_id not in {None, ctx.operation_id}
            or not row.approved_by
            or not row.ciphertext
        ):
            raise InvalidStateError("Restart approval is unavailable")
        policy = validate_policy(cluster, row)
        user = session.get(User, operation.requested_by_id) if operation.requested_by_id else None
        if not user or not user.is_active or user.subject != row.approved_by:
            raise InvalidStateError("Restart approver is no longer active")
        principal = resolve_principal(session, user, row.organization_id, row.project_id)
        require(principal, "organization.manage")
        require(principal, "clusters.write")
        within_limits(session, cluster.id, row.deployment_uid, policy, row.id)
        item = json.loads(ctx.secret_store.unseal(SealedSecret(row.key_id, row.ciphertext)))
        api = getattr(ctx, "_reviewed_api", None)
        if api is None:
            api = api_for(session, ctx.secret_store, cluster)
            ctx._reviewed_api = api
        row.operation_id = ctx.operation_id
        return api, item, policy, dict(row.progress), row.expires_at, row.snapshot


def progress(ctx, **values):
    with ctx.db() as session:
        row = session.scalar(select(Request).where(Request.id == ctx.params.request_id).with_for_update())
        row.progress = {**row.progress, **values}


def restart(ctx):
    api, item, policy, state, expiry, observed = access(ctx)
    if state.get("skipped"):
        return {"action": "skipped_condition_cleared"}
    live = kc.get_json(api, item["path"])
    already = (live["metadata"].get("annotations") or {}).get(mutations.MARKER) == item["marker"]
    if not already:
        if state.get("accepted") or state.get("write_attempted"):
            raise InvalidStateError("Accepted restart state changed; another restart requires new approval")
        if not expiry or expiry < datetime.now(UTC):
            raise InvalidStateError("Approval expired before restart acceptance")
        current = snapshot(api, live, policy)
        if (
            not current["failed_uids"]
            and current["before"] == observed["before"]
            and current["pod_uids"] == observed["pod_uids"]
        ):
            progress(ctx, skipped=True)
            return {"action": "skipped_condition_cleared"}
        if current != observed:
            raise InvalidStateError("Workload changed after restart approval")
    # Durable original timer, including lost acknowledgement and retries.
    if not state.get("started_at"):
        progress(ctx, started_at=datetime.now(UTC).isoformat())

    def reauthorize():
        _, _, current_policy, _, expires, original = access(ctx)
        latest = kc.get_json(api, item["path"])
        accepted = (latest["metadata"].get("annotations") or {}).get(mutations.MARKER) == item["marker"]
        if not accepted:
            if not expires or expires < datetime.now(UTC):
                raise InvalidStateError("Restart approval expired before write")
            healthy_cluster(api)
            if snapshot(api, latest, current_policy) != original:
                raise InvalidStateError("Restart eligibility changed before write")

    mutations.apply_mutation(api, item, reauthorize, before_write=lambda: progress(ctx, write_attempted=True))
    progress(ctx, accepted=True)
    return {"action": "restart_accepted"}


def verify(ctx):
    api, item, policy, state, _, _ = access(ctx)
    if state.get("skipped"):
        result = {"action": "skipped_condition_cleared", "accepted": False}
        ctx.set_result(result)
        return result
    started = datetime.fromisoformat(state["started_at"])
    while True:
        access(ctx)
        live = kc.get_json(api, item["path"])
        if (
            live["metadata"]["uid"] != item["uid"]
            or live["metadata"].get("deletionTimestamp")
            or rollout.fingerprint(live) != item["after"]
        ):
            raise InvalidStateError("Deployment changed during restart verification")
        observed = live.get("status", {}).get("observedGeneration", 0) >= live["metadata"]["generation"]
        summary = deployment_rollout(live) if observed else {"state": "progressing"}
        if summary["state"] == "complete":
            result = {"action": "restart_accepted", "accepted": True, "ready": True}
            progress(ctx, ready=True)
            ctx.set_result(result)
            return result
        if (
            summary["state"] == "failed"
            or (datetime.now(UTC) - started).total_seconds() >= policy.restart_timeout_seconds
        ):
            raise InvalidStateError("Restart did not recover; investigate manually. Accepted rollout retained")
        time.sleep(2)


def on_status(session, operation):
    row = session.get(Request, uuid.UUID(operation.params["request_id"]))
    if (
        row
        and row.approved_at
        and row.operation_id in {None, operation.id}
        and row.status not in {"revoked", "dismissed"}
    ):
        row.status = operation.status.value


workflow_registry.register(
    WorkflowDefinition(
        type=WORKFLOW,
        title="Restart failing stateless Deployment",
        params_model=r.ReplaceParams,
        description="Revalidate one approved rolling restart and verify recovery; no automatic repeats.",
        destructive=True,
        target=lambda p: OperationTarget("cluster", str(p.cluster_id), p.cluster_name),
        plan=lambda _: [
            StepDefinition("restart", "Revalidate and restart approved Deployment", safe_step(restart)),
            StepDefinition("verify", "Verify Deployment rollout recovery", safe_step(verify)),
        ],
        on_status=on_status,
    )
)

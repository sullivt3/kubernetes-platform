"""Bounded recurring authority: fresh reviews, pinned sources and no missed-run replay."""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import select

from app.core.errors import ConfirmationRequiredError, ConflictError, InvalidStateError, NotFoundError, PlatformError
from app.core.principal import Principal
from app.core.secrets import SealedSecret
from app.modules.auditing import service as audit
from app.modules.cluster_lifecycle.models import Cluster, ClusterLifecycleState
from app.modules.custom_workflows.scheduling import Rule, next_occurrence
from app.modules.kubernetes import reviewed_operations as tasks
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.modules.kubernetes.service import KubernetesService
from app.modules.observability import engine
from app.modules.observability import service as recovery
from app.modules.observability.models import ObservabilitySchedule
from app.modules.organizations.identity import resolve_principal
from app.modules.organizations.models import User
from app.modules.organizations.policy import require
from app.modules.organizations.scope import scope_session
from app.orchestration.models import ACTIVE_STATUSES, Operation, OperationStatus
from app.orchestration.service import OperationService
from app.orchestration.workflow import OperationTarget, StepDefinition, WorkflowDefinition, workflow_registry

WORKFLOW = "cluster.observability.scheduled"


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    review_id: uuid.UUID
    revision: int = Field(ge=0, strict=True)
    rule: Rule
    confirm: str
    acknowledge_recurring_backups: StrictBool


class Pause(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1, strict=True)


def binding(payload):
    plan = payload["plan"]
    return {
        "namespace_uid": plan["namespace_uid"],
        "components": {
            c: {
                "deployment_uid": p["deployment"]["metadata"]["uid"],
                "spec": engine.digest(p["deployment"]["spec"]),
                "pvc_uid": p["pvc"]["metadata"]["uid"],
                "pvc_spec": engine.digest(p["pvc"]["spec"]),
                "pv_uid": p["pv_uid"],
                "node_uid": p["node_uid"],
                "image": p["image"],
            }
            for c, p in plan["components"].items()
        },
        "objects": sorted(engine.digest(obj) for obj in plan["objects"]),
        "repository": payload["repository"],
        "recipient": payload["recipient"],
        "runtime_sha256": payload["runtime_sha256"],
    }


def rows(session, cluster_id):
    result = list(session.scalars(select(ObservabilitySchedule).where(ObservabilitySchedule.cluster_id == cluster_id)))
    if len(result) > 20:
        raise InvalidStateError("Backup schedule inventory exceeds the supported bound")
    return result


def freshness(points, cluster_id, namespace, rpo_hours, timestamp=None):
    timestamp = timestamp or datetime.now(UTC)
    candidates = [p for p in points if p.get("cluster_id") == str(cluster_id) and p.get("namespace") == namespace]
    latest = max(candidates, key=lambda p: p["data_at"], default=None)
    age = max(0, (timestamp - datetime.fromisoformat(latest["data_at"])).total_seconds()) if latest else None
    return {
        "latest_backup_id": latest["id"] if latest else None,
        "latest_backup_at": latest["data_at"] if latest else None,
        "age_seconds": round(age) if age is not None else None,
        "rpo_hours": rpo_hours,
        "freshness": "Missing" if age is None else "Fresh" if age <= rpo_hours * 3600 else "Stale",
    }


def public(session, row, points):
    op = session.get(Operation, row.last_operation_id) if row.last_operation_id else None
    completed = session.get(Operation, row.last_completed_operation_id) if row.last_completed_operation_id else None
    return {
        "id": row.id,
        "namespace": row.namespace,
        "revision": row.revision,
        "enabled": row.enabled,
        "rule": row.rule,
        "next_run_at": row.next_run_at,
        "last_operation_id": row.last_operation_id,
        "last_operation_status": op.status if op else None,
        "last_completed_operation_id": row.last_completed_operation_id,
        "last_completed_status": completed.status if completed else None,
        "observation": row.observation,
        **freshness(points, row.cluster_id, row.namespace, row.rpo_hours),
    }


def inventory(service, principal, cluster_id):
    cluster = recovery.admin(service, principal, cluster_id)
    root, _ = recovery.configured()
    points = recovery.catalog(
        root, SimpleNamespace(organization_id=cluster.organization_id, project_id=cluster.project_id)
    )
    return [public(service.session, row, points) for row in rows(service.session, cluster.id)]


def configure(service, principal, cluster_id, body: Approval):
    cluster = recovery.admin(service, principal, cluster_id)
    # Serialize namespace schedule creation and approval against cluster-scoped writers.
    service.session.refresh(cluster, with_for_update=True)
    review = service.session.scalar(
        select(CustomResourceReview)
        .where(CustomResourceReview.id == body.review_id, CustomResourceReview.cluster_id == cluster.id)
        .with_for_update()
    )
    if (
        not review
        or review.created_by != principal.subject
        or review.specification.get("category") != recovery.CATEGORY
        or review.specification.get("approved")
        or review.specification.get("schedule_approved")
        or review.specification.get("operation_id")
        or review.expires_at <= datetime.now(UTC)
    ):
        raise InvalidStateError("A fresh unused backup review by this administrator is required")
    payload = json.loads(service.secret_store.unseal(SealedSecret(review.key_id, review.ciphertext)))
    body_input = recovery.RecoveryInput.model_validate(payload["input"])
    if body_input.action != "backup" or not body_input.off_host_confirmed:
        raise InvalidStateError("Recurring authority requires an off-host-confirmed backup review")
    if body.confirm != body_input.namespace or not body.acknowledge_recurring_backups:
        raise ConfirmationRequiredError(
            "Repeat the namespace and acknowledge recurring cold backups and sensitive export"
        )
    row = service.session.scalar(
        select(ObservabilitySchedule)
        .where(ObservabilitySchedule.cluster_id == cluster.id, ObservabilitySchedule.namespace == body_input.namespace)
        .with_for_update()
    )
    if body.revision != (row.revision if row else 0):
        raise ConflictError("Backup schedule changed; reload before approving")
    if service.session.scalar(
        select(Operation.id).where(
            Operation.concurrency_key == "cluster:" + str(cluster.id), Operation.status.in_(ACTIVE_STATUSES)
        )
    ):
        raise ConflictError("Wait for the active cluster operation before changing recurring authority")
    if row is None and len(rows(service.session, cluster.id)) >= 20:
        raise InvalidStateError("At most twenty backup schedules per cluster are supported")
    user = service.session.get(User, principal.user_id) if principal.user_id else None
    if not user or not user.is_active:
        raise InvalidStateError("A current administrator account is required")
    current = resolve_principal(service.session, user, cluster.organization_id, cluster.project_id)
    require(current, "organization.manage")
    require(current, "clusters.write")
    # Recheck the reviewed source before granting recurring authority; no pause or export here.
    _, api = service.api(current, cluster.id)
    with recovery.kube(api) as k:
        engine.unchanged(k, payload["plan"])
    root, settings = recovery.configured()
    if (
        str(root) != payload["repository"]
        or settings.observability_recipient != payload["recipient"]
        or payload["runtime_sha256"] != engine.file_hash(Path(recovery.runtime.__file__))
    ):
        raise InvalidStateError("Repository or helper changed; prepare a new backup review")
    sealed = service.secret_store.seal(json.dumps({"input": payload["input"], "binding": binding(payload)}).encode())
    if row is None:
        row = ObservabilitySchedule(
            cluster_id=cluster.id,
            namespace=body_input.namespace,
            organization_id=cluster.organization_id,
            project_id=cluster.project_id,
            revision=0,
        )
        service.session.add(row)
    row.revision += 1
    row.enabled, row.approved_by_id = True, user.id
    row.rule, row.rpo_hours = body.rule.model_dump(), body_input.rpo_hours
    row.key_id, row.ciphertext = sealed.key_id, sealed.ciphertext
    row.next_run_at = next_occurrence(body.rule, datetime.now(UTC))
    row.observation = {"status": "Approved", "approved_at": datetime.now(UTC).isoformat()}
    review.specification = {**review.specification, "schedule_approved": True}
    service.session.flush()
    audit.record(
        service.session,
        principal=principal,
        action="observability.schedule.approve",
        resource_type="observability_schedule",
        resource_id=row.id,
        details={"revision": row.revision, "rule": row.rule},
    )
    service.session.commit()
    return next(x for x in inventory(service, principal, cluster.id) if x["id"] == row.id)


def pause(service, principal, cluster_id, schedule_id, body: Pause):
    recovery.admin(service, principal, cluster_id)
    row = service.session.scalar(
        select(ObservabilitySchedule)
        .where(ObservabilitySchedule.id == schedule_id, ObservabilitySchedule.cluster_id == cluster_id)
        .with_for_update()
    )
    if not row:
        raise NotFoundError("Backup schedule not found")
    if row.revision != body.revision:
        raise ConflictError("Schedule changed; reload before pausing")
    row.revision += 1
    row.enabled, row.next_run_at = False, None
    row.observation = {"status": "Paused", "notice": "An already started cold backup finishes source resumption."}
    audit.record(
        service.session,
        principal=principal,
        action="observability.schedule.pause",
        resource_type="observability_schedule",
        resource_id=row.id,
    )
    service.session.commit()
    return next(x for x in inventory(service, principal, cluster_id) if x["id"] == row.id)


def authorize(session, row, revision, *, running=False):
    if not row or (not running and (not row.enabled or row.revision != revision)):
        raise InvalidStateError("Backup schedule is paused or replaced")
    cluster = session.get(Cluster, row.cluster_id)
    if (
        not cluster
        or cluster.organization_id != row.organization_id
        or cluster.project_id != row.project_id
        or cluster.lifecycle_state in {ClusterLifecycleState.DELETING, ClusterLifecycleState.DELETED}
    ):
        raise InvalidStateError("Scheduled cluster identity or scope changed")
    user = session.get(User, row.approved_by_id)
    if not user or not user.is_active:
        raise InvalidStateError("Backup approver is no longer active")
    principal = resolve_principal(session, user, row.organization_id, row.project_id)
    require(principal, "organization.manage")
    require(principal, "clusters.write")
    return cluster, principal


def guard(ctx, identity):
    with ctx.db() as session:
        row = session.get(ObservabilitySchedule, uuid.UUID(identity["id"]))
        op = session.get(Operation, ctx.operation_id)
        review = session.get(CustomResourceReview, ctx.params.review_id)
        # Pause stops queued/future runs, but must not abandon an already started source pause.
        running = bool(
            op
            and row
            and row.last_operation_id == op.id
            and review
            and review.specification.get("progress", {}).get("started")
        )
        cluster, principal = authorize(session, row, identity["revision"], running=running)
        if cluster.id != ctx.params.cluster_id or not op or op.requested_by_id != principal.user_id:
            raise InvalidStateError("Scheduled backup authority differs from its operation")


class ScheduledParams(tasks.ReviewedParams):
    schedule_id: uuid.UUID
    revision: int = Field(ge=1)
    scheduled_for: AwareDatetime


def prepare(ctx):
    from app.orchestration.runtime import get_dispatcher, get_publisher

    with ctx.db() as session:
        row = session.get(ObservabilitySchedule, ctx.params.schedule_id)
        cluster, principal = authorize(session, row, ctx.params.revision)
        op = session.get(Operation, ctx.operation_id)
        if not op or op.requested_by_id != principal.user_id or cluster.id != ctx.params.cluster_id:
            raise InvalidStateError("Scheduled operation authority changed")
        existing = session.get(CustomResourceReview, ctx.params.review_id)
        if existing:
            if existing.specification.get("operation_id") != str(ctx.operation_id):
                raise InvalidStateError("Backup review belongs to another operation")
            return {"review_id": str(existing.id)}
        if not 0 <= (datetime.now(UTC) - ctx.params.scheduled_for).total_seconds() <= 120:
            raise InvalidStateError("Backup start window missed; occurrence will not be replayed")
        config = json.loads(ctx.secret_store.unseal(SealedSecret(row.key_id, row.ciphertext)))
        svc = KubernetesService(
            session,
            ctx.secret_store,
            OperationService(
                session, registry=workflow_registry, dispatcher=get_dispatcher(), publisher=get_publisher()
            ),
        )
        _, name, payload, summary = recovery.build_review(
            svc, principal, cluster.id, recovery.RecoveryInput.model_validate(config["input"])
        )
        if binding(payload) != config["binding"]:
            raise InvalidStateError("Backup source, configuration, repository or helper changed; reapproval required")
        session.refresh(row)
        authorize(session, row, ctx.params.revision)
        payload["schedule"] = {"id": str(row.id), "revision": row.revision}
        sealed = ctx.secret_store.seal(json.dumps(payload).encode())
        session.add(
            CustomResourceReview(
                id=ctx.params.review_id,
                organization_id=cluster.organization_id,
                project_id=cluster.project_id,
                cluster_id=cluster.id,
                created_by=principal.subject,
                key_id=sealed.key_id,
                ciphertext=sealed.ciphertext,
                expires_at=datetime.now(UTC) + timedelta(minutes=15),
                specification={
                    "category": recovery.CATEGORY,
                    "name": name,
                    "summary": {**summary, "scheduled": True},
                    "approved": True,
                    "progress": {},
                    "operation_id": str(ctx.operation_id),
                },
            )
        )
    return {"review_id": str(ctx.params.review_id)}


def on_status(session, operation):
    if operation.status in ACTIVE_STATUSES:
        return
    row = session.scalar(
        select(ObservabilitySchedule)
        .where(ObservabilitySchedule.id == uuid.UUID(operation.params["schedule_id"]))
        .with_for_update()
    )
    if not row or row.last_operation_id != operation.id:
        return
    row.last_completed_operation_id = operation.id
    row.observation = {
        "status": "Completed" if operation.status == OperationStatus.SUCCEEDED else "Backup failed; reapproval required"
    }
    if operation.status != OperationStatus.SUCCEEDED:
        row.enabled, row.next_run_at = False, None


workflow_registry.register(
    WorkflowDefinition(
        type=WORKFLOW,
        title="Scheduled monitoring backup",
        description="Fresh source review under explicit recurring export authority.",
        params_model=ScheduledParams,
        destructive=True,
        on_status=on_status,
        target=lambda p: OperationTarget("cluster", str(p.cluster_id), p.cluster_name),
        plan=lambda _: [
            StepDefinition("review", "Recheck backup source and recurring authority", tasks.safe_step(prepare)),
            StepDefinition("backup", "Cold backup and guarded source resumption", tasks.safe_step(recovery.execute)),
        ],
    )
)


def tick(session_factory, *, dispatcher=None, publisher=None, now=None):
    from app.orchestration.runtime import get_dispatcher, get_publisher

    now = now or datetime.now(UTC)
    report = {"queued": 0, "skipped": 0, "disabled": 0, "failed": 0}
    with session_factory() as session:
        candidates = list(
            session.execute(
                select(
                    ObservabilitySchedule.id, ObservabilitySchedule.organization_id, ObservabilitySchedule.project_id
                )
                .where(ObservabilitySchedule.enabled.is_(True), ObservabilitySchedule.next_run_at <= now)
                .order_by(ObservabilitySchedule.next_run_at)
                .limit(50)
            )
        )
    for identifier, org_id, project_id in candidates:
        with session_factory() as session:
            scope_session(session, replace(Principal.system(org_id, "backup-scheduler"), project_id=project_id))
            row = session.scalar(
                select(ObservabilitySchedule)
                .where(ObservabilitySchedule.id == identifier)
                .with_for_update(skip_locked=True)
            )
            if not row or not row.enabled or not row.next_run_at or row.next_run_at > now:
                report["skipped"] += 1
                continue
            revision = row.revision
            try:
                last = session.get(Operation, row.last_operation_id) if row.last_operation_id else None
                if (
                    last
                    and last.status in {OperationStatus.FAILED, OperationStatus.CANCELLED}
                    and last.params.get("revision") == revision
                ):
                    # Status hooks are best effort; never repeat a failed backup if its hook was lost.
                    on_status(session, last)
                    session.commit()
                    report["disabled"] += 1
                    continue
                cluster, principal = authorize(session, row, revision)
                due = row.next_run_at
                row.next_run_at = next_occurrence(Rule.model_validate(row.rule), now)
                active = session.scalar(
                    select(Operation.id).where(
                        Operation.concurrency_key == "cluster:" + str(cluster.id), Operation.status.in_(ACTIVE_STATUSES)
                    )
                )
                if active or (now - due).total_seconds() > 120:
                    row.observation = {
                        "status": "Skipped busy cluster" if active else "Skipped missed occurrence",
                        "scheduled_at": due.isoformat(),
                    }
                    session.commit()
                    report["skipped"] += 1
                    continue
                row.observation = {"status": "Queued", "scheduled_at": due.isoformat()}
                operation = OperationService(
                    session,
                    registry=workflow_registry,
                    dispatcher=dispatcher or get_dispatcher(),
                    publisher=publisher or get_publisher(),
                ).submit(
                    principal,
                    WORKFLOW,
                    {
                        "cluster_id": str(cluster.id),
                        "cluster_name": cluster.name,
                        "schedule_id": str(row.id),
                        "revision": revision,
                        "scheduled_for": due.isoformat(),
                        "review_id": str(uuid.uuid4()),
                        "step_count": 1,
                    },
                    confirm=cluster.name,
                    idempotency_key=f"observability-schedule:{row.id}:{revision}:{due.isoformat()}",
                )
                session.refresh(row)
                row.last_operation_id = operation.id
                session.refresh(operation)
                # Inline/very fast execution can finish before submit returns.
                if operation.status not in ACTIVE_STATUSES:
                    on_status(session, operation)
                session.commit()
                report["queued"] += 1
            except ConflictError:
                session.rollback()
                row = session.get(ObservabilitySchedule, identifier)
                if row and row.revision == revision:
                    row.next_run_at = next_occurrence(Rule.model_validate(row.rule), now)
                    row.observation = {"status": "Skipped busy cluster"}
                    session.commit()
                report["skipped"] += 1
            except (PlatformError, ValueError):
                session.rollback()
                row = session.get(ObservabilitySchedule, identifier)
                if row and row.revision == revision:
                    row.enabled, row.next_run_at = False, None
                    row.observation = {
                        "status": "Reapproval required",
                        "reason": "Approver or cluster authority changed",
                    }
                    session.commit()
                report["disabled"] += 1
            except Exception:
                session.rollback()
                report["failed"] += 1
    return report


def notification_report(session, store, cluster):
    """Only fixed summaries leave the platform; incomplete archives never resolve stale coverage."""
    schedules = rows(session, cluster.id)
    if not schedules:
        return {"findings": [], "coverage": {"backups": "ok"}}
    points: list[dict[str, Any]] = []
    repository_available = True
    try:
        root, _ = recovery.configured()
        points = recovery.catalog(
            root, SimpleNamespace(organization_id=cluster.organization_id, project_id=cluster.project_id)
        )
    except (PlatformError, OSError, ValueError):
        repository_available = False
    findings = []
    for row in schedules:
        latest = session.get(Operation, row.last_completed_operation_id) if row.last_completed_operation_id else None
        last = session.get(Operation, row.last_operation_id) if row.last_operation_id else None
        if last and last.status not in ACTIVE_STATUSES:
            latest = last
        base = {"source": "backups", "namespace": row.namespace, "name": str(row.id)}
        if latest and latest.status in {OperationStatus.FAILED, OperationStatus.CANCELLED}:
            findings.append({**base, "title": "Scheduled monitoring backup failed", "severity": "critical"})
        if row.enabled and not repository_available:
            findings.append({**base, "title": "Monitoring recovery repository unavailable", "severity": "warning"})
        elif row.enabled and freshness(points, cluster.id, row.namespace, row.rpo_hours)["freshness"] != "Fresh":
            findings.append(
                {**base, "title": "Monitoring recovery point missing or outside RPO", "severity": "warning"}
            )
        if not row.enabled and row.observation.get("status") == "Reapproval required":
            findings.append({**base, "title": "Monitoring backup schedule requires reapproval", "severity": "warning"})
    return {"findings": findings, "coverage": {"backups": "ok" if repository_available else "unavailable"}}

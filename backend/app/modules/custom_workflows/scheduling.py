"""Explicit recurring authority, timezone-aware occurrences and fresh per-run reviews."""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator
from sqlalchemy import select

from app.core.errors import ConfirmationRequiredError, ConflictError, InvalidStateError, NotFoundError, PlatformError
from app.core.principal import Principal
from app.core.secrets import SealedSecret
from app.modules.auditing import service as audit
from app.modules.cluster_lifecycle.models import Cluster, ClusterLifecycleState
from app.modules.custom_workflows import branching
from app.modules.custom_workflows import service as wf
from app.modules.custom_workflows.inputs import ReviewInput
from app.modules.custom_workflows.models import CustomWorkflow, WorkflowSchedule
from app.modules.kubernetes import reviewed_operations as tasks
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.modules.kubernetes.service import KubernetesService
from app.modules.organizations.identity import resolve_principal
from app.modules.organizations.models import User
from app.modules.organizations.policy import require
from app.modules.organizations.scope import scope_session
from app.orchestration.models import ACTIVE_STATUSES, Operation
from app.orchestration.service import OperationService
from app.orchestration.workflow import OperationTarget, StepDefinition, WorkflowDefinition, workflow_registry


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    timezone: str = Field(min_length=1, max_length=64)
    time: str = Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    weekdays: list[StrictInt] = Field(default_factory=lambda: list(range(1, 8)), min_length=1, max_length=7)

    @field_validator("timezone")
    @classmethod
    def zone(cls, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Choose an installed IANA timezone") from None
        return value

    @field_validator("weekdays")
    @classmethod
    def days(cls, value):
        if len(set(value)) != len(value) or any(type(day) is not int or not 1 <= day <= 7 for day in value):
            raise ValueError("Choose unique ISO weekdays from 1 (Monday) to 7 (Sunday)")
        return sorted(value)


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    review_id: uuid.UUID
    revision: int = Field(ge=0)
    rule: Rule
    confirm: str
    acknowledge_recurring_mutations: StrictBool


class Pause(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)


def next_occurrence(rule: Rule, after: datetime) -> datetime:
    """Strictly after; skip spring gaps, run only the first autumn-fold occurrence."""
    zone = ZoneInfo(rule.timezone)
    local = after.astimezone(zone)
    hour, minute = map(int, rule.time.split(":"))
    for offset in range(9):
        day = local.date() + timedelta(days=offset)
        if day.isoweekday() not in rule.weekdays:
            continue
        candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone, fold=0)
        instant = candidate.astimezone(UTC)
        if instant.astimezone(zone).replace(tzinfo=None) != candidate.replace(tzinfo=None):
            continue
        if instant > after:
            return instant
    raise InvalidStateError("No schedule occurrence within the supported horizon")


def targets(payload):
    result: dict[str, str] = {}
    for entry in payload["steps"]:
        for item in entry.get("variants", [entry]):
            if item.get("uid"):
                if item["path"] in result and result[item["path"]] != item["uid"]:
                    raise InvalidStateError("Target identity changed during review")
                result[item["path"]] = item["uid"]
            if item.get("source_template_hash"):
                result[item["path"] + "#job-template"] = item["source_template_hash"]
            if item.get("undo_source"):
                source = item["undo_source"]
                key, value = source["path"], source["uid"] + ":" + source["template_hash"]
                if key in result and result[key] != value:
                    raise InvalidStateError("Rollback history changed during review")
                result[key] = value
    return result


def public(session, row):
    if row is None:
        return None
    operation = session.get(Operation, row.last_operation_id) if row.last_operation_id else None
    return {
        "id": row.id,
        "revision": row.revision,
        "enabled": row.enabled,
        "generation": row.generation,
        "rule": row.rule,
        "next_run_at": row.next_run_at,
        "last_operation_id": row.last_operation_id,
        "last_operation_status": operation.status if operation else None,
        "observation": row.observation,
    }


def find(session, workflow_id, *, lock=False):
    query = select(WorkflowSchedule).where(WorkflowSchedule.workflow_id == workflow_id)
    return session.scalar(query.with_for_update() if lock else query)


def get(service, principal, cluster_id, workflow_id):
    wf.find(service, principal, cluster_id, workflow_id)
    return public(service.session, find(service.session, workflow_id))


def configure(service, principal, cluster_id, workflow_id, body: Approval):
    require(principal, "organization.manage")
    require(principal, "clusters.write")
    workflow = wf.find(service, principal, cluster_id, workflow_id)
    service.session.refresh(workflow, with_for_update=True)
    row = find(service.session, workflow_id, lock=True)
    if body.revision != (row.revision if row else 0):
        raise ConflictError("Schedule changed; reload before approving")
    if body.confirm != workflow.name or not body.acknowledge_recurring_mutations:
        raise ConfirmationRequiredError("Repeat the workflow name and acknowledge recurring mutation authority")
    review = service.session.scalar(
        select(CustomResourceReview)
        .where(CustomResourceReview.id == body.review_id, CustomResourceReview.cluster_id == cluster_id)
        .with_for_update()
    )
    if (
        not review
        or review.created_by != principal.subject
        or review.specification.get("category") != "custom_workflow"
        or review.specification.get("approved")
        or review.specification.get("schedule_approved")
        or review.specification.get("operation_id")
        or review.expires_at <= datetime.now(UTC)
    ):
        raise InvalidStateError("A fresh unused review by the approving administrator is required")
    payload = json.loads(service.secret_store.unseal(SealedSecret(review.key_id, review.ciphertext)))
    if payload["workflow_id"] != str(workflow.id) or payload["generation"] != workflow.generation:
        raise InvalidStateError("Workflow changed; review again")
    user = service.session.get(User, principal.user_id) if principal.user_id else None
    if not user or not user.is_active:
        raise InvalidStateError("A current administrator account is required")
    # Recheck database authority, not only request/session claims.
    current = resolve_principal(service.session, user, workflow.organization_id, workflow.project_id)
    require(current, "organization.manage")
    require(current, "clusters.write")
    sealed = service.secret_store.seal(
        json.dumps({"inputs": payload.get("inputs", {}), "targets": targets(payload)}).encode()
    )
    if row is None:
        row = WorkflowSchedule(
            workflow_id=workflow.id,
            organization_id=workflow.organization_id,
            project_id=workflow.project_id,
            revision=0,
        )
        service.session.add(row)
    row.revision += 1
    row.enabled = True
    row.generation = workflow.generation
    row.approved_by_id = user.id
    row.rule = body.rule.model_dump()
    row.key_id, row.ciphertext = sealed.key_id, sealed.ciphertext
    row.next_run_at = next_occurrence(body.rule, datetime.now(UTC))
    row.observation = {"status": "Approved", "approved_at": datetime.now(UTC).isoformat()}
    review.specification = {**review.specification, "schedule_approved": True}
    service.session.flush()
    audit.record(
        service.session,
        principal=principal,
        action="custom_workflow.schedule.approve",
        resource_type="workflow_schedule",
        resource_id=row.id,
        details={"revision": row.revision, "generation": row.generation, "rule": row.rule},
    )
    service.session.commit()
    return public(service.session, row)


def pause(service, principal, cluster_id, workflow_id, body: Pause):
    require(principal, "organization.manage")
    wf.find(service, principal, cluster_id, workflow_id)
    row = find(service.session, workflow_id, lock=True)
    if not row:
        raise NotFoundError("Workflow schedule not found")
    if row.revision != body.revision:
        raise ConflictError("Schedule changed; reload before pausing")
    row.revision += 1
    row.enabled, row.next_run_at = False, None
    row.observation = {"status": "Paused"}
    audit.record(
        service.session,
        principal=principal,
        action="custom_workflow.schedule.pause",
        resource_type="workflow_schedule",
        resource_id=row.id,
    )
    service.session.commit()
    return public(service.session, row)


def authorize(session, row, revision):
    if not row or not row.enabled or row.revision != revision:
        raise InvalidStateError("Schedule is paused, replaced or removed")
    workflow = session.get(CustomWorkflow, row.workflow_id)
    if not workflow or workflow.generation != row.generation:
        raise InvalidStateError("Workflow changed; schedule requires reapproval")
    cluster = session.get(Cluster, workflow.cluster_id)
    if not cluster or cluster.lifecycle_state in {ClusterLifecycleState.DELETING, ClusterLifecycleState.DELETED}:
        raise InvalidStateError("Scheduled cluster is unavailable")
    user = session.get(User, row.approved_by_id)
    if not user or not user.is_active:
        raise InvalidStateError("Schedule approver is no longer active")
    principal = resolve_principal(session, user, row.organization_id, row.project_id)
    require(principal, "organization.manage")
    require(principal, "clusters.write")
    return workflow, cluster, principal


def guard(ctx, identity):
    ctx.check_cancelled()
    with ctx.db() as session:
        row = session.get(WorkflowSchedule, uuid.UUID(identity["id"]))
        workflow, cluster, principal = authorize(session, row, identity["revision"])
        operation = session.get(Operation, ctx.operation_id)
        if (
            cluster.id != ctx.params.cluster_id
            or operation.requested_by_id != principal.user_id
            or str(workflow.id) != identity["workflow_id"]
        ):
            raise InvalidStateError("Scheduled authority does not match this operation")


class ScheduledParams(tasks.ReviewedParams):
    schedule_id: uuid.UUID
    revision: int = Field(ge=1)
    scheduled_for: AwareDatetime


def prepare(ctx):
    from app.orchestration.runtime import get_dispatcher, get_publisher

    identity = {"id": str(ctx.params.schedule_id), "revision": ctx.params.revision}
    ctx.check_cancelled()
    with ctx.db() as session:
        row = session.get(WorkflowSchedule, ctx.params.schedule_id)
        workflow, cluster, principal = authorize(session, row, ctx.params.revision)
        operation = session.get(Operation, ctx.operation_id)
        if cluster.id != ctx.params.cluster_id or operation.requested_by_id != principal.user_id:
            raise InvalidStateError("Scheduled operation authority changed")
        existing = session.get(CustomResourceReview, ctx.params.review_id)
        if existing:
            if existing.specification.get("operation_id") != str(ctx.operation_id):
                raise InvalidStateError("Scheduled review belongs to another operation")
            return {"review_id": str(existing.id)}
        if not 0 <= (datetime.now(UTC) - ctx.params.scheduled_for).total_seconds() <= 120:
            raise InvalidStateError("Scheduled start window was missed; occurrence will not be replayed")
        config = json.loads(ctx.secret_store.unseal(SealedSecret(row.key_id, row.ciphertext)))
        service = KubernetesService(
            session,
            ctx.secret_store,
            OperationService(
                session, registry=workflow_registry, dispatcher=get_dispatcher(), publisher=get_publisher()
            ),
        )
        _, api = service.api(principal, cluster.id)
        try:
            _, name, payload, summary = wf.build_review(
                service,
                principal,
                cluster.id,
                workflow.id,
                ReviewInput(generation=row.generation, inputs=config["inputs"]),
                api=api,
            )
        finally:
            api.close()
        if targets(payload) != config["targets"] or len(payload["steps"]) != ctx.params.step_count:
            raise InvalidStateError("Scheduled target identity changed; reapproval required")
        session.refresh(row)
        authorize(session, row, ctx.params.revision)
        identity["workflow_id"] = str(workflow.id)
        payload["schedule"] = identity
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
                    "category": "custom_workflow",
                    "name": name,
                    "summary": {**summary, "scheduled": True},
                    "progress": {},
                    "approved": True,
                    "operation_id": str(ctx.operation_id),
                },
            )
        )
    return {"review_id": str(ctx.params.review_id)}


workflow_registry.register(
    WorkflowDefinition(
        type="cluster.custom_workflow.scheduled",
        title="Scheduled custom workflow",
        description="Fresh review and bounded execution under explicitly approved recurring authority.",
        params_model=ScheduledParams,
        destructive=True,
        on_status=branching.on_status,
        target=lambda p: OperationTarget("cluster", str(p.cluster_id), p.cluster_name),
        plan=lambda p: (
            [StepDefinition("review", "Review scheduled targets and current authority", tasks.safe_step(prepare))]
            + [
                StepDefinition("step-" + str(i), "Custom workflow step " + str(i + 1), tasks.safe_step(wf.execute_step))
                for i in range(p.step_count)
            ]
        ),
    )
)


def tick(session_factory, *, dispatcher=None, publisher=None, now=None):
    from app.orchestration.runtime import get_dispatcher, get_publisher

    now = now or datetime.now(UTC)
    report = {"queued": 0, "skipped": 0, "disabled": 0, "failed": 0}
    with session_factory() as session:
        candidates = list(
            session.execute(
                select(WorkflowSchedule.id, WorkflowSchedule.organization_id, WorkflowSchedule.project_id)
                .where(WorkflowSchedule.enabled.is_(True), WorkflowSchedule.next_run_at <= now)
                .order_by(WorkflowSchedule.next_run_at)
                .limit(50)
            )
        )
    for identifier, org_id, project_id in candidates:
        with session_factory() as session:
            scope_session(session, replace(Principal.system(org_id, "workflow-scheduler"), project_id=project_id))
            row = session.scalar(
                select(WorkflowSchedule).where(WorkflowSchedule.id == identifier).with_for_update(skip_locked=True)
            )
            if not row or not row.enabled or not row.next_run_at or row.next_run_at > now:
                report["skipped"] += 1
                continue
            revision = row.revision
            try:
                workflow, cluster, principal = authorize(session, row, revision)
                due = row.next_run_at
                row.next_run_at = next_occurrence(Rule.model_validate(row.rule), now)
                active = session.scalar(
                    select(Operation.id).where(
                        Operation.concurrency_key == "cluster:" + str(cluster.id), Operation.status.in_(ACTIVE_STATUSES)
                    )
                )
                if (now - due).total_seconds() > 120 or active:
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
                    "cluster.custom_workflow.scheduled",
                    {
                        "cluster_id": str(cluster.id),
                        "cluster_name": cluster.name,
                        "schedule_id": str(row.id),
                        "revision": revision,
                        "scheduled_for": due.isoformat(),
                        "review_id": str(uuid.uuid4()),
                        "step_count": workflow.step_count,
                    },
                    confirm=cluster.name,
                    idempotency_key=f"workflow-schedule:{row.id}:{revision}:{due.isoformat()}",
                )
                session.refresh(row)
                row.last_operation_id = operation.id
                session.commit()
                report["queued"] += 1
            except ConflictError:
                session.rollback()
                row = session.get(WorkflowSchedule, identifier)
                if row and row.revision == revision:
                    row.next_run_at = next_occurrence(Rule.model_validate(row.rule), now)
                    row.observation = {"status": "Skipped busy cluster"}
                    session.commit()
                report["skipped"] += 1
            except (PlatformError, ValueError):
                session.rollback()
                row = session.get(WorkflowSchedule, identifier)
                if row and row.revision == revision:
                    row.enabled, row.next_run_at = False, None
                    row.observation = {
                        "status": "Reapproval required",
                        "reason": "Approver, workflow or cluster authority changed",
                    }
                    session.commit()
                report["disabled"] += 1
            except Exception:
                session.rollback()
                report["failed"] += 1
    return report

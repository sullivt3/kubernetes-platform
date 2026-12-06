"""Administrator-reviewed cold backup and replacement-storage operations."""

from __future__ import annotations

import base64
import json
import os
import shutil
import tempfile
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.config import get_settings
from app.core.errors import InvalidStateError, NotFoundError, ValidationFailedError
from app.modules.kubernetes import reviewed_operations as tasks
from app.modules.kubernetes.custom_resources import DNS
from app.modules.observability import diagnostics, engine, planning, runtime
from app.modules.organizations.policy import require
from app.orchestration.workflow import OperationTarget, StepDefinition, WorkflowDefinition, workflow_registry

CATEGORY = "observability"
WORKFLOW = "cluster.observability.recovery"


class RecoveryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["backup", "restore", "retention", "resume", "verify"] = "backup"
    namespace: str = Field(default="kplatform-monitoring", pattern=DNS, max_length=63)
    prometheus: str = Field(default="prometheus", pattern=DNS, max_length=63)
    loki: str = Field(default="loki", pattern=DNS, max_length=63)
    grafana: str = Field(default="grafana", pattern=DNS, max_length=63)
    alloy: str = Field(default="alloy", pattern=DNS, max_length=63)
    backup_id: uuid.UUID | None = None
    restore_review_id: uuid.UUID | None = None
    node: str = Field(default="", pattern=r"^$|^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$", max_length=253)
    storage_class: str = Field(default="", pattern=r"^$|^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$", max_length=253)
    off_host_confirmed: bool = False
    allow_stale_backup: bool = False
    offline_grafana: bool = True
    rpo_hours: int = Field(default=24, ge=1, le=720)
    rto_minutes: int = Field(default=30, ge=1, le=1440)
    retention_days: int = Field(default=30, ge=1, le=3650)
    grafana_settings: planning.GrafanaSettings | None = None

    @model_validator(mode="after")
    def restore_only_settings(self):
        if self.grafana_settings is not None and self.action != "restore":
            raise ValueError("Grafana settings apply only to a new restore")
        return self


def configured():
    settings = get_settings()
    if not settings.observability_directory or not settings.observability_recipient:
        raise InvalidStateError(
            "Configure the shared off-host OBSERVABILITY_DIRECTORY and OBSERVABILITY_RECIPIENT on API/worker"
        )
    root = Path(settings.observability_directory)
    if root.is_symlink():
        raise InvalidStateError("Recovery repository must not be a symlink")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.stat().st_mode & 0o077:
        raise InvalidStateError("Recovery repository must be private (mode 0700)")
    return root, settings


def catalog(root, principal):
    rows = []
    for path in sorted(root.glob("*.json")):
        try:
            uuid.UUID(path.stem)
            row = json.loads(path.read_text())
            if (
                row["organization_id"] == str(principal.organization_id)
                and row["project_id"] == (str(principal.project_id) if principal.project_id else None)
                and (root / (path.stem + ".age")).is_file()
            ):
                rows.append(row)
        except (ValueError, KeyError):
            continue
    return sorted(rows, key=lambda r: r["data_at"], reverse=True)


def selected(root, principal, backup_id):
    row = next((r for r in catalog(root, principal) if r["id"] == str(backup_id)), None)
    if not row:
        raise NotFoundError("Recovery point not found in this organization/project")
    if engine.file_hash(root / (row["id"] + ".age")) != row["sha256"]:
        raise InvalidStateError("Encrypted recovery archive changed")
    return row


@contextmanager
def kube(api, *, check=lambda: None):
    target = getattr(api, "target", None)
    if target is None:
        raise InvalidStateError("Recovery requires a direct authenticated cluster client")
    resolved = target.kubeconfig
    cluster = {
        "server": target.server,
        "certificate-authority-data": base64.b64encode(resolved.ca_pem.encode()).decode(),
    }
    if target.verify_name:
        cluster["tls-server-name"] = target.verify_name
    user = {}
    token = target.token_provider() if target.token_provider else resolved.token
    if token:
        user["token"] = token
    if resolved.client_cert_pem and resolved.client_key_pem:
        user["client-certificate-data"] = base64.b64encode(resolved.client_cert_pem.encode()).decode()
        user["client-key-data"] = base64.b64encode(resolved.client_key_pem.encode()).decode()
    config = {
        "apiVersion": "v1",
        "kind": "Config",
        "clusters": [{"name": "recovery", "cluster": cluster}],
        "users": [{"name": "recovery", "user": user}],
        "contexts": [{"name": "recovery", "context": {"cluster": "recovery", "user": "recovery"}}],
        "current-context": "recovery",
    }
    with tempfile.TemporaryDirectory(prefix="kp-recovery-access-") as folder:
        path = Path(folder) / "config"
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
            yaml.safe_dump(config, out)
        yield engine.Kube(path, check)


def admin(service, principal, cluster_id):
    require(principal, "organization.manage")
    require(principal, "clusters.write")
    return service.cluster(principal, cluster_id)


def protected_points(rows):
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(row.get("namespace", ""), []).append(row)
    return {
        row["id"] for group in groups.values() for row in sorted(group, key=lambda r: r["data_at"], reverse=True)[:2]
    }


def build_review(service, principal, cluster_id, body):
    cluster = admin(service, principal, cluster_id)
    root, settings = configured()
    scope_principal = SimpleNamespace(organization_id=cluster.organization_id, project_id=cluster.project_id)
    runtime_source = Path(runtime.__file__).read_text()
    payload = {
        "runtime_source": runtime_source,
        "runtime_sha256": engine.file_hash(Path(runtime.__file__)),
        "input": body.model_dump(mode="json"),
        "recipient": settings.observability_recipient,
        "repository": str(root),
    }
    summary = {
        "runtime_sha256": payload["runtime_sha256"],
        "offline_grafana": body.offline_grafana,
        "action": body.action,
        "namespace": body.namespace,
        "rpo_hours": body.rpo_hours,
        "rto_minutes": body.rto_minutes,
        "retention_days": body.retention_days,
        "recipient": settings.observability_recipient,
        "repository": str(root),
        "notice": "Cold backup pauses collection. Restore creates a new namespace and fresh PVCs; "
        "it retains accepted resources on failure. Application connections are not changed.",
    }
    name = body.namespace if body.action != "retention" else "expire-recovery-points"
    if body.action == "backup":
        if not body.off_host_confirmed:
            raise ValidationFailedError(
                "Confirm that the repository and management worker are outside the source host/storage failure domain"
            )
        _, api = service.api(principal, cluster_id)
        with kube(api) as k:
            plan = engine.inventory(k, body.namespace, {c: getattr(body, c) for c in engine.COMPONENTS})
        payload["plan"] = plan
        summary.update(engine.rbac_summary(plan))
        summary["host_agents_not_restored"] = [o["metadata"]["name"] for o in plan.get("host_agents", [])]
        summary["components"] = {
            c: {
                "deployment": p["deployment"]["metadata"]["name"],
                "pvc": p["pvc"]["metadata"]["name"],
                "node": p["node"],
                "image": p["image"],
            }
            for c, p in plan["components"].items()
        }
        summary["configuration_objects"] = [{"kind": o["kind"], "name": o["metadata"]["name"]} for o in plan["objects"]]
    elif body.action == "restore":
        if not body.backup_id or not body.node or not body.storage_class or not settings.observability_identity_file:
            raise ValidationFailedError(
                "Select a recovery point, replacement node/StorageClass and configure the recovery identity"
            )
        row = selected(root, scope_principal, body.backup_id)
        age = (datetime.now(UTC) - datetime.fromisoformat(row["data_at"])).total_seconds()
        if age > body.rpo_hours * 3600 and not body.allow_stale_backup:
            raise ValidationFailedError("Recovery point exceeds RPO; explicitly acknowledge a stale restore")
        _, api = service.api(principal, cluster_id)
        with kube(api) as k, tempfile.TemporaryDirectory(prefix="review-", dir=root) as folder:
            node = k.get("node", body.node)
            sc = k.get("storageclass", body.storage_class)
            if body.namespace in {n["metadata"]["name"] for n in k.get("namespaces")}:
                raise ValidationFailedError("Restore requires a new namespace")
            bundle = engine.unpack(
                root / (str(body.backup_id) + ".age"), Path(settings.observability_identity_file), Path(folder)
            )
            if bundle["scope"]["organization_id"] != str(cluster.organization_id) or bundle["scope"]["project_id"] != (
                str(cluster.project_id) if cluster.project_id else None
            ):
                raise InvalidStateError("Archive scope differs from the recovery catalog")
            if node["metadata"]["uid"] in {p["node_uid"] for p in bundle["components"].values()}:
                raise ValidationFailedError("Choose a replacement node outside the source node identity")
            effective = planning.apply(bundle, body.grafana_settings)
            admission = planning.capacity(k, effective, body.node)
        payload.update(
            recovery_contract_version=2,
            grafana_plan_sha256=engine.digest(effective["components"]["grafana"]["deployment"]),
        )
        summary.update(
            grafana_settings={"archived": planning.describe(bundle), "effective": planning.describe(effective)},
            capacity=admission,
            timing="One worker-start-to-final-verification budget; includes decryption, helpers and dashboard checks",
        )
        summary.update(engine.rbac_summary(bundle))
        payload.update(
            archive_sha256=row["sha256"], node_uid=node["metadata"]["uid"], storage_class_uid=sc["metadata"]["uid"]
        )
        summary.update(
            backup_id=str(body.backup_id),
            source_cluster=row["cluster_name"],
            backup_age_seconds=round(age),
            node=body.node,
            storage_class=body.storage_class,
            components=row["components"],
        )
    elif body.action == "verify":
        from app.core.secrets import SealedSecret
        from app.modules.kubernetes.custom_resource_models import CustomResourceReview
        from app.orchestration.models import ACTIVE_STATUSES, Operation

        parent = service.session.get(CustomResourceReview, body.restore_review_id) if body.restore_review_id else None
        if (
            not parent
            or parent.cluster_id != cluster.id
            or parent.created_by != principal.subject
            or parent.specification.get("category") != CATEGORY
        ):
            raise NotFoundError("Retained restore review not found")
        previous = json.loads(service.secret_store.unseal(SealedSecret(parent.key_id, parent.ciphertext)))
        operation = (
            service.session.get(Operation, uuid.UUID(parent.specification["operation_id"]))
            if parent.specification.get("operation_id")
            else None
        )
        if (
            previous["input"]["action"] != "restore"
            or not operation
            or operation.status in ACTIVE_STATUSES
            or not operation.started_at
        ):
            raise InvalidStateError("Wait for the original restore to finish before verification")
        if body.namespace != previous["input"]["namespace"] or str(body.backup_id) != previous["input"]["backup_id"]:
            raise ValidationFailedError("Verification must match the original namespace and recovery point")
        if not settings.observability_identity_file:
            raise InvalidStateError("Configure the recovery identity")
        row = selected(root, scope_principal, body.backup_id)
        _, api = service.api(principal, cluster_id)
        with kube(api) as k, tempfile.TemporaryDirectory(prefix="verify-review-", dir=root) as folder:
            bundle = engine.unpack(
                root / (str(body.backup_id) + ".age"), Path(settings.observability_identity_file), Path(folder)
            )
            accepted = engine.retained_identity(k, bundle, body.namespace, previous["input"]["node"], str(parent.id))
        payload.update(
            accepted=accepted,
            owner_review=str(parent.id),
            node=previous["input"]["node"],
            restore_started_at=operation.started_at.isoformat(),
            archive_sha256=row["sha256"],
        )
        summary.update(
            backup_id=str(body.backup_id), original_operation=str(operation.id), namespace_uid=accepted["namespace_uid"]
        )
        summary["notice"] = (
            "Verify the retained restore using read-only mounts and historical/live queries. "
            "No data is copied or overwritten. RTO includes all elapsed time since the original attempt, "
            "including pauses."
        )
    elif body.action == "resume":
        from app.core.secrets import SealedSecret
        from app.modules.kubernetes.custom_resource_models import CustomResourceReview

        row = service.session.get(CustomResourceReview, body.backup_id) if body.backup_id else None
        if (
            not row
            or row.cluster_id != cluster.id
            or row.created_by != principal.subject
            or row.specification.get("category") != CATEGORY
        ):
            raise NotFoundError("Interrupted backup review not found")
        previous = json.loads(service.secret_store.unseal(SealedSecret(row.key_id, row.ciphertext)))
        if previous["input"]["action"] != "backup" or not (root / ("working-" + str(row.id))).is_dir():
            raise InvalidStateError("No interrupted backup staging remains")
        if body.namespace != previous["plan"]["namespace"]:
            raise ValidationFailedError("Resume namespace must match the interrupted backup")
        payload.update(plan=previous["plan"], backup_review_id=str(row.id))
        summary["notice"] = (
            "Remove only this backup's temporary helpers and resume its UID/template-guarded source pause. "
            "Discard incomplete private staging; no recovery point is created."
        )
    else:
        rows = [r for r in catalog(root, scope_principal) if r["cluster_id"] == str(cluster_id)]
        newest = rows[:2]
        cutoff = datetime.now(UTC).timestamp() - body.retention_days * 86400
        protected = protected_points(rows)
        expired = []
        for row in rows:
            if row["id"] in protected or datetime.fromisoformat(row["data_at"]).timestamp() >= cutoff:
                continue
            latest = next(point for point in rows if point.get("namespace", "") == row.get("namespace", ""))
            if (datetime.now(UTC) - datetime.fromisoformat(latest["data_at"])).total_seconds() <= body.rpo_hours * 3600:
                expired.append(row)

        if (
            not newest
            or (datetime.now(UTC) - datetime.fromisoformat(newest[0]["data_at"])).total_seconds()
            > body.rpo_hours * 3600
        ):
            raise ValidationFailedError("Create a fresh verified recovery point before retention")
        payload["expired"] = [{"id": r["id"], "sha256": r["sha256"]} for r in expired]
        summary["expired_ids"] = [r["id"] for r in expired]
        summary["notice"] = (
            "Delete only reviewed expired archives. The two newest recovery points per source namespace are protected. "
            "No automatic expiry is enabled."
        )
    return cluster, name, payload, summary


def review(service, principal, cluster_id, body):
    cluster, name, payload, summary = build_review(service, principal, cluster_id, body)
    return tasks.persist(service, principal, cluster, CATEGORY, name, payload, summary)


def execute(ctx):
    operation_started = time.monotonic()
    api, payload, spec = tasks.access(ctx, CATEGORY)
    root, settings = configured()
    if payload["runtime_sha256"] != engine.file_hash(Path(runtime.__file__)):
        raise InvalidStateError("Recovery helper changed after review; review again")
    body = RecoveryInput.model_validate(payload["input"])
    if str(root) != payload["repository"] or settings.observability_recipient != payload["recipient"]:
        raise InvalidStateError("Repository configuration changed; review again")

    def check():
        # Recheck database grants and cancellation before every tool action/wait.
        tasks.access(ctx, CATEGORY)
        if payload.get("schedule"):
            from app.modules.observability.scheduling import guard

            guard(ctx, payload["schedule"])

    with ctx.db() as session:
        from app.modules.kubernetes.custom_resource_models import CustomResourceReview

        review_row = session.get(CustomResourceReview, ctx.params.review_id)
        project_id = review_row.project_id
    scope = {
        "organization_id": str(ctx.organization_id),
        "project_id": str(project_id) if project_id else None,
        "cluster_id": str(ctx.params.cluster_id),
        "cluster_name": ctx.params.cluster_name,
        "rpo_hours": body.rpo_hours,
        "rto_minutes": body.rto_minutes,
        "retention_days": body.retention_days,
    }
    with kube(api, check=check) as k:
        k.runtime_source = payload["runtime_source"]

        def report(phase):
            tasks.progress(ctx, phase=phase)
            ctx.info("Recovery: " + phase.replace("_", " "))

        k.report = report
        if body.action == "backup":
            tasks.progress(ctx, started=True)
            result = engine.backup(
                k, payload["plan"], root, settings.observability_recipient, str(ctx.params.review_id), scope
            )
        elif body.action == "restore":
            if spec.get("progress", {}).get("started"):
                raise InvalidStateError(
                    "Restore was already attempted. Inspect retained resources; "
                    "review a different fresh namespace instead of replaying writes."
                )
            result = restore_operation(ctx, k, body, payload, root, settings, project_id, operation_started)
        elif body.action == "verify":
            tasks.progress(ctx, started=True)
            selected(root, SimpleNamespace(organization_id=ctx.organization_id, project_id=project_id), body.backup_id)
            with tempfile.TemporaryDirectory(prefix="verify-", dir=root) as folder:
                bundle = engine.unpack(
                    root / (str(body.backup_id) + ".age"), Path(settings.observability_identity_file), Path(folder)
                )
                result = engine.verify_retained(
                    k,
                    bundle,
                    Path(folder),
                    body.namespace,
                    payload["node"],
                    payload["owner_review"],
                    payload["accepted"],
                    str(ctx.params.review_id),
                    datetime.fromisoformat(payload["restore_started_at"]).timestamp(),
                )
            result["restore_seconds"] = round(
                (datetime.now(UTC) - datetime.fromisoformat(payload["restore_started_at"])).total_seconds()
            )
            result.update(
                rpo_target_met=result["rpo_seconds"] <= body.rpo_hours * 3600,
                rto_target_met=result["restore_seconds"] <= body.rto_minutes * 60,
                original_restore_review=payload["owner_review"],
                includes_pauses=True,
            )
        elif body.action == "resume":
            engine.cleanup_helpers(k, body.namespace, payload["backup_review_id"])
            engine.resume(k, payload["plan"], payload["backup_review_id"])
            engine.wait(
                k,
                lambda: all(
                    d.get("status", {}).get("availableReplicas") == 1
                    for d in k.get("deployments", namespace=body.namespace)
                ),
            )
            stage = root / ("working-" + payload["backup_review_id"])
            if stage.exists() and not stage.is_symlink():
                shutil.rmtree(stage)
            result = {"status": "owned_source_pause_resumed", "backup_created": False}
        else:
            current = list(root.glob("*.json"))
            rows = [json.loads(p.read_text()) for p in current if p.stem != "index"]
            own = sorted(
                [r for r in rows if r.get("cluster_id") == str(ctx.params.cluster_id)],
                key=lambda r: r["data_at"],
                reverse=True,
            )
            if (
                not own
                or (datetime.now(UTC) - datetime.fromisoformat(own[0]["data_at"])).total_seconds()
                > body.rpo_hours * 3600
            ):
                raise InvalidStateError("A fresh recovery point is required before retention")
            protected = protected_points(own)
            for row in payload["expired"]:
                check()
                if row["id"] in protected:
                    raise InvalidStateError("Retention would remove a protected recovery point")
                current_row = next((r for r in own if r["id"] == row["id"]), None)
                if current_row:
                    group = [r for r in own if r.get("namespace", "") == current_row.get("namespace", "")]
                    if (
                        datetime.now(UTC) - datetime.fromisoformat(group[0]["data_at"])
                    ).total_seconds() > body.rpo_hours * 3600:
                        raise InvalidStateError("This namespace needs a fresh recovery point before expiry")
                path = root / (row["id"] + ".age")
                if path.exists():
                    if engine.file_hash(path) != row["sha256"]:
                        raise InvalidStateError("Recovery archive changed before expiry")
                    path.unlink()
                (root / (row["id"] + ".json")).unlink(missing_ok=True)
            result = {"expired": len(payload["expired"])}
    tasks.progress(ctx, finished=True, phase="complete")
    ctx.set_result(result)
    return result


def restore_operation(ctx, k, body, payload, root, settings, project_id, operation_started):
    """Review-bound plan, fresh admission, complete verification and partial diagnostics."""
    modern = payload.get("recovery_contract_version") == 2
    last_sample = float("-inf")
    snapshot: dict[str, Any] = {}
    names: dict[str, str] = {}
    effective = None
    if modern:
        from app.orchestration.models import Operation

        with ctx.db() as session:
            operation = session.get(Operation, ctx.operation_id)
            if operation and operation.started_at:
                # Include work performed by the runner before this function.
                operation_started = min(
                    operation_started,
                    time.monotonic() - max(0, (datetime.now(UTC) - operation.started_at).total_seconds()),
                )
        k.deadline = operation_started + min(1800, body.rto_minutes * 60)

    def capture(force=False):
        nonlocal last_sample, snapshot
        if not modern or not names or (not force and time.monotonic() - last_sample < 20):
            return
        engine.check_budget(k)
        last_sample = time.monotonic()
        snapshot = diagnostics.collect(k, body.namespace, body.node, names)
        tasks.progress(ctx, diagnostics=snapshot, elapsed_seconds=round(time.monotonic() - operation_started, 3))

    k.on_wait = capture
    try:
        selected(root, SimpleNamespace(organization_id=ctx.organization_id, project_id=project_id), body.backup_id)
        if (
            k.get("node", body.node)["metadata"]["uid"] != payload["node_uid"]
            or k.get("storageclass", body.storage_class)["metadata"]["uid"] != payload["storage_class_uid"]
        ):
            raise InvalidStateError("Replacement node or storage class changed")
        k.report("decrypting_recovery_point")
        with tempfile.TemporaryDirectory(prefix="restore-", dir=root) as folder:
            bundle = engine.unpack(
                root / (str(body.backup_id) + ".age"), Path(settings.observability_identity_file), Path(folder)
            )
            effective = planning.apply(bundle, body.grafana_settings)
            if modern:
                if engine.digest(effective["components"]["grafana"]["deployment"]) != payload["grafana_plan_sha256"]:
                    raise InvalidStateError("Reviewed Grafana restore plan changed; review again")
                k.report("checking_replacement_capacity")
                admission = planning.capacity(k, effective, body.node)
                tasks.progress(ctx, capacity=admission)
                names = {c: part["deployment"]["metadata"]["name"] for c, part in effective["components"].items()}
            tasks.progress(ctx, started=True)
            result = engine.restore(
                k,
                effective,
                Path(folder),
                body.namespace,
                body.node,
                body.storage_class,
                str(ctx.params.review_id),
                offline_grafana=body.offline_grafana,
                timeout_seconds=min(1800, body.rto_minutes * 60),
            )
            capture(force=True)
            engine.check_budget(k)
            result["restore_seconds"] = round(time.monotonic() - operation_started, 3)
            result["rpo_seconds"] = round(
                (datetime.now(UTC) - datetime.fromisoformat(bundle["data_at"])).total_seconds()
            )
            result.update(
                rpo_target_met=result["rpo_seconds"] <= body.rpo_hours * 3600,
                rto_target_met=result["restore_seconds"] <= body.rto_minutes * 60,
            )
            if modern:
                result.update(
                    diagnostics=snapshot,
                    grafana_settings=planning.describe(effective),
                    capacity=admission,
                    recovery_contract_version=2,
                )
            return result
    except Exception:
        # Do not issue privileged reads after revocation/deadline. Preserve the last
        # authorized snapshot; it remains available even when no result is committed.
        failed = {
            "status": "failed",
            "diagnostics": snapshot,
            "restore_seconds": round(time.monotonic() - operation_started, 3),
            "rto_target_met": False,
            "accepted_resources_retained": True,
        }
        tasks.progress(ctx, phase="failed", diagnostics=snapshot, elapsed_seconds=failed["restore_seconds"])
        ctx.set_result(failed)
        raise


def safe_execute(ctx):
    from app.core.errors import PlatformError
    from app.orchestration.workflow import StepFailedError

    try:
        return execute(ctx)
    except PlatformError as exc:
        raise StepFailedError(exc.message, code=exc.code) from None
    finally:
        api = getattr(ctx, "_reviewed_api", None)
        if api is not None:
            api.close()
            del ctx._reviewed_api


workflow_registry.register(
    WorkflowDefinition(
        type=WORKFLOW,
        title="Observability recovery",
        description="Reviewed encrypted cold archives and replacement storage.",
        params_model=tasks.ReviewedParams,
        plan=lambda _: [StepDefinition("recover", "Execute reviewed observability recovery", safe_execute)],
        target=lambda p: OperationTarget("cluster", str(p.cluster_id), p.cluster_name),
    )
)

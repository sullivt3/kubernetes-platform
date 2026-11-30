"""Reviewed CronJob snapshots and at-most-once Job creation with durable recovery."""

from __future__ import annotations

import copy
import hashlib
import json
import time
from datetime import UTC, datetime

from sqlalchemy import select

from app.core.errors import ConflictError, InvalidStateError, NotFoundError, ValidationFailedError
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.modules.kubernetes.custom_resources import fingerprint, request

OWNER = "kplatform.io/workflow-job"
MARKER = "kplatform.io/workflow-step"
SOURCE = "kplatform.io/source-cronjob-uid"
UID_LABELS = ("controller-uid", "batch.kubernetes.io/controller-uid")
NAME_LABELS = ("job-name", "batch.kubernetes.io/job-name")


def template_hash(source):
    return hashlib.sha256(json.dumps(source["spec"]["jobTemplate"], sort_keys=True).encode()).hexdigest()


def template(source):
    if source["metadata"].get("deletionTimestamp"):
        raise InvalidStateError("CronJob is being deleted")
    value = source.get("spec", {}).get("jobTemplate") or {}
    spec = value.get("spec") or {}
    if not spec.get("template") or not spec["template"].get("spec", {}).get("containers"):
        raise ValidationFailedError("CronJob needs a complete Job pod template")
    if (
        spec.get("manualSelector")
        or spec.get("selector") is not None
        or spec.get("suspend")
        or spec.get("managedBy") not in {None, "kubernetes.io/job-controller"}
        or spec.get("completionMode") not in {None, "NonIndexed"}
        or spec.get("backoffLimitPerIndex") is not None
        or spec.get("successPolicy") is not None
    ):
        raise ValidationFailedError(
            "Use a non-suspended, non-indexed Job template with automatic selectors and the standard controller"
        )
    pod_labels = spec["template"].get("metadata", {}).get("labels") or {}
    meta = value.get("metadata") or {}
    if (
        set(pod_labels) & set((*UID_LABELS, *NAME_LABELS))
        or OWNER in (meta.get("labels") or {})
        or {MARKER, SOURCE} & set(meta.get("annotations") or {})
    ):
        raise ValidationFailedError("Job template contains reserved workflow or controller ownership metadata")
    if source.get("spec", {}).get("concurrencyPolicy", "Allow") not in {"Allow", "Forbid", "Replace"}:
        raise ValidationFailedError("Unsupported CronJob concurrency policy")
    return value


def public_source(source):
    value = template(source)
    spec = value["spec"]
    return {
        "cronjob_uid": source["metadata"]["uid"],
        "schedule_suspended": bool(source["spec"].get("suspend")),
        "concurrency_policy": source["spec"].get("concurrencyPolicy", "Allow"),
        "successful_history_limit": source["spec"].get("successfulJobsHistoryLimit", 3),
        "failed_history_limit": source["spec"].get("failedJobsHistoryLimit", 1),
        "parallelism": spec.get("parallelism", 1),
        "completions": spec.get("completions"),
        "backoff_limit": spec.get("backoffLimit", 6),
        "active_deadline_seconds": spec.get("activeDeadlineSeconds"),
        "ttl_seconds_after_finished": spec.get("ttlSecondsAfterFinished"),
    }


def optional(api, path):
    try:
        return request(api, "GET", path)
    except NotFoundError:
        return None


def check_active(api, source):
    if source["spec"].get("concurrencyPolicy", "Allow") == "Allow":
        return
    namespace = source["metadata"]["namespace"]
    result = request(api, "GET", f"/apis/batch/v1/namespaces/{namespace}/jobs", params={"limit": 1000})
    if result.get("metadata", {}).get("continue") or len(result.get("items", [])) > 1000:
        raise InvalidStateError("Active Job inventory is incomplete")
    for job in result.get("items", []):
        owner = any(
            o.get("uid") == source["metadata"]["uid"]
            and o.get("controller") is True
            and o.get("kind") == "CronJob"
            and o.get("apiVersion") == "batch/v1"
            for o in job["metadata"].get("ownerReferences", [])
        )
        terminal = any(
            c.get("type") in {"Complete", "Failed"} and c.get("status") == "True"
            for c in job.get("status", {}).get("conditions", [])
        )
        if owner and not terminal:
            raise ConflictError("An existing CronJob-owned Job is active; no Job will be replaced")


def canonical(job):
    """Ignore only selector/label values proven to be generated for this Job UID/name."""
    value = copy.deepcopy(job)
    meta = value["metadata"]
    uid = meta.get("uid")
    spec = value["spec"]
    selector = spec.get("selector")
    if selector:
        labels = selector.get("matchLabels") or {}
        if (
            not uid
            or set(selector) - {"matchLabels", "matchExpressions"}
            or selector.get("matchExpressions")
            or not labels
            or set(labels) - set(UID_LABELS)
            or any(v != uid for v in labels.values())
        ):
            raise InvalidStateError("Job selector is not generated for its own UID")
        spec.pop("selector")
    pod_meta = spec["template"].get("metadata") or {}
    labels = pod_meta.get("labels") or {}
    for key in UID_LABELS:
        if key in labels:
            if not uid or labels[key] != uid:
                raise InvalidStateError("Job pod ownership label changed")
            labels.pop(key)
    for key in NAME_LABELS:
        if key in labels:
            if labels[key] != meta["name"]:
                raise InvalidStateError("Job pod name label changed")
            labels.pop(key)
    if not labels:
        pod_meta.pop("labels", None)
    return fingerprint(value)


def defaulted_request(desired, planned):
    """Pin only standard Job defaults, refusing other admission changes."""
    result = copy.deepcopy(desired)
    spec = result["spec"]
    defaults = {
        "parallelism": 1,
        "backoffLimit": 6,
        "completionMode": "NonIndexed",
        "suspend": False,
        "manualSelector": False,
        "podReplacementPolicy": "Failed" if spec.get("podFailurePolicy") else "TerminatingOrFailed",
        "managedBy": "kubernetes.io/job-controller",
    }
    if spec.get("parallelism") is None and spec.get("completions") is None:
        defaults["completions"] = 1
    for key, expected in defaults.items():
        if key not in spec and key in planned["spec"] and planned["spec"][key] == expected:
            spec[key] = expected
    if canonical(result) != canonical(planned):
        raise InvalidStateError("Job admission changes the reviewed template beyond standard controller defaults")
    return result


def prepare(api, step, source, marker):
    from app.modules.custom_workflows import service as wf

    value = template(source)
    check_active(api, source)
    owner = hashlib.sha256(marker.encode()).hexdigest()[:32]
    name = "kwf-" + owner
    collection = f"/apis/batch/v1/namespaces/{step.namespace}/jobs"
    path = collection + "/" + name
    if optional(api, path) is not None:
        raise ConflictError("The planned Job name is already occupied; review again")
    meta = value.get("metadata") or {}
    desired = {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "name": name,
            "namespace": step.namespace,
            "labels": {**(meta.get("labels") or {}), OWNER: owner},
            "annotations": {**(meta.get("annotations") or {}), MARKER: marker, SOURCE: source["metadata"]["uid"]},
            "ownerReferences": [
                {
                    "apiVersion": "batch/v1",
                    "kind": "CronJob",
                    "name": step.name,
                    "uid": source["metadata"]["uid"],
                    "controller": True,
                }
            ],
        },
        "spec": copy.deepcopy(value["spec"]),
    }
    planned = request(api, "POST", collection, body=desired, params={"dryRun": "All", "fieldValidation": "Strict"})
    desired = defaulted_request(desired, planned)
    return {
        "source_template_hash": template_hash(source),
        "job_run": {
            "name": name,
            "path": path,
            "collection": collection,
            "marker": marker,
            "desired": desired,
            "after": canonical(planned),
            "source_before": wf.mutation_fingerprint(source),
        },
    }, source


def public_runs(items):
    runs: list[dict[str, str]] = []
    for item in items:
        if item.get("job_run") and item["job_run"]["name"] not in [v["job_name"] for v in runs]:
            runs.append(
                {"job_name": item["job_run"]["name"], "namespace": item["job_run"]["desired"]["metadata"]["namespace"]}
            )
    return {"job_runs": runs} if runs else {}


def _record(ctx, run, *, updates=None, expected_uid=None):
    key = "job-run-" + ctx.step_key
    with ctx.db() as session:
        row = session.scalar(
            select(CustomResourceReview).where(CustomResourceReview.id == ctx.params.review_id).with_for_update()
        )
        if row is None or row.specification.get("category") != "custom_workflow":
            raise InvalidStateError("Job review no longer exists")
        progress = dict(row.specification.get("progress", {}))
        old = progress.get(key)
        fresh = old is None
        if old and (old.get("name") != run["name"] or old.get("marker") != run["marker"]):
            raise InvalidStateError("Persisted Job identity does not match its review")
        record = (
            dict(old)
            if old
            else {
                "name": run["name"],
                "marker": run["marker"],
                "state": "creating",
                "started_at": datetime.now(UTC).isoformat(),
            }
        )
        if expected_uid and record.get("uid") not in {None, expected_uid}:
            raise InvalidStateError("Job UID changed after acceptance")
        if record["state"] not in {"completed", "failed"} and updates:
            record.update(updates)
        progress[key] = record
        row.specification = {**row.specification, "progress": progress}
    return record, fresh


def validate_job(job, run, record):
    if (
        job["metadata"].get("deletionTimestamp")
        or (record.get("uid") and job["metadata"]["uid"] != record["uid"])
        or canonical(job) != run["after"]
    ):
        raise InvalidStateError("The reviewed Job was replaced, removed or changed")


def execute(ctx, api, payload, item, step):
    from app.modules.custom_workflows import service as wf
    from app.modules.kubernetes import reviewed_operations as tasks

    run = item["job_run"]
    record, fresh = _record(ctx, run)
    if record["state"] == "completed":
        return record["result"]
    if record["state"] == "failed":
        raise InvalidStateError("The accepted Job failed; a new run requires a new review")
    job = optional(api, run["path"])
    if job is None:
        if not fresh:
            raise InvalidStateError("Job creation was attempted but the Job is absent; refusing to create a duplicate")
        source = request(api, "GET", item["path"])
        if (
            source["metadata"]["uid"] != item["uid"]
            or source["metadata"].get("deletionTimestamp")
            or wf.mutation_fingerprint(source) != run["source_before"]
        ):
            raise ConflictError("CronJob changed after review")
        check_active(api, source)
        planned = request(
            api, "POST", run["collection"], body=run["desired"], params={"dryRun": "All", "fieldValidation": "Strict"}
        )
        if canonical(planned) != run["after"]:
            raise ConflictError("Job admission changed after review")
        tasks.access(ctx, "custom_workflow")
        wf.guard(ctx, payload)
        source = request(api, "GET", item["path"])
        if source["metadata"]["uid"] != item["uid"] or wf.mutation_fingerprint(source) != run["source_before"]:
            raise ConflictError("CronJob changed before creation")
        check_active(api, source)
        job = request(api, "POST", run["collection"], body=run["desired"], params={"fieldValidation": "Strict"})
    validate_job(job, run, record)
    record, _ = _record(
        ctx, run, expected_uid=job["metadata"]["uid"], updates={"uid": job["metadata"]["uid"], "state": "accepted"}
    )
    while True:
        tasks.access(ctx, "custom_workflow")
        wf.guard(ctx, payload)
        validate_job(job, run, record)
        status = job.get("status") or {}
        conditions = {c.get("type"): c.get("status") for c in status.get("conditions", [])}
        if conditions.get("Failed") == "True":
            _record(ctx, run, expected_uid=record["uid"], updates={"state": "failed"})
            raise InvalidStateError("The accepted Job failed")
        if conditions.get("Complete") == "True" and not status.get("active") and not status.get("terminating"):
            result = {"accepted": True, "completed": True, "job_name": run["name"], "uid": record["uid"]}
            _record(ctx, run, expected_uid=record["uid"], updates={"state": "completed", "result": result})
            return result
        if (datetime.now(UTC) - datetime.fromisoformat(record["started_at"])).total_seconds() >= step.timeout_seconds:
            raise InvalidStateError("Job completion timed out; the accepted Job is retained")
        time.sleep(1)
        job = optional(api, run["path"])
        if job is None:
            raise InvalidStateError("The accepted Job disappeared; it will not be recreated")

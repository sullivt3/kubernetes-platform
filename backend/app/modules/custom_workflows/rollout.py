"""Reviewed Deployment undo with pinned history and content-guarded readiness."""

from __future__ import annotations

import copy
import hashlib
import json
import time
from datetime import UTC, datetime

from app.core.errors import ConflictError, InvalidStateError, ValidationFailedError
from app.modules.kubernetes.custom_resources import request
from app.modules.workloads.summaries import deployment_rollout

REVISION = "deployment.kubernetes.io/revision"
MAX_HISTORY = 1000


def revision(obj):
    value = (obj.get("metadata", {}).get("annotations") or {}).get(REVISION, "")
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal() or len(value) > 10:
        return None
    number = int(value)
    return number if 1 <= number <= 1000000000 else None


def template(obj):
    value = copy.deepcopy((obj.get("spec") or {}).get("template"))
    if not isinstance(value, dict) or not isinstance(value.get("spec"), dict):
        raise InvalidStateError("A retained ReplicaSet pod template is required")
    (value.get("metadata", {}).get("labels") or {}).pop("pod-template-hash", None)
    return value


def template_hash(obj):
    value = template(obj)
    meta = value.get("metadata", {})
    if meta.get("creationTimestamp") is None:
        meta.pop("creationTimestamp", None)
    for key in ("labels", "annotations"):
        if meta.get(key) == {}:
            meta.pop(key)
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def fingerprint(obj):
    from app.modules.custom_workflows import service as wf

    value = copy.deepcopy(obj)
    if value.get("kind") == "Deployment":
        annotations = value.get("metadata", {}).get("annotations") or {}
        annotations.pop(REVISION, None)
        if not annotations:
            value.get("metadata", {}).pop("annotations", None)
    return wf.mutation_fingerprint(value)


def preserve_revision(desired, live):
    if live.get("kind") != "Deployment":
        return
    current = live.get("metadata", {}).get("annotations") or {}
    annotations = desired["metadata"].setdefault("annotations", {})
    if REVISION in current:
        annotations[REVISION] = current[REVISION]
    else:
        annotations.pop(REVISION, None)


def owned(rs, deployment):
    return any(
        o.get("apiVersion") == "apps/v1"
        and o.get("kind") == "Deployment"
        and o.get("name") == deployment["metadata"]["name"]
        and o.get("uid") == deployment["metadata"]["uid"]
        and o.get("controller") is True
        for o in rs.get("metadata", {}).get("ownerReferences", [])
    )


def history(api, deployment):
    namespace = deployment["metadata"]["namespace"]
    page = request(api, "GET", f"/apis/apps/v1/namespaces/{namespace}/replicasets", params={"limit": MAX_HISTORY})
    if page.get("metadata", {}).get("continue") or len(page.get("items", [])) > MAX_HISTORY:
        raise InvalidStateError("ReplicaSet history exceeds 1,000 objects; narrow the namespace")
    sets = [
        rs
        for rs in page.get("items", [])
        if owned(rs, deployment) and not rs.get("metadata", {}).get("deletionTimestamp") and revision(rs) is not None
    ]
    revisions = [revision(rs) for rs in sets]
    if len(set(revisions)) != len(revisions):
        raise InvalidStateError("Deployment history has ambiguous revision numbers")
    return sorted(sets, key=lambda rs: revision(rs) or 0, reverse=True)


def public_history(api, deployment):
    current = revision(deployment)
    paused = bool(deployment.get("spec", {}).get("paused"))
    return {
        "deployment_uid": deployment["metadata"]["uid"],
        "current_revision": current,
        "paused": paused,
        "revisions": [
            {
                "revision": revision(rs),
                "replicaset": rs["metadata"]["name"],
                "rollback_available": not paused
                and current is not None
                and revision(rs) < current
                and template_hash(rs) != template_hash(deployment),
            }
            for rs in history(api, deployment)
        ],
    }


def select_source(api, step, live):
    if live.get("spec", {}).get("paused"):
        raise InvalidStateError("Resume the Deployment before reviewing rollout undo")
    current = revision(live)
    if current is None or step.revision >= current:
        raise ValidationFailedError("Choose an explicit retained revision older than the current Deployment revision")
    source = next((rs for rs in history(api, live) if revision(rs) == step.revision), None)
    if source is None or template_hash(source) == template_hash(live):
        raise InvalidStateError("A distinct retained previous revision is required")
    return source


def source_binding(source, deployment):
    meta = source["metadata"]
    return {
        "path": f"/apis/apps/v1/namespaces/{meta['namespace']}/replicasets/{meta['name']}",
        "uid": meta["uid"],
        "revision": revision(source),
        "template_hash": template_hash(source),
        "deployment_name": deployment["metadata"]["name"],
        "deployment_uid": deployment["metadata"]["uid"],
    }


def check_source(api, binding):
    rs = request(api, "GET", binding["path"])
    deployment = {"metadata": {"name": binding["deployment_name"], "uid": binding["deployment_uid"]}}
    if (
        rs["metadata"].get("uid") != binding["uid"]
        or rs["metadata"].get("deletionTimestamp")
        or not owned(rs, deployment)
        or revision(rs) != binding["revision"]
        or template_hash(rs) != binding["template_hash"]
    ):
        raise ConflictError("Reviewed Deployment history changed; review again")


def wait_ready(ctx, api, payload, spec, item, step, live):
    from app.modules.custom_workflows import service as wf
    from app.modules.kubernetes import reviewed_operations as tasks

    updating = step.action == "resource.set_image"
    label = "Image update" if updating else "Rollback"
    key = ("image-wait-" if updating else "undo-wait-") + ctx.step_key
    started = spec.get("progress", {}).get(key) or datetime.now(UTC).isoformat()
    tasks.progress(ctx, **{key: started})
    while True:
        ctx.check_cancelled()
        wf.guard(ctx, payload)
        if live["metadata"]["uid"] != item["uid"] or live["metadata"].get("deletionTimestamp"):
            raise InvalidStateError(label + " target was replaced or removed")
        if fingerprint(live) != item["after"]:
            raise ConflictError("Deployment changed while verifying the reviewed rollout")
        observed = live.get("status", {}).get("observedGeneration", 0)
        generation = live["metadata"].get("generation", 1)
        # Failure conditions from the previous rollout are stale until the
        # controller has observed this accepted template generation.
        state = deployment_rollout(live)["state"] if observed >= generation else "progressing"
        if state == "complete":
            details = (
                {"container": step.container, "image": step.image} if updating else {"rolled_back_to": step.revision}
            )
            return {"accepted": True, "ready": True, **details, "uid": item["uid"]}
        if state in {"failed", "paused"}:
            raise InvalidStateError(label + " rollout failed or was paused; accepted changes remain")
        if (datetime.now(UTC) - datetime.fromisoformat(started)).total_seconds() >= step.timeout_seconds:
            raise InvalidStateError(label + " readiness timed out; accepted changes remain")
        time.sleep(1)
        api, payload, _ = tasks.access(ctx, "custom_workflow")
        live = request(api, "GET", item["path"])

"""Bounded branch planning and durable decisions over reviewed action variants."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from pydantic import TypeAdapter
from sqlalchemy import select

from app.core.errors import InvalidStateError, ValidationFailedError
from app.modules.custom_workflows.conditions import (
    RESULT_FIELDS,
    UNKNOWN,
    Condition,
    count_regions,
    possibilities,
    refine,
    successful_result,
)
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.orchestration.models import OperationStatus
from app.orchestration.workflow import StepSkipped

CONDITION = TypeAdapter(Condition)
MAX_PATHS = 32
MAX_REGIONS = 128
MAX_DRY_RUNS = 128
MAX_PLAN_BYTES = 4 * 1024 * 1024


def plan(api, doc, concrete, inputs):
    from app.modules.custom_workflows import service as wf

    states: list[dict[str, Any]] = [{"trace": [], "snapshots": {}, "results": {}, "worlds": [{}]}]
    counts = count_regions(doc.steps)
    baselines, checked = {}, set()
    steps, summaries = [], []
    nonce = uuid.uuid4().hex
    deadline = time.monotonic() + 30
    dry_runs, size = 0, 0
    for index, (template, step) in enumerate(zip(doc.steps, concrete, strict=True)):
        identifier = template.id or "step-" + str(index + 1)
        variants: list[dict[str, Any]] = []
        next_states: list[dict[str, Any]] = []
        for state in states:
            try:
                choices = refine(template.when, inputs, state["results"], state["worlds"], counts, MAX_REGIONS)
            except ValueError:
                raise ValidationFailedError("Branch review exceeds 128 symbolic regions; simplify conditions") from None
            for run in sorted(choices):
                if len(next_states) >= MAX_PATHS:
                    raise ValidationFailedError("Branch review exceeds 32 possible paths; simplify the conditions")
                if time.monotonic() > deadline:
                    raise InvalidStateError("Branch review planning budget exceeded; simplify or retry")
                variant = {"requires": state["trace"], "run": run}
                following: dict[str, Any] = {
                    "trace": [*state["trace"], run],
                    "snapshots": dict(state["snapshots"]),
                    "results": dict(state["results"]),
                    "worlds": choices[run],
                }
                if not run:
                    following["results"][identifier] = {"status": "skipped"}
                else:
                    if step.action == "cluster.check":
                        if index not in checked:
                            wf.check_cluster(api)
                            checked.add(index)
                    else:
                        path = wf.path_for(step)
                        if path not in baselines:
                            baselines[path] = wf.request(api, "GET", path)
                        live = state["snapshots"].get(path) or baselines[path]
                        if live["metadata"].get("deletionTimestamp"):
                            raise InvalidStateError("A possible branch target is being deleted")
                        variant.update(path=path, uid=live["metadata"]["uid"], before=wf.fingerprint(live))
                        if step.action in {
                            "resource.scale",
                            "resource.restart",
                            "resource.rollout_undo",
                            "resource.set_image",
                            "resource.run_job",
                        }:
                            dry_runs += 1
                            if dry_runs > MAX_DRY_RUNS:
                                raise ValidationFailedError(
                                    "Branch review exceeds 128 mutation variants; simplify the workflow"
                                )
                            prepared, planned = wf.prepare_mutation(api, step, live, nonce + ":" + str(index))
                            variant.update(prepared)
                            following["snapshots"][path] = planned
                    following["results"][identifier] = {
                        "status": "completed",
                        **{
                            field: UNKNOWN if kind == "integer" else True
                            for field, kind in RESULT_FIELDS[step.action].items()
                        },
                    }
                size += len(json.dumps(variant).encode())
                if size > MAX_PLAN_BYTES:
                    raise ValidationFailedError("Encrypted branch plan exceeds 4 MiB; reduce targets or branching")
                variants.append(variant)
                next_states.append(following)
                if sum(len(s["worlds"]) for s in next_states) > MAX_REGIONS:
                    raise ValidationFailedError("Branch review exceeds 128 symbolic regions; simplify conditions")
        steps.append(
            {
                "id": identifier,
                "step": step.model_dump(),
                "when": template.when.model_dump(exclude_none=True) if template.when else None,
                "variants": variants,
            }
        )
        choices = {v["run"] for v in variants}
        summaries.append(
            {
                "position": index + 1,
                "step_id": identifier,
                **step.model_dump(),
                **wf.images.public_changes(variants),
                **wf.jobs.public_runs(variants),
                "when": steps[-1]["when"],
                "branch_preview": "runtime" if len(choices) > 1 else "will_run" if True in choices else "will_skip",
            }
        )
        states = next_states
    return steps, summaries, len(states)


def journal(spec):
    return spec.get("progress", {}).get("branches", {})


def _record(ctx, index, selected, result=None):
    """A decision is durable before work. Completion can never change that decision."""
    ctx.check_cancelled()
    with ctx.db() as session:
        row = session.scalar(
            select(CustomResourceReview).where(CustomResourceReview.id == ctx.params.review_id).with_for_update()
        )
        if row is None or row.specification.get("category") != "custom_workflow":
            raise InvalidStateError("Branch review no longer exists")
        progress = dict(row.specification.get("progress", {}))
        records = dict(progress.get("branches", {}))
        previous = records.get(str(index))
        if previous and any(previous.get(key) != selected[key] for key in ("id", "decision", "trace")):
            raise InvalidStateError("Persisted branch decision differs from the reviewed path")
        if previous and previous["state"] in {"completed", "skipped"}:
            return previous
        record = {**selected, "state": "pending"} if previous is None else dict(previous)
        if result is not None:
            record.update(state="completed" if selected["decision"] else "skipped", result=result)
        records[str(index)] = record
        row.specification = {**row.specification, "progress": {**progress, "branches": records}}
    return record


def result_summary(summary, records):
    total = len(summary["steps"])
    entries = [records.get(str(i), {}) for i in range(total)]
    if not all(e.get("state") in {"completed", "skipped"} for e in entries):
        raise InvalidStateError("Branch journal is incomplete")
    return {
        "completed_steps": sum(e["state"] == "completed" for e in entries),
        "skipped_steps": sum(e["state"] == "skipped" for e in entries),
        "total_steps": total,
        "status": "Completed",
    }


def execute(ctx, api, payload, spec, index):
    from app.modules.custom_workflows import service as wf
    from app.modules.custom_workflows.inputs import Step

    entry = payload["steps"][index]
    records = journal(spec)
    prefix = []
    results = {}
    for previous in range(index):
        stored = records.get(str(previous), {})
        if stored.get("state") not in {"completed", "skipped"} or type(stored.get("decision")) is not bool:
            raise InvalidStateError("Earlier branch checkpoint is missing")
        prefix.append(stored["decision"])
        results[payload["steps"][previous]["id"]] = stored["result"]
    recorded = records.get(str(index))
    if recorded:
        decision = recorded["decision"]
        if type(decision) is not bool or recorded["trace"] != prefix or recorded["id"] != entry["id"]:
            raise InvalidStateError("Branch checkpoint no longer matches its reviewed path")
    else:
        condition = CONDITION.validate_python(entry["when"]) if entry["when"] is not None else None
        choices = possibilities(condition, payload["inputs"], results)
        if len(choices) != 1:
            raise InvalidStateError("Runtime branch result was not concrete")
        decision = choices.pop()
    variants = [v for v in entry["variants"] if v["requires"] == prefix and v["run"] is decision]
    if len(variants) != 1:
        raise InvalidStateError("This execution path was not reviewed")
    selected = {"id": entry["id"], "decision": decision, "trace": prefix}
    wf.guard(ctx, payload)
    record = _record(ctx, index, selected)
    if record["state"] == "pending":
        if not decision:
            result = {"status": "skipped"}
        else:
            step = Step.model_validate(entry["step"])
            raw = wf.perform_step(ctx, api, payload, spec, variants[0], step)
            result = successful_result(step.action, raw)
        wf.guard(ctx, payload)
        record = _record(ctx, index, selected, result)
    if index == ctx.params.step_count - 1:
        updated = {**records, str(index): record}
        ctx.set_result(result_summary(spec["summary"], updated))
    if record["state"] == "skipped":
        raise StepSkipped(record["result"])
    return record["result"]


def on_status(session, operation):
    """Restore final counts even after a crash between last checkpoint and finish."""
    if operation.status != OperationStatus.SUCCEEDED:
        return
    row = session.get(CustomResourceReview, uuid.UUID(operation.params["review_id"]))
    if row is None or row.organization_id != operation.organization_id or row.project_id != operation.project_id:
        return
    if row.specification.get("category") == "custom_workflow" and row.specification["summary"].get("branching"):
        operation.result = result_summary(row.specification["summary"], journal(row.specification))


def public_execution(row, operation_status=None):
    summary = row.specification.get("summary", {})
    if not summary.get("branching"):
        return None
    records = journal(row.specification)
    viewed = []
    for index, step in enumerate(summary["steps"]):
        record = records.get(str(index), {})
        viewed.append(
            {
                "id": step["step_id"],
                "position": index + 1,
                "state": record.get("state", "not_started"),
                "decision": record.get("decision"),
                "result": record.get("result"),
            }
        )
    return {"operation_status": operation_status, "steps": viewed}

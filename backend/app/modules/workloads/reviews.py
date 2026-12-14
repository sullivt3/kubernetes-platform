"""Actor/context-bound, encrypted reviews for the user-facing YAML apply path.

Uses the existing review store with its own category; internal installer apply
remains separate. Persisted summaries/results contain metadata and field paths,
never supplied values or raw Kubernetes errors.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import time
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

import yaml
from sqlalchemy import select

from app.core.errors import (
    ConfirmationRequiredError,
    ConflictError,
    InvalidStateError,
    NotFoundError,
    PermissionDeniedError,
    PlatformError,
    ValidationFailedError,
)
from app.core.secrets import SealedSecret
from app.modules.auditing import service as audit
from app.modules.credentials.models import Credential
from app.modules.infrastructure.models import ProviderConnection
from app.modules.kubernetes import apply as ka
from app.modules.kubernetes import client as kc
from app.modules.kubernetes import rejections
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.modules.kubernetes.reserved import check_manifest
from app.modules.organizations.policy import require
from app.modules.workloads.kinds import KINDS
from app.modules.workloads.summaries import REDACTED, clean_for_edit

Obj = dict[str, Any]
CATEGORY = "workload.apply"
MAX_BYTES = 2 * 1024 * 1024
NAME = re.compile(r"[a-z0-9](?:[-a-z0-9.]{0,251}[a-z0-9])?\Z")
NS = re.compile(r"[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?\Z")
WRITABLE = {(kind.api_version, kind.kind) for kind in KINDS.values() if kind.deletable}
WRITABLE |= {("v1", "Namespace"), ("autoscaling/v2", "HorizontalPodAutoscaler"), ("policy/v1", "PodDisruptionBudget")}

# Preserve explicitly registered networking/storage capabilities (including Gateway
# API types). Unclassified CRDs still require their dedicated guarded workflow.
SUPPORTED_VERSIONS = {version for version, _kind in WRITABLE}


def utcnow() -> datetime:
    return datetime.now(UTC)


def clock() -> float:
    return time.monotonic()


class ReviewDeadlineExceeded(InvalidStateError):
    code = "workload_deadline_exceeded"


class BudgetAPI:
    """Stop dispatching after 30 seconds; bound each outstanding read timeout."""

    def __init__(self, api: kc.ClusterAPI, seconds: float = 30):
        self.api = api
        self.deadline = clock() + seconds

    def request(self, method: str, path: str, **kwargs: Any) -> tuple[int, bytes]:
        remaining = self.deadline - clock()
        if remaining <= 0:
            raise ReviewDeadlineExceeded("Request budget exhausted; inspect results, split the batch and review again")
        kwargs["timeout"] = min(kwargs.get("timeout") or 10, remaining)
        return self.api.request(method, path, **kwargs)

    def close(self) -> None:
        pass


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def stamp(obj: Obj | None) -> Obj | None:
    if obj is None:
        return None
    meta = obj.get("metadata") or {}
    if not meta.get("uid") or not meta.get("resourceVersion"):
        raise InvalidStateError("Kubernetes did not return target UID/resourceVersion; refresh before reviewing")
    return {"uid": meta["uid"], "resourceVersion": meta["resourceVersion"]}


def connection_stamp(service: Any, cluster: Any) -> str:
    credential = service.session.get(Credential, cluster.access_credential_id, populate_existing=True)
    provider = (
        service.session.get(ProviderConnection, cluster.provider_connection_id, populate_existing=True)
        if cluster.provider_connection_id
        else None
    )
    provider_credential = (
        service.session.get(Credential, provider.credential_id, populate_existing=True)
        if provider and provider.credential_id
        else None
    )
    return digest(
        [
            str(cluster.access_credential_id),
            cluster.kubeconfig_context,
            cluster.api_server_override,
            cluster.tls_server_name,
            str(cluster.provider_connection_id),
            [credential.key_id, hashlib.sha256(credential.ciphertext).hexdigest()] if credential else None,
            [provider.config, str(provider.credential_id)] if provider else None,
            [provider_credential.key_id, hashlib.sha256(provider_credential.ciphertext).hexdigest()]
            if provider_credential
            else None,
        ]
    )


def safe_key(key: Any) -> str:
    """A map key fit for messages and paths; others may themselves contain sensitive material."""
    return str(key) if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,127}", str(key)) else "[key]"


def secret_names(keys: Iterable[str]) -> str:
    names = sorted({safe_key(key) for key in keys})
    return ", ".join(names[:10]) + (" and more" if len(names) > 10 else "")


def merge_secret_keys(desired: Obj, live: Obj | None, choices: Obj) -> Obj:
    """Apply explicit per-key choices for editing one existing Secret.

    The browser never holds existing values, so a kept key is filled in here from the live
    object (inside the sealed review); a deleted key is simply not sent. Every existing key
    needs a choice, so a stale or partial form cannot remove one silently.
    """
    if live is None:
        raise ConflictError("The Secret no longer exists; refresh its details and review again")
    live_data = live.get("data") or {}
    keep, remove = set(choices["keep"]), set(choices["remove"])
    supplied = set(desired.get("data") or {}) | set(desired.get("stringData") or {})
    if keep & remove or (keep | remove) & supplied:
        raise ValidationFailedError("Each Secret key can be kept, replaced or deleted, not more than one")
    if (keep | remove) - set(live_data):
        raise ConflictError(
            f"Secret key(s) {secret_names((keep | remove) - set(live_data))} no longer exist; refresh and review again"
        )
    undecided = set(live_data) - keep - remove - supplied
    if undecided:
        raise ValidationFailedError(
            f"Choose keep, replace or delete for every existing Secret key; missing: {secret_names(undecided)}"
        )
    result = copy.deepcopy(desired)
    result["data"] = {**{key: live_data[key] for key in sorted(keep)}, **(desired.get("data") or {})}
    return result


def check_secret_plan(planned: Obj, live: Obj | None, choices: Obj) -> None:
    """Refuse a review whose dry run would keep a deleted key or alter a kept one."""
    planned_data, live_data = planned.get("data") or {}, (live or {}).get("data") or {}
    lingering = set(choices["remove"]) & set(planned_data)
    if lingering:
        raise ValidationFailedError(
            f"Kubernetes would keep deleted Secret key(s) {secret_names(lingering)}: another field manager owns "
            "them, so server-side apply cannot remove them. Resolve their ownership (for example with the tool "
            "that created them) and review again."
        )
    if any(planned_data.get(key) != live_data.get(key) for key in choices["keep"]):
        raise ValidationFailedError("Admission changed a kept Secret value; values withheld. Review the Secret again")


def fields(before: Any, after: Any, path: str = "", depth: int = 0) -> list[str]:
    """Bounded changed field paths, with no scalar values (including admission)."""
    if before == after:
        return []
    if depth >= 16 or not isinstance(before, dict) or not isinstance(after, dict):
        return ["change " + (path or "/")]
    result: list[str] = []
    for key in sorted(before.keys() | after.keys()):
        # User-controlled map keys may themselves contain sensitive material.
        child_path = f"{path}/{safe_key(key)}"
        if key not in before:
            result.append("add " + child_path)
        elif key not in after:
            result.append("remove " + child_path)
        else:
            result.extend(fields(before[key], after[key], child_path, depth + 1))
        if len(result) >= 100:
            return [*result[:100], "[additional fields omitted]"]
    return result


def parse(text: str, namespace: str, *, check_writable: bool = True) -> list[Obj]:
    """Bounded, policy-checked manifest parsing.

    ``check_writable=False`` is only for callers that verified the target type themselves
    (the explorer's served, established CRD instances); every other safeguard still applies.
    """
    try:
        encoded_length = len(text.encode())
    except UnicodeError:
        raise ValidationFailedError("Manifest must contain valid UTF-8 text") from None
    if len(text) > 2_000_000 or encoded_length > MAX_BYTES:
        raise ValidationFailedError("Manifest exceeds the 2 MiB / 2,000,000-character limit")
    if not NS.fullmatch(namespace):
        raise ValidationFailedError("Choose a valid default namespace")
    objects: list[Obj] = []
    try:
        for count, doc in enumerate(yaml.safe_load_all(text), 1):
            if count > 50:
                raise ValidationFailedError("At most 50 YAML documents are supported per review")
            if doc is None:
                continue
            if not isinstance(doc, dict):
                raise ValidationFailedError("Manifest documents must be objects")
            if str(doc.get("kind", "")).endswith("List") and isinstance(doc.get("items"), list):
                objects.extend(doc["items"])
            else:
                objects.append(doc)
            if len(objects) > 50:
                raise ValidationFailedError("At most 50 objects are supported per review")
    except (yaml.YAMLError, ValueError, TypeError, RecursionError):
        raise ValidationFailedError("Manifest is not valid YAML; parser values withheld") from None
    if not objects:
        raise ValidationFailedError("The manifest contains no objects")
    # Reject cycles, unusual mapping keys and alias expansion before serialization.
    budget = [100_000]

    def bounded(value: Any, ancestors: frozenset[int] = frozenset(), depth: int = 0) -> None:
        budget[0] -= 1
        if budget[0] < 0 or depth > 64 or id(value) in ancestors:
            raise ValidationFailedError("Manifest structure exceeds supported limits")
        if isinstance(value, (dict, list)):
            nested = ancestors | {id(value)}
            values: Iterable[Any]
            if isinstance(value, dict):
                if not all(isinstance(k, str) for k in value):
                    raise ValidationFailedError("Manifest keys must be strings")
                values = value.values()
            else:
                values = value
            for child in values:
                bounded(child, nested, depth + 1)
        elif isinstance(value, float) and not math.isfinite(value):
            raise ValidationFailedError("Manifest numbers must be finite")
        elif value is not None and not isinstance(value, (str, int, float, bool)):
            raise ValidationFailedError("Manifest values must be JSON-compatible")

    bounded(objects)
    if len(json.dumps(objects).encode()) > MAX_BYTES * 2:
        raise ValidationFailedError("Expanded manifest exceeds the review size limit")
    paths: set[tuple[str, str, str, str]] = set()
    for obj in objects:
        if not isinstance(obj, dict) or not isinstance(obj.get("metadata"), dict):
            raise ValidationFailedError("Every object needs apiVersion, kind and metadata.name")
        version, kind, meta = obj.get("apiVersion"), obj.get("kind"), obj["metadata"]
        if (
            not isinstance(version, str)
            or not isinstance(kind, str)
            or (check_writable and (version not in SUPPORTED_VERSIONS or (version, kind) not in WRITABLE))
        ):
            raise PermissionDeniedError(
                "This API/kind is not writable through workload apply; use its guarded dedicated workflow"
            )
        if not isinstance(meta.get("name"), str) or not NAME.fullmatch(meta["name"]):
            raise ValidationFailedError("Choose a valid resource name")
        ns = meta.get("namespace") or namespace
        if not isinstance(ns, str) or not NS.fullmatch(ns):
            raise ValidationFailedError("Choose a valid resource namespace")
        check_manifest(obj)
        if "status" in obj:
            raise ValidationFailedError("Status is controller-owned; remove it from desired YAML")
        if "managedFields" in meta:
            raise ValidationFailedError("managedFields is server-owned; remove it from desired YAML")
        if kind == "Secret" and any(
            obj.get(key) is not None and not isinstance(obj[key], dict) for key in ("data", "stringData")
        ):
            raise ValidationFailedError("Secret data/stringData must be mappings")
        if kind == "Secret" and any(
            v == REDACTED for key in ("data", "stringData") for v in (obj.get(key) or {}).values()
        ):
            raise ValidationFailedError("Secret still contains redacted values; supply intended values before review")
        identity = (str(version), str(kind), "" if kind == "Namespace" else ns, meta["name"])
        if identity in paths:
            raise ValidationFailedError("A manifest cannot contain duplicate targets")
        paths.add(identity)
    return ka._ordered(objects)


class MutationOutcomeUnknown(InvalidStateError):
    code = "mutation_outcome_unknown"


def response(method: str, status: int, raw: bytes) -> Obj:
    unknown = MutationOutcomeUnknown if method not in {"GET", "HEAD", "OPTIONS"} else InvalidStateError
    if len(raw) > MAX_BYTES:
        raise unknown("Kubernetes response exceeded the size limit; inspect live state before retrying")
    if status == 404 and method == "GET":
        raise kc.NotFoundInClusterError("Resource not found")
    explained: Obj = {"causes": []}
    immutable = False
    ownership_conflict = False
    if status >= 400:
        explained = rejections.explain(raw)
        immutable = any(c["message"] == "cannot be changed after creation" for c in explained["causes"])
        ownership_conflict = any(c.get("reason") == "FieldManagerConflict" for c in explained["causes"])
    safe_fields = [c["field"] for c in explained["causes"] if c.get("field")]
    details: Obj = {"http_status": status, "fields": safe_fields, **explained}
    reason = rejections.summary(explained)
    if status in {409, 410}:
        message = (
            "Field ownership conflict; force is off by default. Review ownership before overriding."
            if ownership_conflict
            else "Target changed, already exists, or has a field ownership conflict; refresh/review again. "
            "Force is off by default."
        )
        raise ConflictError(message, details=details)
    if status in {401, 403}:
        raise PermissionDeniedError(
            "Kubernetes denied this action (credentials, RBAC or admission)"
            + (f": {reason}" if reason else "")
            + ". Submitted values and raw messages are withheld.",
            details=details,
        )
    if status >= 500:
        raise unknown(
            "Kubernetes request outcome is uncertain; inspect live state before retrying. Response values withheld."
        )
    if status >= 400:
        message = (
            "Kubernetes rejected an immutable-field change; use an explicitly named replacement, "
            "never automatic recreation"
            if immutable
            else "Kubernetes rejected the change (validation or admission)"
        )
        if reason:
            message += f": {reason}"
        raise ValidationFailedError(message + ". Submitted values and raw messages are withheld.", details=details)
    try:
        parsed = json.loads(raw) if raw else {}
        if not isinstance(parsed, dict):
            raise ValueError("Unsupported response root")
        return parsed
    except (ValueError, UnicodeError):
        raise unknown("Unsupported Kubernetes response; inspect live state before retrying") from None


def request(
    api: kc.ClusterAPI,
    method: str,
    path: str,
    obj: Any = None,
    *,
    params: Obj | None = None,
    content_type: str = "application/json",
) -> Obj:
    try:
        status, raw = api.request(
            method,
            path,
            params=params,
            body=json.dumps(obj).encode() if obj is not None else None,
            content_type=content_type,
        )
    except (ReviewDeadlineExceeded, PermissionDeniedError):
        # Refused before sending (budget or reserved-runtime guard): the outcome is certain.
        raise
    except kc.ClusterAuthError as exc:
        # The client raises on 401/403 itself: Kubernetes refused the request, so nothing changed.
        http_status = (exc.details or {}).get("http_status")
        raise PermissionDeniedError(
            "Kubernetes denied this action (credentials, RBAC or admission); values withheld. "
            + (
                "The cluster credential needs the verb this request uses (for example update for an edit)."
                if http_status == 403
                else "The cluster rejected the platform's credentials."
            ),
            details={"http_status": http_status},
        ) from None
    except PlatformError:
        error = (
            MutationOutcomeUnknown
            if method not in {"GET", "HEAD", "OPTIONS"} and not (params or {}).get("dryRun")
            else InvalidStateError
        )
        raise error(
            "Kubernetes request failed; inspect live state before retrying. Response values withheld."
        ) from None
    return response("GET" if (params or {}).get("dryRun") else method, status, raw)


def optional(api: kc.ClusterAPI, path: str) -> Obj | None:
    try:
        return request(api, "GET", path)
    except kc.NotFoundInClusterError:
        return None


def candidate(obj: Obj, live: Obj | None) -> Obj:
    desired = clean_for_edit(obj)
    if live:
        for key in ("finalizers", "ownerReferences"):
            if key not in desired["metadata"] and key in (live.get("metadata") or {}):
                desired["metadata"][key] = copy.deepcopy(live["metadata"][key])
        # UID is immutable and resourceVersion is an API-server concurrency guard.
        desired["metadata"].update(stamp(live) or {})
    return desired


REPLACEABLE = {("v1", "ConfigMap"), ("v1", "Secret")}


def dry_run(api: kc.ClusterAPI, path: str, desired: Obj, live: Obj | None, force: bool, method: str = "apply") -> Obj:
    params: Obj = {"dryRun": "All", "fieldManager": ka.FIELD_MANAGER, "fieldValidation": "Strict"}
    if live is None:
        return request(api, "POST", path.rsplit("/", 1)[0], desired, params=params)
    if method == "replace":
        # Guarded replace: the desired object carries the reviewed resourceVersion as a precondition.
        return request(api, "PUT", path, desired, params=params)
    params["force"] = "true" if force else "false"
    return request(api, "PATCH", path, desired, params=params, content_type="application/apply-patch+yaml")


class ApplyReviews:
    def __init__(self, service: Any):
        self.service = service
        self.session = service.session
        self.store = service.kubernetes.secret_store

    def review(
        self,
        principal: Any,
        cluster_id: uuid.UUID,
        text: str,
        namespace: str,
        *,
        force: bool = False,
        force_confirmation: str = "",
        expected: Obj | None = None,
        secret_keys: Obj | None = None,
        edit_mode: str = "apply",
    ) -> Obj:
        require(principal, "clusters.write")
        if force and force_confirmation != "TAKE OWNERSHIP":
            raise ConfirmationRequiredError("Type TAKE OWNERSHIP to review an explicit field-ownership override")
        objects = parse(text, namespace)
        if edit_mode == "replace" and (
            expected is None
            or force
            or len(objects) != 1
            or (objects[0].get("apiVersion"), objects[0].get("kind")) not in REPLACEABLE
        ):
            raise ValidationFailedError(
                "A guarded replace edits one existing ConfigMap or Secret at its reviewed version, without force"
            )
        if secret_keys is not None and (
            edit_mode != "replace" or (objects[0].get("apiVersion"), objects[0].get("kind")) != ("v1", "Secret")
        ):
            raise ValidationFailedError("Per-key Secret choices apply only to a guarded replace of one existing Secret")
        cluster, api = self.service._api(principal, cluster_id)
        api = BudgetAPI(api)
        discovery = ka.Discovery(api)
        targets, results = [], []
        seen_paths: set[str] = set()
        for obj in objects:
            path = discovery.object_path(obj, namespace)
            if path in seen_paths:
                raise ValidationFailedError("A review cannot contain duplicate targets")
            seen_paths.add(path)
            live = optional(api, path)
            current = stamp(live)
            if expected is not None and (
                len(objects) != 1
                or not current
                or expected != {"uid": current["uid"], "resource_version": current["resourceVersion"]}
            ):
                raise ConflictError("The editor target changed; refresh its details and review again")
            if live and (live.get("metadata") or {}).get("deletionTimestamp"):
                raise InvalidStateError("Target is already being deleted")
            supplied = obj["metadata"]
            if current and any(
                supplied.get(key) is not None and supplied[key] != current[key] for key in ("uid", "resourceVersion")
            ):
                raise ConflictError("Supplied target identity/version is stale")
            if live is None and any(supplied.get(key) is not None for key in ("uid", "resourceVersion")):
                raise ConflictError("The supplied object identity is no longer present; create a new object explicitly")
            desired = candidate(obj, live)
            if edit_mode == "replace":
                # A replace states the whole object, including the namespace from the target path.
                desired["metadata"]["namespace"] = supplied.get("namespace") or namespace
            if secret_keys is not None:
                desired = merge_secret_keys(desired, live, secret_keys)
            planned = dry_run(api, path, desired, live, force, edit_mode)
            if secret_keys is not None:
                check_secret_plan(planned, live, secret_keys)
            ns = (supplied.get("namespace") or namespace) if discovery.is_namespaced(obj) else None
            planned_meta = planned.get("metadata") or {}
            if (
                planned.get("kind"),
                planned.get("apiVersion"),
                planned_meta.get("name"),
                planned_meta.get("namespace"),
            ) != (obj["kind"], obj["apiVersion"], supplied["name"], ns):
                raise ValidationFailedError("Admission changed target identity; use an explicit stable name/namespace")
            before, after = ka.comparable(live), ka.comparable(planned)
            action = "create" if live is None else "unchanged" if before == after else "update"
            target = {
                "path": path,
                "identity": current,
                "desired": desired,
                "planned_hash": digest(ka.drift_comparable(planned)),
                "action": action,
                "method": edit_mode if live is not None else "apply",
            }
            targets.append(target)
            ns = (supplied.get("namespace") or namespace) if discovery.is_namespaced(obj) else None
            changed = fields(json.loads(json.dumps(clean_for_edit(live))) if live else {}, clean_for_edit(planned))
            results.append(
                {
                    "kind": obj["kind"],
                    "name": supplied["name"],
                    "namespace": ns,
                    "action": action,
                    "applied": False,
                    "diff": "\n".join(changed),
                    "note": "Changed field paths only; supplied and admission values are withheld.",
                }
            )
        payload = {
            "text": text,
            "namespace": namespace,
            "force": force,
            "expected": expected,
            "secret_keys": secret_keys,
            "edit_mode": edit_mode,
            "targets": targets,
            "results": results,
            "connection": connection_stamp(self.service, cluster),
            "request_project": str(principal.project_id),
            "request_organization": str(principal.organization_id),
        }
        encoded = json.dumps(payload).encode()
        if len(encoded) > 4 * MAX_BYTES:
            raise ValidationFailedError("Review payload exceeds the supported size limit")
        sealed = self.store.seal(encoded)
        row = CustomResourceReview(
            organization_id=cluster.organization_id,
            project_id=cluster.project_id,
            cluster_id=cluster.id,
            created_by=principal.subject,
            specification={"category": CATEGORY},
            key_id=sealed.key_id,
            ciphertext=sealed.ciphertext,
            expires_at=utcnow() + timedelta(minutes=5),
        )
        self.session.add(row)
        self.session.flush()
        audit.record(
            self.session,
            principal=principal,
            action="workload.apply.review",
            resource_type="review",
            resource_id=row.id,
            details={
                "objects": [
                    {key: result[key] for key in ("kind", "name", "namespace", "action")} for result in results
                ],
                "force_conflicts": force,
                **({"edit_mode": "replace"} if edit_mode == "replace" else {}),
                **(
                    {"secret_keys": {"kept": len(secret_keys["keep"]), "deleted": len(secret_keys["remove"])}}
                    if secret_keys is not None
                    else {}
                ),
            },
        )
        self.session.commit()
        return {
            "dry_run": True,
            "ok": True,
            "results": results,
            "review_id": str(row.id),
            "expires_at": row.expires_at,
            "force_conflicts": force,
        }

    def execute(
        self,
        principal: Any,
        cluster_id: uuid.UUID,
        review_id: uuid.UUID | None,
        text: str,
        namespace: str,
        *,
        force: bool = False,
        confirm: str = "",
        expected: Obj | None = None,
        secret_keys: Obj | None = None,
        edit_mode: str = "apply",
    ) -> Obj:
        require(principal, "clusters.write")
        if review_id is None:
            raise ConfirmationRequiredError("A fresh server-bound dry-run review is required before apply")
        cluster, api = self.service._api(principal, cluster_id)
        api = BudgetAPI(api)
        row = self.session.scalar(
            select(CustomResourceReview)
            .where(CustomResourceReview.id == review_id, CustomResourceReview.cluster_id == cluster_id)
            .with_for_update()
        )
        if (
            not row
            or row.organization_id != principal.organization_id
            or row.created_by != principal.subject
            or row.project_id != cluster.project_id
            or row.specification.get("category") != CATEGORY
        ):
            raise NotFoundError("Apply review not found")
        if row.result is not None:
            raise InvalidStateError("Review already attempted; inspect current objects and create a fresh review")
        if row.expires_at <= utcnow():
            row.ciphertext = b""
            row.result = {"state": "expired"}
            self.session.commit()
            raise InvalidStateError("Review expired; dry-run again")
        payload = json.loads(self.store.unseal(SealedSecret(row.key_id, row.ciphertext)))
        if payload["request_project"] != str(principal.project_id) or payload["request_organization"] != str(
            principal.organization_id
        ):
            raise NotFoundError("Apply review not found in this access context")
        if any(
            (
                payload["text"] != text,
                payload["namespace"] != namespace,
                payload["force"] != force,
                payload.get("expected") != expected,
                payload.get("secret_keys") != secret_keys,
                payload.get("edit_mode", "apply") != edit_mode,
            )
        ):
            raise ConflictError("The apply intent changed; dry-run the exact current manifest/namespace/options again")
        if confirm != "APPLY":
            raise ConfirmationRequiredError("Type APPLY to confirm the reviewed changes")
        if payload["connection"] != connection_stamp(self.service, cluster):
            raise ConflictError("Cluster connection or credentials changed after review")
        # Revalidate every object before the first write. API preconditions also
        # protect races after this check. This is not a multi-object transaction.
        for target in payload["targets"]:
            live = optional(api, target["path"])
            if stamp(live) != target["identity"]:
                raise ConflictError("A target changed after review; dry-run again")
            planned = dry_run(api, target["path"], target["desired"], live, force, target.get("method", "apply"))
            if digest(ka.drift_comparable(planned)) != target["planned_hash"]:
                raise ConflictError("Admission/defaulting changed after review; dry-run again")
        if row.expires_at <= utcnow():
            row.ciphertext, row.result = b"", {"state": "expired"}
            self.session.commit()
            raise InvalidStateError("Review expired during validation; dry-run again")
        fresh_cluster = self.service.kubernetes.cluster(principal, cluster_id)
        if fresh_cluster.project_id != row.project_id or payload["connection"] != connection_stamp(
            self.service, fresh_cluster
        ):
            raise ConflictError("Cluster connection or access context changed during validation")
        row.result = {
            "state": "attempted",
            "objects": [
                {**{key: result[key] for key in ("kind", "name", "namespace", "action")}, "applied": None}
                for result in payload["results"]
            ],
        }
        row.ciphertext = b""
        self.session.commit()  # Claim before remote writes: crashes cannot replay.
        results = copy.deepcopy(payload["results"])
        failed = False
        for target, result in zip(payload["targets"], results, strict=True):
            if failed:
                result.update(action="skipped", note="Not attempted after an earlier error")
                continue
            if target["action"] == "unchanged":
                continue
            try:
                if row.expires_at <= utcnow():
                    raise InvalidStateError("Review expired; remaining writes were not dispatched")
                fresh_cluster = self.service.kubernetes.cluster(principal, cluster_id)
                if fresh_cluster.project_id != row.project_id or payload["connection"] != connection_stamp(
                    self.service, fresh_cluster
                ):
                    raise ConflictError("Cluster connection or access context changed; remaining writes stopped")
                params = {"fieldManager": ka.FIELD_MANAGER, "fieldValidation": "Strict"}
                if target["identity"] is None:
                    actual = request(api, "POST", target["path"].rsplit("/", 1)[0], target["desired"], params=params)
                elif target.get("method") == "replace":
                    # resourceVersion in the desired object makes the API server refuse a changed target.
                    actual = request(api, "PUT", target["path"], target["desired"], params=params)
                else:
                    params["force"] = "true" if force else "false"
                    actual = request(
                        api,
                        "PATCH",
                        target["path"],
                        target["desired"],
                        params=params,
                        content_type="application/apply-patch+yaml",
                    )
                meta = actual.get("metadata") or {}
                if (
                    (actual.get("kind"), actual.get("apiVersion"), meta.get("name"), meta.get("namespace"))
                    != (result["kind"], target["desired"]["apiVersion"], result["name"], result["namespace"])
                    or not meta.get("uid")
                    or not meta.get("resourceVersion")
                    or (target["identity"] and meta["uid"] != target["identity"]["uid"])
                ):
                    raise MutationOutcomeUnknown(
                        "Unexpected target identity in write response; inspect live state before retrying"
                    )
                result["applied"] = True
            except PlatformError as exc:
                result.update(
                    action="error",
                    error=exc.message,
                    causes=list((exc.details or {}).get("causes") or [])[: rejections.MAX_CAUSES],
                    applied=None if isinstance(exc, MutationOutcomeUnknown) else False,
                    note="Inspect live state before retrying; this outcome is unknown."
                    if isinstance(exc, MutationOutcomeUnknown)
                    else "Request rejected. Earlier successful objects remain applied.",
                )
                failed = True
        response = {"dry_run": False, "ok": not failed, "results": results, "review_id": str(row.id)}
        row.result = {
            "state": "finished",
            "ok": not failed,
            "objects": [
                {k: result[k] for k in ("kind", "name", "namespace", "action", "applied")} for result in results
            ],
        }
        audit.record(
            self.session,
            principal=principal,
            action="kubernetes.apply",
            resource_type="cluster",
            resource_id=cluster.id,
            resource_name=cluster.name,
            details={**row.result, "review_id": str(row.id), "force_conflicts": force},
        )
        self.session.commit()
        return response

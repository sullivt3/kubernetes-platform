"""Generic API-resource explorer: a bounded discovery catalog and policy-checked operations.

The catalog lists every served top-level resource the cluster advertises (built-ins,
aggregated APIs and CRDs), within explicit request/byte/time/descriptor ceilings, and
reports partial discovery instead of hiding it. It caches capability metadata only:
authorization is checked on every request and per-principal policy is never cached.

Reads return identity/condition metadata. Full content needs an authorized, audited
reveal, except for kinds the dedicated workload registry already shows (Secrets never).
Mutations are fail-closed: only the existing workload-apply writable set and served,
established CRD instances are eligible, restricted to the verbs discovery advertises,
through an encrypted five-minute review bound to actor, cluster, connection and target.
No arbitrary URL, subresource, status, scale, exec or proxy path can be addressed.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import quote

import yaml
from pydantic import BaseModel, Field, SecretStr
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
from app.modules.kubernetes import client as kc
from app.modules.kubernetes import custom_resources as cr
from app.modules.kubernetes.apply import FIELD_MANAGER, drift_comparable
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.modules.kubernetes.reserved import check_manifest
from app.modules.organizations.policy import permissions, require
from app.modules.workloads import reviews
from app.modules.workloads.kinds import KINDS
from app.modules.workloads.summaries import clean_for_edit, clean_for_view

Obj = dict[str, Any]
CATEGORY = "explorer"
MiB = 1024 * 1024

# Acceptance ceilings (phase-2-acceptance-checklist.md, "New explorer acceptance ceilings").
MAX_DESCRIPTORS = 1024
MAX_DISCOVERY_REQUESTS = 64
DISCOVERY_CONCURRENCY = 4
DISCOVERY_DEADLINE = 10.0
DISCOVERY_BYTES = 8 * MiB
DISCOVERY_RESPONSE_BYTES = 2 * MiB
CRD_LIST_BYTES = 4 * MiB
CACHE_MAX_AGE = 60.0
STALE_MAX_AGE = 600.0
PAGE_MAX = 500
LOGICAL_LIST_MAX = 2000
LIST_BYTES = 8 * MiB
READ_DEADLINE = 10.0
OBJECT_BYTES = 2 * MiB
MAX_DEPTH = 64
REVIEW_LIFETIME = timedelta(minutes=5)
SCHEMA_DOCUMENT_BYTES = 8 * MiB  # one group/version OpenAPI v3 document
SCHEMA_RESULT_BYTES = 2 * MiB  # the resolved form schema returned to the browser
SCHEMA_MAX_NODES = 20_000
SCHEMA_MAX_DEPTH = 32
SCHEMA_DESCRIPTION_CHARS = 300
SCHEMA_UNSUPPORTED_LISTED = 200

GROUP = r"^$|^[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*$"
VERSION = r"^[a-z][a-z0-9]{0,62}$"
RESOURCE = r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$"
NAMESPACE = r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$"
# Read paths accept the characters Kubernetes object names use, including RBAC names such as
# system:kube-proxy; never '/', '%' or control characters. Writes use the stricter DNS name.
OBJECT_NAME = r"^[A-Za-z0-9]([A-Za-z0-9._:@-]{0,251}[A-Za-z0-9])?$"
KIND = re.compile(r"[A-Za-z][A-Za-z0-9]{0,62}\Z")
TOKEN = re.compile(r"[a-z][a-zA-Z0-9]{0,31}\Z")

ACTIONS = {"create": "create", "update": "update", "merge_patch": "patch", "delete": "delete"}
SECURITY_GROUPS = {
    "rbac.authorization.k8s.io",
    "admissionregistration.k8s.io",
    "certificates.k8s.io",
    "authentication.k8s.io",
    "authorization.k8s.io",
}
OWNERSHIP_PREFIXES = ("kplatform.io/", "meta.helm.sh/")
OWNERSHIP_LABELS = {"app.kubernetes.io/managed-by"}

clock = time.monotonic


def utcnow() -> datetime:
    return datetime.now(UTC)


# --------------------------------------------------------------------------- inputs


class Identity(BaseModel):
    group: str = Field(default="", pattern=GROUP, max_length=253)
    version: str = Field(pattern=VERSION)
    resource: str = Field(pattern=RESOURCE, max_length=63)


class Target(Identity):
    namespace: str | None = Field(default=None, pattern=NAMESPACE, max_length=63)
    name: str = Field(pattern=OBJECT_NAME, max_length=253)
    expected_uid: str | None = Field(default=None, max_length=128)


class ReviewInput(Target):
    action: Literal["create", "update", "merge_patch", "delete"]
    manifest: SecretStr = SecretStr("")
    patch: SecretStr = SecretStr("")
    expected_resource_version: str | None = Field(default=None, max_length=64)
    acknowledge_controller: bool = False


class ExecuteInput(BaseModel):
    review_id: uuid.UUID
    confirm: str = Field(max_length=253)


# --------------------------------------------------------------------------- discovery


class CatalogUnavailable(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Budget:
    """Shared request/byte/deadline allowance for one catalog refresh."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.requests = 0
        self.bytes = 0
        self.deadline = clock() + DISCOVERY_DEADLINE

    def take(self, cap: int) -> tuple[float, int] | str:
        with self.lock:
            remaining = self.deadline - clock()
            if remaining <= 0:
                return "deadline"
            if self.requests >= MAX_DISCOVERY_REQUESTS:
                return "request_limit"
            room = DISCOVERY_BYTES - self.bytes
            if room <= 0:
                return "byte_limit"
            self.requests += 1
            return remaining, min(room, cap)

    def spend(self, size: int) -> None:
        with self.lock:
            self.bytes += size


def fetch(
    api: kc.ClusterAPI,
    budget: Budget,
    path: str,
    cap: int = DISCOVERY_RESPONSE_BYTES,
    params: Obj | None = None,
) -> tuple[Obj | None, str]:
    """One bounded discovery GET: (document, "") or (None, reason)."""
    grant = budget.take(cap)
    if isinstance(grant, str):
        return None, grant
    timeout, room = grant
    try:
        status, raw = api.request("GET", path, params=params, timeout=timeout, max_response_bytes=room)
    except kc.ClusterAuthError as exc:
        return None, "forbidden" if (exc.details or {}).get("http_status") == 403 else "unauthorized"
    except kc.KubernetesAPIError as exc:
        return None, "deadline" if "time" in exc.message else "too_large"
    except PlatformError:
        return None, "unavailable"
    budget.spend(len(raw))
    if len(raw) > room:
        return None, "too_large"
    if status == 404:
        return None, "removed"
    if status in {401, 403}:
        return None, "forbidden" if status == 403 else "unauthorized"
    if status == 429 or status >= 500:
        return None, "unavailable"
    if status >= 400:
        return None, "error"
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return None, "invalid"
    return (value, "") if isinstance(value, dict) else (None, "invalid")


def group_path(group: str, version: str) -> str:
    return f"/api/{version}" if group == "" else f"/apis/{group}/{version}"


def crd_index(document: Obj) -> dict[tuple[str, str], Obj]:
    index: dict[tuple[str, str], Obj] = {}
    items = document.get("items")
    for item in items[:1000] if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        spec: Obj = item["spec"] if isinstance(item.get("spec"), dict) else {}
        names: Obj = spec["names"] if isinstance(spec.get("names"), dict) else {}
        meta: Obj = item["metadata"] if isinstance(item.get("metadata"), dict) else {}
        group, plural = spec.get("group"), names.get("plural")
        if not (isinstance(group, str) and isinstance(plural, str) and isinstance(meta.get("name"), str)):
            continue
        conditions = {
            c.get("type"): c.get("status")
            for c in (item.get("status") or {}).get("conditions", []) or []
            if isinstance(c, dict)
        }
        versions = {}
        for entry in spec.get("versions") or []:
            if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                versions[entry["name"]] = {
                    "served": bool(entry.get("served")),
                    "schema": bool((entry.get("schema") or {}).get("openAPIV3Schema")),
                }
        index[(group, plural)] = {
            "name": meta["name"],
            "established": conditions.get("Established") == "True"
            and conditions.get("NamesAccepted") != "False"
            and not meta.get("deletionTimestamp"),
            "versions": versions,
        }
    return index


def build_catalog(api: kc.ClusterAPI) -> Obj:
    budget = Budget()
    core, reason = fetch(api, budget, "/api")
    if core is None:
        raise CatalogUnavailable(reason)
    groups, reason = fetch(api, budget, "/apis")
    if groups is None:
        raise CatalogUnavailable(reason)
    rejected = 0
    targets: list[tuple[str, str, str]] = []  # group, version, preferred version
    core_versions = [v for v in (core.get("versions") or [])[:20] if isinstance(v, str)]
    for version in core_versions:
        if re.fullmatch(VERSION, version):
            targets.append(("", version, core_versions[0]))
        else:
            rejected += 1
    for entry in (groups.get("groups") or [])[:500]:
        name = entry.get("name") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not name or len(name) > 253 or not re.fullmatch(GROUP, name):
            rejected += 1
            continue
        preferred = (entry.get("preferredVersion") or {}).get("version")
        for item in (entry.get("versions") or [])[:20]:
            served = item.get("version") if isinstance(item, dict) else None
            if isinstance(served, str) and re.fullmatch(VERSION, served):
                targets.append((name, served, preferred if isinstance(preferred, str) else served))
            else:
                rejected += 1

    crd_path = "/apis/apiextensions.k8s.io/v1/customresourcedefinitions"
    with ThreadPoolExecutor(max_workers=DISCOVERY_CONCURRENCY) as pool:
        crd_future = pool.submit(fetch, api, budget, crd_path, CRD_LIST_BYTES, {"limit": 500})
        openapi_future = pool.submit(fetch, api, budget, "/openapi/v3")
        futures = [(t, pool.submit(fetch, api, budget, group_path(t[0], t[1]))) for t in targets]
        crd_document, crd_reason = crd_future.result()
        openapi, openapi_reason = openapi_future.result()
        lists = [(t, *f.result()) for t, f in futures]

    partial: list[Obj] = []
    crds: dict[tuple[str, str], Obj] | None = None
    if crd_document is not None:
        crds = crd_index(crd_document)
        if (crd_document.get("metadata") or {}).get("continue"):
            partial.append({"source": "customresourcedefinitions", "reason": "truncated"})
    else:
        partial.append({"source": "customresourcedefinitions", "reason": crd_reason})
    schema_paths: set[str] | None = None
    if openapi is not None and isinstance(openapi.get("paths"), dict):
        schema_paths = {str(key) for key in list(openapi["paths"])[:2000]}
    else:
        partial.append({"source": "openapi/v3", "reason": openapi_reason or "invalid"})

    descriptors: list[Obj] = []
    truncated = False
    for (group, version, preferred), document, reason in lists:
        gv = version if group == "" else f"{group}/{version}"
        if document is None:
            partial.append({"source": gv, "reason": reason})
            continue
        entries = document.get("resources")
        if not isinstance(entries, list):
            partial.append({"source": gv, "reason": "invalid"})
            continue
        subresources: dict[str, list[str]] = {}
        rows: list[Obj] = []
        for entry in entries[:500]:
            if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
                rejected += 1
                continue
            plural, _, sub = entry["name"].partition("/")
            if sub:
                if re.fullmatch(RESOURCE, plural) and re.fullmatch(r"[a-z][a-z0-9-]{0,62}", sub):
                    subresources.setdefault(plural, []).append(sub)
                continue
            kind = entry.get("kind")
            if not re.fullmatch(RESOURCE, plural) or not isinstance(kind, str) or not KIND.fullmatch(kind):
                rejected += 1
                continue
            verbs = sorted({v for v in entry.get("verbs") or [] if isinstance(v, str) and TOKEN.fullmatch(v)})[:16]
            short = [s for s in entry.get("shortNames") or [] if isinstance(s, str) and re.fullmatch(RESOURCE, s)]
            crd = crds.get((group, plural)) if crds is not None else None
            if crd is not None:
                source = "crd"
                version_info = crd["versions"].get(version) or {}
                schema = "structural" if version_info.get("schema") else "none"
            else:
                source = "api" if crds is not None or group == "" else "unverified"
                key = ("api/" if group == "" else "apis/") + gv
                schema = "unknown" if schema_paths is None else ("openapi_v3" if key in schema_paths else "unavailable")
            rows.append(
                {
                    "group": group,
                    "version": version,
                    "group_version": gv,
                    "resource": plural,
                    "kind": kind,
                    "namespaced": bool(entry.get("namespaced")),
                    "verbs": verbs,
                    "short_names": short[:10],
                    "preferred_version": preferred,
                    "preferred": version == preferred,
                    "source": source,
                    "schema": schema,
                    "crd": {
                        "name": crd["name"],
                        "established": crd["established"],
                        "served": bool((crd["versions"].get(version) or {}).get("served")),
                    }
                    if crd
                    else None,
                }
            )
        for row in rows:
            row["subresources"] = sorted(set(subresources.get(row["resource"], [])))[:16]
            if len(descriptors) >= MAX_DESCRIPTORS:
                truncated = True
                break
            descriptors.append(row)
        if truncated:
            partial.append({"source": "catalog", "reason": "descriptor_limit"})
            break
    descriptors.sort(key=lambda d: (d["group"], d["version"], d["resource"]))
    return {
        "descriptors": descriptors,
        "partial": partial,
        "truncated": truncated,
        "rejected_entries": rejected,
        "requests": budget.requests,
        "bytes": budget.bytes,
        "fetched_at": utcnow().isoformat(),
    }


@dataclass
class Entry:
    stamp: str
    at: float
    catalog: Obj = field(default_factory=dict)


_CACHE: dict[uuid.UUID, Entry] = {}
_LOCK = threading.Lock()


def invalidate(cluster_id: uuid.UUID) -> None:
    with _LOCK:
        _CACHE.pop(cluster_id, None)


# --------------------------------------------------------------------------- policy


def api_version(d: Obj) -> str:
    return str(d["group_version"])


def registry_key(d: Obj) -> str | None:
    return next(
        (k.key for k in KINDS.values() if k.api_version == api_version(d) and k.plural == d["resource"]),
        None,
    )


def classify(d: Obj, can_write: bool) -> Obj:
    """Per-principal policy for one descriptor. Fail-closed; never cached."""
    verbs = set(d["verbs"])
    key = registry_key(d)
    is_secret = d["group"] == "" and d["kind"] == "Secret"
    mode: str | None = None
    if is_secret:
        reason = "Secrets use the Secret form and audited reveal; values never pass through the explorer"
    elif d["group"] == "apiextensions.k8s.io":
        reason = "CRD definitions use the dedicated definition lifecycle"
    elif d["group"] == "" and d["kind"] == "Namespace":
        reason = "Namespaces use the dedicated namespace workflow"
    elif (api_version(d), d["kind"]) in reviews.WRITABLE:
        mode, reason = "workload", ""
    elif d["source"] == "crd" and d["crd"] and d["crd"]["established"] and d["crd"]["served"]:
        mode, reason = "custom_resource", ""
    elif d["source"] == "crd":
        reason = "This CRD definition/version is not established and served"
    elif d["source"] == "unverified":
        reason = "CRD definitions could not be read, so this type is not verified; inspect only"
    elif d["group"] in SECURITY_GROUPS or (d["group"] == "" and d["kind"] == "ServiceAccount"):
        reason = "Security resource: inspect only; use the dedicated security workflow"
    else:
        reason = "Not classified for generic changes; inspect only"
    actions = [action for action, verb in ACTIONS.items() if verb in verbs] if mode else []
    if mode and not actions:
        reason = "Kubernetes does not advertise create, update, patch or delete for this resource"
    enabled = bool(actions) and can_write
    if actions and not can_write:
        reason = "Changes require cluster write permission"
    content = "secret_reveal" if is_secret else "registry" if key else "withheld"
    return {
        "list": "list" in verbs,
        "get": "get" in verbs,
        "content": content,
        "registry_key": key,
        "mutations": {
            "mode": mode,
            "enabled": enabled,
            "actions": actions if enabled else [],
            "reason": reason or None,
        },
        "subresources": "Subresources are listed for information only and cannot be addressed here.",
    }


def can_write(principal: Any) -> bool:
    return "clusters.write" in permissions(principal)


def collection(d: Obj, namespace: str | None) -> str:
    base = group_path(d["group"], d["version"])
    if namespace and not d["namespaced"]:
        raise ValidationFailedError(f"{d['kind']} is cluster-scoped; remove the namespace")
    if d["namespaced"] and namespace:
        base += f"/namespaces/{namespace}"
    return f"{base}/{d['resource']}"


def item(d: Obj, namespace: str | None, name: str) -> str:
    if d["namespaced"] and not namespace:
        raise ValidationFailedError(f"{d['kind']} is namespaced; choose a namespace")
    return collection(d, namespace) + "/" + quote(name, safe="")


def depth_ok(value: Any) -> bool:
    budget = [200_000]

    def visit(node: Any, depth: int) -> bool:
        budget[0] -= 1
        if depth > MAX_DEPTH or budget[0] < 0:
            return False
        if isinstance(node, dict):
            return all(visit(v, depth + 1) for v in node.values())
        if isinstance(node, list):
            return all(visit(v, depth + 1) for v in node)
        return True

    return visit(value, 0)


def bounded_mapping(text: str) -> Obj:
    if len(text) > 2_000_000 or len(text.encode()) > reviews.MAX_BYTES:
        raise ValidationFailedError("The patch exceeds the 2 MiB / 2,000,000-character limit")
    try:
        value = yaml.safe_load(text)
    except (yaml.YAMLError, ValueError, RecursionError):
        raise ValidationFailedError("The patch is not valid JSON/YAML; parser values withheld") from None
    if not isinstance(value, dict) or not value:
        raise ValidationFailedError("A merge patch must be a non-empty JSON object")
    seen: set[int] = set()

    def visit(node: Any, depth: int) -> None:
        if depth > MAX_DEPTH or len(seen) > 100_000:
            raise ValidationFailedError("The patch structure exceeds supported limits")
        if isinstance(node, (dict, list)):
            if id(node) in seen:
                raise ValidationFailedError("YAML aliases are not supported in patches")
            seen.add(id(node))
            if isinstance(node, dict):
                if not all(isinstance(k, str) for k in node):
                    raise ValidationFailedError("Patch keys must be strings")
                for child in node.values():
                    visit(child, depth + 1)
            else:
                for child in node:
                    visit(child, depth + 1)
        elif isinstance(node, float) and not math.isfinite(node):
            raise ValidationFailedError("Patch numbers must be finite")
        elif node is not None and not isinstance(node, (str, int, float, bool)):
            raise ValidationFailedError("Patch values must be JSON-compatible")

    visit(value, 0)
    return value


def ownership_marker(key: str) -> bool:
    return key.startswith(OWNERSHIP_PREFIXES) or key in OWNERSHIP_LABELS


def preserve_markers(desired: Obj, live: Obj) -> None:
    """Integration ownership labels/annotations cannot be changed or dropped here."""
    meta = desired.setdefault("metadata", {})
    original = live.get("metadata") or {}
    for section in ("labels", "annotations"):
        values = meta.get(section) or {}
        for key, value in (original.get(section) or {}).items():
            if ownership_marker(key):
                if key in values and values[key] != value:
                    raise PermissionDeniedError("Integration ownership markers cannot be changed here")
                values[key] = value
        for key in list(values):
            if ownership_marker(key) and key not in (original.get(section) or {}):
                raise PermissionDeniedError("Integration ownership markers cannot be added here")
        if values:
            meta[section] = values


def controller_owner(obj: Obj) -> Obj | None:
    for ref in (obj.get("metadata") or {}).get("ownerReferences") or []:
        if isinstance(ref, dict) and ref.get("controller") is True:
            kind, name = ref.get("kind"), ref.get("name")
            return {
                "kind": kind if isinstance(kind, str) and KIND.fullmatch(kind) else "Unknown",
                "name": name if isinstance(name, str) and re.fullmatch(OBJECT_NAME, name) else "unnamed",
            }
    return None


def row(d: Obj, obj: Obj) -> Obj:
    meta = obj.get("metadata") or {}
    return {
        **cr.summary(obj),
        "kind": d["kind"],
        "label_count": len(meta.get("labels") or {}),
        "controller": controller_owner(obj),
    }


def public(d: Obj) -> Obj:
    return {k: v for k, v in d.items() if k != "crd"} | {"crd_definition": (d.get("crd") or {}).get("name")}


def list_token(seen: int, upstream: str, binding: str) -> str:
    raw = json.dumps({"c": upstream, "n": seen, "b": binding}, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def read_token(token: str | None, binding: str) -> tuple[int, str | None]:
    if not token:
        return 0, None
    try:
        value = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
    except (ValueError, binascii.Error, UnicodeDecodeError):
        raise ValidationFailedError("Invalid list continuation; restart the list") from None
    if (
        not isinstance(value, dict)
        or value.get("b") != binding
        or not isinstance(value.get("n"), int)
        or not isinstance(value.get("c"), str)
        or len(value["c"]) > 8192
    ):
        raise ValidationFailedError("This continuation belongs to a different list; restart the list")
    return value["n"], value["c"]


# --------------------------------------------------------------------------- form schema

# Keywords a generated form understands. Anything else is dropped, never guessed at.
SCHEMA_KEEP = {
    "type",
    "format",
    "required",
    "nullable",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "pattern",
    "minItems",
    "maxItems",
    "uniqueItems",
    "minProperties",
    "maxProperties",
    "x-kubernetes-int-or-string",
    "x-kubernetes-list-type",
    "x-kubernetes-list-map-keys",
    "x-kubernetes-map-type",
}
SCHEMA_TYPES = {"object", "array", "string", "integer", "number", "boolean"}
SCALAR_TYPES = {"string", "integer", "number", "boolean"}
UNION_KEYS = ("anyOf", "oneOf", "allOf", "not")
# Values a schema author wrote that may be environment-specific; a form must not suggest them.
SCHEMA_WITHHELD = ("default", "example", "examples")
FORM_METADATA: Obj = {
    "type": "object",
    "required": ["name"],
    "x-kplatform-metadata": True,
    "properties": {
        "name": {"type": "string", "maxLength": 253},
        "namespace": {"type": "string", "maxLength": 63},
        "labels": {"type": "object", "additionalProperties": {"type": "string"}},
        "annotations": {"type": "object", "additionalProperties": {"type": "string"}},
    },
}


class SchemaTooLarge(Exception):
    pass


def schema_for_kind(document: Obj, group: str, version: str, kind: str) -> tuple[str, Obj] | None:
    schemas = (document.get("components") or {}).get("schemas")
    if not isinstance(schemas, dict):
        return None
    for name, node in list(schemas.items())[:5000]:
        gvks = node.get("x-kubernetes-group-version-kind") if isinstance(node, dict) else None
        for gvk in gvks if isinstance(gvks, list) else []:
            if isinstance(gvk, dict) and (gvk.get("group"), gvk.get("version"), gvk.get("kind")) == (
                group,
                version,
                kind,
            ):
                return str(name), node
    return None


def form_schema(root: Obj, components: Obj | None = None) -> Obj:
    """Resolve one bounded, form-ready schema; explicit markers replace what a form cannot express.

    ``$ref`` targets are inlined from ``components`` (OpenAPI v3 documents only); a reference
    back into its own chain becomes ``x-kplatform-unsupported: recursive`` rather than an
    endless or silently truncated form. Defaults, examples and CEL expressions are withheld.
    """
    nodes = [0]
    unsupported: list[Obj] = []
    withheld = {"defaults": 0, "examples": 0, "validation_rules": 0}

    def mark(path: str, reason: str, description: Any = None) -> Obj:
        if len(unsupported) < SCHEMA_UNSUPPORTED_LISTED:
            unsupported.append({"path": path, "reason": reason})
        out: Obj = {"x-kplatform-unsupported": reason}
        if isinstance(description, str) and description:
            out["description"] = description[:SCHEMA_DESCRIPTION_CHARS]
        return out

    def deref(node: Obj, chain: tuple[str, ...]) -> tuple[Obj, tuple[str, ...]] | str:
        # Kubernetes wraps references with siblings as allOf: [{$ref}] next to description/default.
        ref = node.get("$ref")
        wrapped = node.get("allOf")
        if (
            ref is None
            and isinstance(wrapped, list)
            and len(wrapped) == 1
            and isinstance(wrapped[0], dict)
            and set(wrapped[0]) == {"$ref"}
        ):
            ref = wrapped[0]["$ref"]
            node = {k: v for k, v in node.items() if k != "allOf"}
        if ref is None:
            return node, chain
        prefix = "#/components/schemas/"
        if not isinstance(ref, str) or not ref.startswith(prefix) or components is None:
            return "unresolved_reference"
        name = ref[len(prefix) :]
        if name in chain:
            return "recursive"
        target = components.get(name)
        if not isinstance(target, dict):
            return "unresolved_reference"
        merged = {**target, **{k: v for k, v in node.items() if k != "$ref"}}
        return deref(merged, (*chain, name))

    def visit(raw: Any, path: str, depth: int, chain: tuple[str, ...]) -> Obj:
        nodes[0] += 1
        if nodes[0] > SCHEMA_MAX_NODES:
            raise SchemaTooLarge
        if not isinstance(raw, dict):
            return mark(path, "invalid")
        resolved = deref(raw, chain)
        if isinstance(resolved, str):
            return mark(path, resolved, raw.get("description"))
        node, chain = resolved
        description = node.get("description")
        for key in SCHEMA_WITHHELD:
            if key in node:
                withheld["defaults" if key == "default" else "examples"] += 1
        if depth > SCHEMA_MAX_DEPTH:
            return mark(path, "depth_limit", description)
        out: Obj = {k: node[k] for k in SCHEMA_KEEP if k in node}
        if isinstance(description, str) and description:
            out["description"] = description[:SCHEMA_DESCRIPTION_CHARS]
        rules = node.get("x-kubernetes-validations")
        if isinstance(rules, list) and rules:
            withheld["validation_rules"] += len(rules)
            out["x-kplatform-validation-rules"] = len(rules)
        if node.get("x-kubernetes-int-or-string") is True or node.get("format") == "int-or-string":
            # CRDs spell this as anyOf integer|string; built-in OpenAPI as format: int-or-string.
            out.pop("type", None)
            out.pop("format", None)
            out["x-kubernetes-int-or-string"] = True
            return out
        unions = [k for k in UNION_KEYS if k in node]
        if unions:
            branches = node.get("anyOf") if unions == ["anyOf"] else node.get("oneOf") if unions == ["oneOf"] else None
            scalars = (
                [b.get("type") for b in branches]
                if isinstance(branches, list)
                and branches
                and all(isinstance(b, dict) and set(b) <= {"type", "format"} for b in branches)
                else []
            )
            if scalars and all(t in SCALAR_TYPES for t in scalars) and "type" not in node:
                out["x-kplatform-scalar-union"] = sorted(set(scalars))
                return out
            return mark(path, "union", description)
        if node.get("x-kubernetes-embedded-resource") is True:
            return mark(path, "embedded_resource", description)
        kind = node.get("type")
        if kind is not None and kind not in SCHEMA_TYPES:
            return mark(path, "unknown_type", description)
        if "enum" in node:
            values = node["enum"]
            if not isinstance(values, list) or not all(
                v is None or isinstance(v, (str, int, float, bool)) for v in values
            ):
                return mark(path, "enum_values", description)
            out["enum"] = values[:500]
        props = node.get("properties")
        additional = node.get("additionalProperties")
        preserve = node.get("x-kubernetes-preserve-unknown-fields") is True
        if kind is None and not props and not isinstance(node.get("items"), dict):
            return mark(path, "preserve_unknown" if preserve else "untyped", description)
        if kind == "object" or props:
            out["type"] = "object"
            if isinstance(props, dict):
                out["properties"] = {
                    str(key): visit(child, f"{path}.{key}", depth + 1, chain) for key, child in props.items()
                }
            if isinstance(additional, dict):
                out["additionalProperties"] = visit(additional, path + "{}", depth + 1, chain)
            elif additional is True or (preserve and not props):
                return mark(path, "preserve_unknown", description)
            elif components is not None and not props:
                # Built-in OpenAPI objects without properties (RawExtension, FieldsV1) hold arbitrary
                # content; a CRD's structural schema instead prunes such an object to {}.
                return mark(path, "free_form", description)
            if preserve:
                out["x-kplatform-preserves-unknown"] = True  # extra keys are kept as-is
        elif kind == "array":
            child = node.get("items")
            if not isinstance(child, dict):
                return mark(path, "array_items", description)
            out["items"] = visit(child, path + "[]", depth + 1, chain)
        return out

    if isinstance(root, dict) and isinstance(root.get("properties"), dict):
        # Status is never written here and metadata uses a fixed editable subset: skip both subtrees.
        body = {k: v for k, v in root["properties"].items() if k not in {"status", "metadata", "apiVersion", "kind"}}
        root = {**root, "properties": body}
    top = visit(root, "$", 0, ())
    if top.get("type") == "object":
        top["properties"] = {
            "apiVersion": {"type": "string", "x-kplatform-fixed": True},
            "kind": {"type": "string", "x-kplatform-fixed": True},
            "metadata": FORM_METADATA,
            **(top.get("properties") or {}),
        }
        top["required"] = sorted({*[r for r in top.get("required") or [] if r != "status"], "metadata"})
    return {"schema": top, "unsupported": unsupported, "withheld": withheld, "nodes": nodes[0]}


# --------------------------------------------------------------------------- service


class Explorer:
    def __init__(self, kubernetes: Any):
        self.kubernetes = kubernetes
        self.session = kubernetes.session
        self.store = kubernetes.secret_store

    # ---------------------------------------------------------------- catalog

    def _catalog(self, principal: Any, cluster_id: uuid.UUID, refresh: bool = False) -> tuple[Any, Any, Obj]:
        cluster, api = self.kubernetes.api(principal, cluster_id)  # authorization on every call
        stamp = reviews.connection_stamp(self, cluster)
        with _LOCK:
            entry = _CACHE.get(cluster.id)
            if entry is not None and entry.stamp != stamp:
                _CACHE.pop(cluster.id, None)  # credential/context change invalidates
                entry = None
        age = clock() - entry.at if entry else None
        if entry and not refresh and age is not None and age <= CACHE_MAX_AGE:
            return cluster, api, {**entry.catalog, "cache": {"source": "cache", "age_seconds": round(age, 1)}}
        try:
            data = build_catalog(api)
        except CatalogUnavailable as exc:
            if entry and age is not None and age <= STALE_MAX_AGE:
                return (
                    cluster,
                    api,
                    {
                        **entry.catalog,
                        "cache": {"source": "stale", "age_seconds": round(age, 1), "refresh_error": exc.reason},
                    },
                )
            raise InvalidStateError(
                f"Kubernetes API discovery is unavailable ({exc.reason}); no catalog is shown",
                details={"reason": exc.reason},
            ) from None
        with _LOCK:
            _CACHE[cluster.id] = Entry(stamp, clock(), data)
        return cluster, api, {**data, "cache": {"source": "live", "age_seconds": 0.0}}

    def catalog(self, principal: Any, cluster_id: uuid.UUID, refresh: bool = False) -> Obj:
        _cluster, _api, data = self._catalog(principal, cluster_id, refresh)
        writable = can_write(principal)
        return {
            **{k: v for k, v in data.items() if k != "descriptors"},
            "descriptors": [public(d) | {"policy": classify(d, writable)} for d in data["descriptors"]],
            "limits": {
                "descriptors": MAX_DESCRIPTORS,
                "requests": MAX_DISCOVERY_REQUESTS,
                "concurrency": DISCOVERY_CONCURRENCY,
                "deadline_seconds": DISCOVERY_DEADLINE,
                "bytes": DISCOVERY_BYTES,
                "cache_max_age_seconds": CACHE_MAX_AGE,
            },
        }

    def _descriptor(self, principal: Any, cluster_id: uuid.UUID, ident: Identity) -> tuple[Any, Any, Obj]:
        cluster, api, data = self._catalog(principal, cluster_id)
        for d in data["descriptors"]:
            if (d["group"], d["version"], d["resource"]) == (ident.group, ident.version, ident.resource):
                return cluster, api, d
        if data.get("cache", {}).get("source") == "cache":
            cluster, api, data = self._catalog(principal, cluster_id, refresh=True)
            for d in data["descriptors"]:
                if (d["group"], d["version"], d["resource"]) == (ident.group, ident.version, ident.resource):
                    return cluster, api, d
        raise NotFoundError("This API resource is not served by the cluster (or was removed); refresh the catalog")

    def _get(
        self, cluster_id: uuid.UUID, api: Any, path: str, params: Obj | None, limit: int, *, served: bool = False
    ) -> Obj:
        """Bounded read. ``served`` marks collection/discovery paths whose 404 means the API is gone."""
        try:
            status, raw = api.request("GET", path, params=params, timeout=READ_DEADLINE, max_response_bytes=limit)
        except kc.ClusterAuthError:
            raise PermissionDeniedError("Kubernetes denied this read (credentials or RBAC)") from None
        except kc.KubernetesAPIError:
            raise InvalidStateError(
                "The Kubernetes response exceeded the explorer's size or time limit; narrow the namespace or page"
            ) from None
        except PlatformError:
            raise InvalidStateError("The Kubernetes API is unreachable; nothing is shown as empty") from None
        if len(raw) > limit:
            raise InvalidStateError("The Kubernetes response exceeded the explorer's size limit")
        if status == 404:
            if served:
                invalidate(cluster_id)
            raise NotFoundError("Not found: the object is gone, or the API is no longer served; refresh")
        if status in {401, 403}:
            raise PermissionDeniedError("Kubernetes denied this read (credentials or RBAC)")
        if status == 410:
            raise ConflictError("The list snapshot expired; restart the list")
        if status >= 400:
            raise InvalidStateError("Kubernetes rejected the read; response values withheld")
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            raise InvalidStateError("Kubernetes returned an unsupported response") from None
        if not isinstance(value, dict):
            raise InvalidStateError("Kubernetes returned an unsupported response")
        return value

    # ---------------------------------------------------------------- reads

    def listing(
        self,
        principal: Any,
        cluster_id: uuid.UUID,
        ident: Identity,
        namespace: str | None,
        limit: int = 100,
        token: str | None = None,
    ) -> Obj:
        cluster, api, d = self._descriptor(principal, cluster_id, ident)
        if "list" not in d["verbs"]:
            raise ValidationFailedError("Kubernetes does not allow listing this resource")
        path = collection(d, namespace)
        binding = hashlib.sha256(f"{cluster.id}|{path}".encode()).hexdigest()[:16]
        seen, upstream = read_token(token, binding)
        if seen >= LOGICAL_LIST_MAX:
            raise ValidationFailedError(f"Lists stop at {LOGICAL_LIST_MAX} objects; filter by namespace instead")
        size = max(1, min(limit, PAGE_MAX, LOGICAL_LIST_MAX - seen))
        params: Obj = {"limit": size}
        if upstream:
            params["continue"] = upstream
        page = self._get(cluster.id, api, path, params, LIST_BYTES, served=not namespace)
        items = page.get("items")
        if not isinstance(items, list):
            raise InvalidStateError("Kubernetes returned an unsupported list response")
        rows = [row(d, obj) for obj in items[:size] if isinstance(obj, dict)]
        meta = page.get("metadata") or {}
        upstream_next = meta.get("continue") if isinstance(meta.get("continue"), str) else None
        total = seen + len(rows)
        ceiling = bool(upstream_next) and total >= LOGICAL_LIST_MAX
        remaining = meta.get("remainingItemCount")
        return {
            "descriptor": public(d),
            "policy": classify(d, can_write(principal)),
            "items": rows,
            "continue_token": list_token(total, upstream_next, binding) if upstream_next and not ceiling else None,
            "coverage": {
                "returned": len(rows),
                "seen": total,
                "remaining_item_count": remaining if isinstance(remaining, int) else None,
                "complete": not upstream_next and len(items) <= size,
                "truncated": ceiling or len(items) > size,
                "logical_limit": LOGICAL_LIST_MAX,
            },
            "observed_at": utcnow().isoformat(),
        }

    def _object(self, principal: Any, cluster_id: uuid.UUID, target: Target) -> tuple[Any, Any, Obj, Obj]:
        cluster, api, d = self._descriptor(principal, cluster_id, target)
        if "get" not in d["verbs"]:
            raise ValidationFailedError("Kubernetes does not allow reading this resource")
        obj = self._get(cluster.id, api, item(d, target.namespace, target.name), None, OBJECT_BYTES)
        if not depth_ok(obj):
            raise InvalidStateError("This object is nested too deeply to inspect safely")
        meta = obj.get("metadata") or {}
        if target.expected_uid and meta.get("uid") != target.expected_uid:
            raise ConflictError("The object was replaced; refresh the selection")
        return cluster, api, d, obj

    def detail(self, principal: Any, cluster_id: uuid.UUID, target: Target) -> Obj:
        _cluster, _api, d, obj = self._object(principal, cluster_id, target)
        policy = classify(d, can_write(principal))
        result: Obj = {
            "descriptor": public(d),
            "policy": policy,
            "summary": row(d, obj),
            "observed_at": utcnow().isoformat(),
        }
        if policy["content"] == "registry":
            # The dedicated workload view already shows these kinds' YAML (Secrets never reach here).
            result["yaml"] = yaml.safe_dump(clean_for_edit(obj), sort_keys=False)
        elif policy["content"] == "secret_reveal":
            result["notice"] = "Secret values stay hidden; use the Secret view's audited reveal."
        else:
            result["notice"] = "Content is withheld until an authorized, audited reveal."
        return result

    def reveal(self, principal: Any, cluster_id: uuid.UUID, target: Target) -> Obj:
        require(principal, "secrets.reveal")
        _cluster, _api, d, obj = self._object(principal, cluster_id, target)
        if classify(d, False)["content"] == "secret_reveal":
            raise PermissionDeniedError("Secret values are revealed only through the Secret view's audited reveal")
        meta = obj.get("metadata") or {}
        audit.record(
            self.session,
            principal=principal,
            action="explorer.reveal",
            resource_type="kubernetes.dynamic_resource",
            resource_id=f"{cluster_id}/{d['group_version']}/{d['resource']}/"
            f"{target.namespace or '_cluster'}/{target.name}",
            details={"uid": meta.get("uid"), "kind": d["kind"], "group_version": d["group_version"]},
        )
        self.session.commit()
        return {
            "yaml": yaml.safe_dump(clean_for_view(obj), sort_keys=False),
            "edit_yaml": yaml.safe_dump(clean_for_edit(obj), sort_keys=False),
            "uid": meta.get("uid"),
            "resource_version": meta.get("resourceVersion"),
        }

    def schema(self, principal: Any, cluster_id: uuid.UUID, ident: Identity) -> Obj:
        """Audited, bounded form schema for one descriptor; never a falsely complete form.

        ``status`` is ``available`` (a form may be generated, with ``unsupported`` paths that
        stay YAML-only), ``missing`` (no published schema) or ``unavailable`` (the source could
        not be read within limits). Only ``available`` carries a schema.
        """
        require(principal, "secrets.reveal")
        _cluster, api, d = self._descriptor(principal, cluster_id, ident)
        result: Obj = {
            "group_version": d["group_version"],
            "resource": d["resource"],
            "kind": d["kind"],
            "source": "crd" if d["source"] == "crd" else "openapi_v3",
            "status": "missing",
            "reason": None,
            "schema": None,
            "unsupported": [],
            "withheld": {"defaults": 0, "examples": 0, "validation_rules": 0},
            "limits": {
                "document_bytes": SCHEMA_DOCUMENT_BYTES,
                "result_bytes": SCHEMA_RESULT_BYTES,
                "nodes": SCHEMA_MAX_NODES,
                "depth": SCHEMA_MAX_DEPTH,
            },
        }
        root: Obj | None = None
        components: Obj | None = None
        if d["source"] == "crd" and d["crd"]:
            _definition, selected, *_ = cr.resolve(api, d["crd"]["name"], d["version"], served=False)
            found = (selected.get("schema") or {}).get("openAPIV3Schema")
            root = found if isinstance(found, dict) and found else None
            if root is None:
                result["reason"] = "This CRD version publishes no OpenAPI schema"
        else:
            path = "/openapi/v3/" + group_path(d["group"], d["version"]).lstrip("/")
            document, reason = fetch(api, Budget(), path, SCHEMA_DOCUMENT_BYTES)
            if document is None:
                result["status"] = "missing" if reason == "removed" else "unavailable"
                result["reason"] = {
                    "removed": "The cluster publishes no OpenAPI v3 document for this group/version",
                    "forbidden": "Kubernetes denied reading the OpenAPI v3 document",
                    "too_large": "The OpenAPI v3 document exceeds the explorer's 8 MiB limit",
                }.get(reason, f"The OpenAPI v3 document could not be read ({reason})")
            else:
                found_kind = schema_for_kind(document, d["group"], d["version"], d["kind"])
                if found_kind is None:
                    result["reason"] = "The OpenAPI v3 document does not describe this kind"
                else:
                    root = found_kind[1]
                    components = (document.get("components") or {}).get("schemas")
        if root is not None:
            try:
                resolved = form_schema(root, components)
            except SchemaTooLarge:
                resolved = None
            size = len(json.dumps(resolved["schema"], separators=(",", ":"))) if resolved else 0
            if resolved is None or size > SCHEMA_RESULT_BYTES:
                result["status"] = "unavailable"
                result["reason"] = "The schema exceeds the generated-form limits; use the reviewed YAML editor"
            elif resolved["schema"].get("type") != "object" or resolved["schema"].get("x-kplatform-unsupported"):
                result["status"] = "unavailable"
                result["reason"] = "The schema is not a structural object schema; use the reviewed YAML editor"
            else:
                result.update(
                    status="available",
                    schema=resolved["schema"],
                    unsupported=resolved["unsupported"],
                    withheld=resolved["withheld"],
                )
        audit.record(
            self.session,
            principal=principal,
            action="explorer.schema",
            resource_type="kubernetes.dynamic_resource_schema",
            resource_id=f"{cluster_id}/{d['group_version']}/{d['resource']}",
            details={"kind": d["kind"], "status": result["status"], "source": result["source"]},
        )
        self.session.commit()
        return result

    # ---------------------------------------------------------------- mutations

    def _verify_live(self, cluster_id: uuid.UUID, api: Any, d: Obj) -> None:
        """Mutations re-check discovery for this group/version directly, never trusting the cache alone."""
        path = group_path(d["group"], d["version"])
        document = self._get(cluster_id, api, path, None, DISCOVERY_RESPONSE_BYTES, served=True)
        entry = next(
            (r for r in document.get("resources") or [] if isinstance(r, dict) and r.get("name") == d["resource"]),
            None,
        )
        verbs = {v for v in (entry or {}).get("verbs") or [] if isinstance(v, str) and TOKEN.fullmatch(v)}
        if (
            entry is None
            or entry.get("kind") != d["kind"]
            or bool(entry.get("namespaced")) != d["namespaced"]
            or verbs != set(d["verbs"])
        ):
            invalidate(cluster_id)
            raise ConflictError("API discovery for this resource changed; refresh the catalog and review again")

    def _definition_stamp(self, api: Any, d: Obj, namespace: str | None) -> Obj:
        definition, *_ = cr.resolve(api, d["crd"]["name"], d["version"], namespace)
        return cr.stamp(definition)

    def _desired(self, body: ReviewInput, d: Obj, mode: str, live: Obj | None) -> Obj:
        namespace = body.namespace if d["namespaced"] else None
        if body.action in {"create", "update"}:
            text = body.manifest.get_secret_value()
            if not text.strip():
                raise ValidationFailedError("Provide the object YAML for this action")
            objects = reviews.parse(text, namespace or "default", check_writable=mode == "workload")
            if len(objects) != 1:
                raise ValidationFailedError("The explorer changes exactly one object per review")
            obj = objects[0]
            meta = obj["metadata"]
            if obj.get("apiVersion") != d["group_version"] or obj.get("kind") != d["kind"]:
                raise ValidationFailedError("YAML apiVersion/kind differs from the selected resource")
            if meta.get("name") != body.name:
                raise ValidationFailedError("YAML name differs from the reviewed target")
            if d["namespaced"]:
                if (meta.get("namespace") or namespace) != namespace:
                    raise ValidationFailedError("YAML namespace differs from the reviewed target")
                meta["namespace"] = namespace
            elif "namespace" in meta:
                raise ValidationFailedError(f"{d['kind']} is cluster-scoped; remove metadata.namespace")
            if mode == "custom_resource":
                if any(k not in {"name", "namespace", "labels", "annotations"} for k in meta):
                    raise ValidationFailedError("Server and ownership metadata are read-only; use the revealed YAML")
                if cr.MARKER in (meta.get("annotations") or {}):
                    raise ValidationFailedError("The custom-resource review marker is reserved")
            if body.action == "create":
                if meta.get("uid") or meta.get("resourceVersion"):
                    raise ValidationFailedError("A new object cannot carry uid or resourceVersion")
                for section in ("labels", "annotations"):
                    if any(ownership_marker(k) for k in meta.get(section) or {}):
                        raise PermissionDeniedError("Integration ownership markers cannot be added here")
                return obj
            assert live is not None
            desired = reviews.candidate(obj, live)
            preserve_markers(desired, live)
            if "status" in live:
                # A replace must not wipe controller-owned status where no status subresource exists.
                desired["status"] = live["status"]
            return desired
        if body.action == "merge_patch":
            patch = bounded_mapping(body.patch.get_secret_value())
            if "status" in patch:
                raise ValidationFailedError("Status is controller-owned and cannot be patched here")
            for key in ("apiVersion", "kind"):
                if key in patch and patch[key] != (d["group_version"] if key == "apiVersion" else d["kind"]):
                    raise ValidationFailedError("A merge patch cannot change apiVersion or kind")
            meta = patch.get("metadata")
            if meta is not None:
                if not isinstance(meta, dict) or any(k not in {"labels", "annotations"} for k in meta):
                    raise ValidationFailedError("A merge patch may change only metadata labels and annotations")
                for section in ("labels", "annotations"):
                    values = meta.get(section)
                    if values is None:
                        continue
                    if not isinstance(values, dict) or any(
                        v is not None and not isinstance(v, str) for v in values.values()
                    ):
                        raise ValidationFailedError("Labels and annotations must be string values (or null)")
                    if any(ownership_marker(k) or k == cr.MARKER for k in values):
                        raise PermissionDeniedError("Integration ownership markers cannot be changed here")
            assert live is not None
            check_manifest({**live, **{k: v for k, v in patch.items() if k != "metadata"}})
            identity = {"uid": live["metadata"]["uid"], "resourceVersion": live["metadata"]["resourceVersion"]}
            return {**patch, "metadata": {**(meta or {}), **identity}}
        assert live is not None
        return {
            "apiVersion": "v1",
            "kind": "DeleteOptions",
            "propagationPolicy": "Background",
            "preconditions": {"uid": live["metadata"]["uid"], "resourceVersion": live["metadata"]["resourceVersion"]},
        }

    def _send(self, api: Any, d: Obj, action: str, namespace: str | None, name: str, payload: Obj, dry: bool) -> Obj:
        params: Obj = {"fieldManager": FIELD_MANAGER, "fieldValidation": "Strict"}
        if dry:
            params["dryRun"] = "All"
        if action == "create":
            return reviews.request(api, "POST", collection(d, namespace), payload, params=params)
        path = item(d, namespace, name)
        if action == "update":
            return reviews.request(api, "PUT", path, payload, params=params)
        if action == "merge_patch":
            return reviews.request(api, "PATCH", path, payload, params=params, content_type=kc.MERGE_PATCH)
        if dry:
            # Kubernetes reads DeleteOptions from the body when one is sent and then ignores the
            # dryRun query parameter: the dry-run flag must be in the body, or the delete is real.
            return reviews.request(api, "DELETE", path, {**payload, "dryRun": ["All"]}, params={"dryRun": "All"})
        return reviews.request(api, "DELETE", path, payload)

    def _check_target(self, body: Target, d: Obj) -> str | None:
        if not reviews.NAME.fullmatch(body.name):
            raise ValidationFailedError("Choose a valid resource name (lowercase DNS name)")
        if d["namespaced"] and not body.namespace:
            raise ValidationFailedError(f"{d['kind']} is namespaced; choose a namespace")
        if not d["namespaced"] and body.namespace:
            raise ValidationFailedError(f"{d['kind']} is cluster-scoped; remove the namespace")
        return body.namespace if d["namespaced"] else None

    def review(self, principal: Any, cluster_id: uuid.UUID, body: ReviewInput) -> Obj:
        require(principal, "clusters.write")
        cluster, api, d = self._descriptor(principal, cluster_id, body)
        policy = classify(d, True)["mutations"]
        if body.action not in policy["actions"]:
            raise PermissionDeniedError(policy["reason"] or "This action is not available for this resource")
        namespace = self._check_target(body, d)
        self._verify_live(cluster.id, api, d)
        definition_stamp = self._definition_stamp(api, d, namespace) if policy["mode"] == "custom_resource" else None
        path = item(d, namespace, body.name)
        live = reviews.optional(api, path)
        if body.action == "create":
            if live is not None:
                raise ConflictError("The object already exists; edit it instead")
        else:
            meta = (live or {}).get("metadata") or {}
            if (
                live is None
                or not body.expected_uid
                or not body.expected_resource_version
                or meta.get("uid") != body.expected_uid
                or meta.get("resourceVersion") != body.expected_resource_version
            ):
                raise ConflictError("The selected object changed or is missing; refresh it and review again")
            if meta.get("deletionTimestamp"):
                raise InvalidStateError("The object is already being deleted")
            check_manifest(live)
            owner = controller_owner(live)
            if owner and not body.acknowledge_controller:
                raise ConfirmationRequiredError(
                    f"This object is managed by {owner['kind']} {owner['name']}, which may revert or recreate it. "
                    "Acknowledge the controller to continue.",
                    details={"controller": owner},
                )
        desired = self._desired(body, d, str(policy["mode"]), live)
        planned = self._send(api, d, body.action, namespace, body.name, desired, dry=True)
        if body.action != "delete":
            meta = planned.get("metadata") or {}
            if (planned.get("apiVersion"), planned.get("kind"), meta.get("name"), meta.get("namespace")) != (
                d["group_version"],
                d["kind"],
                body.name,
                namespace,
            ):
                raise ValidationFailedError("Admission changed the target identity; review a stable name/namespace")
        changed = (
            reviews.fields(clean_for_edit(live) if live else {}, clean_for_edit(planned))
            if body.action != "delete"
            else []
        )
        sealed = self.store.seal(json.dumps(desired).encode())
        identifier = uuid.uuid4()
        live_meta = (live or {}).get("metadata") or {}
        row_ = CustomResourceReview(
            id=identifier,
            organization_id=cluster.organization_id,
            project_id=cluster.project_id,
            cluster_id=cluster.id,
            created_by=principal.subject,
            specification={
                "category": CATEGORY,
                "action": body.action,
                "group": d["group"],
                "version": d["version"],
                "resource": d["resource"],
                "kind": d["kind"],
                "namespaced": d["namespaced"],
                "mode": policy["mode"],
                "namespace": namespace,
                "name": body.name,
                "live": {"uid": live_meta.get("uid"), "resource_version": live_meta.get("resourceVersion")}
                if live
                else None,
                "connection": reviews.connection_stamp(self, cluster),
                "definition_stamp": definition_stamp,
                "planned_hash": reviews.digest(drift_comparable(planned)) if body.action != "delete" else None,
                "acknowledge_controller": body.acknowledge_controller,
                "attempted": False,
            },
            key_id=sealed.key_id,
            ciphertext=sealed.ciphertext,
            expires_at=utcnow() + REVIEW_LIFETIME,
        )
        self.session.add(row_)
        audit.record(
            self.session,
            principal=principal,
            action="explorer.review",
            resource_type="kubernetes.dynamic_resource",
            resource_id=row_.id,
            details={
                "action": body.action,
                "group_version": d["group_version"],
                "resource": d["resource"],
                "kind": d["kind"],
                "namespace": namespace,
                "name": body.name,
                "changed_field_count": len(changed),
            },
        )
        self.session.commit()
        return {
            "id": row_.id,
            "expires_at": row_.expires_at,
            "action": body.action,
            "group_version": d["group_version"],
            "resource": d["resource"],
            "kind": d["kind"],
            "namespace": namespace,
            "name": body.name,
            "fields": changed,
            "confirm": body.name,
            "notice": "Server dry run passed. Field paths only; values and raw admission responses are withheld.",
        }

    def execute(self, principal: Any, cluster_id: uuid.UUID, body: ExecuteInput) -> Obj:
        require(principal, "clusters.write")
        cluster, api = self.kubernetes.api(principal, cluster_id)
        record = self.session.scalar(
            select(CustomResourceReview)
            .where(CustomResourceReview.id == body.review_id, CustomResourceReview.cluster_id == cluster.id)
            .with_for_update()
        )
        if record is None or record.created_by != principal.subject or record.specification.get("category") != CATEGORY:
            raise NotFoundError("Explorer review not found")
        spec = dict(record.specification)
        if body.confirm != spec["name"]:
            raise ConfirmationRequiredError("Repeat the object name to confirm this change")
        if record.result:
            return record.result
        if spec.get("attempted"):
            raise InvalidStateError("This review was already attempted; inspect the object and review again")
        if record.expires_at < utcnow():
            raise InvalidStateError("Explorer review expired; review again")
        if reviews.connection_stamp(self, cluster) != spec["connection"]:
            raise ConflictError("The cluster connection changed after review; review again")
        _cluster, api, d = self._descriptor(
            principal, cluster_id, Identity(group=spec["group"], version=spec["version"], resource=spec["resource"])
        )
        if (d["kind"], d["namespaced"]) != (spec["kind"], spec["namespaced"]):
            raise ConflictError("API discovery for this resource changed; review again")
        policy = classify(d, True)["mutations"]
        if policy["mode"] != spec["mode"] or spec["action"] not in policy["actions"]:
            raise PermissionDeniedError(policy["reason"] or "This action is no longer available")
        self._verify_live(cluster.id, api, d)
        namespace, name, action = spec["namespace"], spec["name"], spec["action"]
        if spec["mode"] == "custom_resource" and self._definition_stamp(api, d, namespace) != spec["definition_stamp"]:
            raise ConflictError("The CRD definition changed after review; review again")
        live = reviews.optional(api, item(d, namespace, name))
        if action == "create":
            if live is not None:
                raise ConflictError("The object was created by someone else after review")
        else:
            meta = (live or {}).get("metadata") or {}
            if (
                live is None
                or {"uid": meta.get("uid"), "resource_version": meta.get("resourceVersion")} != spec["live"]
            ):
                raise ConflictError("The object changed after review; refresh it and review again")
        desired = json.loads(self.store.unseal(SealedSecret(record.key_id, record.ciphertext)))
        if action != "delete":
            planned = self._send(api, d, action, namespace, name, desired, dry=True)
            if reviews.digest(drift_comparable(planned)) != spec["planned_hash"]:
                raise ConflictError("Admission now produces a different result; review again")
        spec["attempted"] = True
        record.specification = spec
        self.session.commit()
        actual = self._send(api, d, action, namespace, name, desired, dry=False)
        actual_meta: Obj = actual["metadata"] if isinstance(actual.get("metadata"), dict) else {}
        result = {
            "action": action,
            "status": {
                "create": "created",
                "update": "updated",
                "merge_patch": "patched",
                "delete": "deletion_requested",
            }[action],
            "uid": actual_meta.get("uid") or (spec["live"] or {}).get("uid"),
            "group_version": d["group_version"],
            "resource": d["resource"],
            "kind": d["kind"],
            "namespace": namespace,
            "name": name,
        }
        record = self.session.get(CustomResourceReview, record.id)
        assert record is not None
        record.result = result
        audit.record(
            self.session,
            principal=principal,
            action="explorer." + action,
            resource_type="kubernetes.dynamic_resource",
            resource_id=record.id,
            details=result,
        )
        self.session.commit()
        return result

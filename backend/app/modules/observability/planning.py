"""Narrow reviewed Grafana overrides and conservative replacement admission."""

from __future__ import annotations

import copy
import json
from decimal import ROUND_CEILING, Decimal, InvalidOperation

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.errors import ValidationFailedError


class GrafanaSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    cpu_request_millicores: int = Field(default=500, ge=100, le=16000)
    cpu_limit_millicores: int = Field(default=2000, ge=100, le=32000)
    memory_request_mib: int = Field(default=512, ge=128, le=32768)
    memory_limit_mib: int = Field(default=1024, ge=512, le=65536)
    readiness_timeout_seconds: int = Field(default=5, ge=1, le=15)

    @model_validator(mode="after")
    def ordered(self):
        if self.cpu_request_millicores > self.cpu_limit_millicores:
            raise ValueError("Grafana CPU request must not exceed its limit")
        if self.memory_request_mib > self.memory_limit_mib:
            raise ValueError("Grafana memory request must not exceed its limit")
        return self


def apply(bundle, settings: GrafanaSettings | None):
    """Copy, preserving the encrypted archive and every unrelated pod setting."""
    result = copy.deepcopy(bundle)
    if settings is not None:
        container = result["components"]["grafana"]["deployment"]["spec"]["template"]["spec"]["containers"][0]
        resources = container.setdefault("resources", {})
        resources.setdefault("requests", {}).update(
            cpu=f"{settings.cpu_request_millicores}m", memory=f"{settings.memory_request_mib}Mi"
        )
        resources.setdefault("limits", {}).update(
            cpu=f"{settings.cpu_limit_millicores}m", memory=f"{settings.memory_limit_mib}Mi"
        )
        probe = container.get("readinessProbe", {})
        http = probe.get("httpGet", {})
        if http.get("path") != "/api/health" or http.get("scheme", "HTTP") != "HTTP":
            raise ValidationFailedError("Grafana overrides require the existing HTTP /api/health readiness probe")
        probe["timeoutSeconds"] = settings.readiness_timeout_seconds
    return result


def describe(bundle):
    container = bundle["components"]["grafana"]["deployment"]["spec"]["template"]["spec"]["containers"][0]
    return {
        "resources": {
            key: {
                resource: value
                for resource, value in container.get("resources", {}).get(key, {}).items()
                if resource in {"cpu", "memory"}
            }
            for key in ("requests", "limits")
        },
        "readiness_timeout_seconds": container.get("readinessProbe", {}).get("timeoutSeconds", 1),
    }


def quantity(value, *, cpu=False):
    """Fail closed for admission; never interpret invalid/unbounded quantities as zero."""
    factors: dict[str, int | Decimal] = {
        "Ki": 2**10,
        "Mi": 2**20,
        "Gi": 2**30,
        "Ti": 2**40,
        "Pi": 2**50,
        "Ei": 2**60,
        "n": Decimal("1e-9"),
        "u": Decimal("1e-6"),
        "m": Decimal("1e-3"),
        "k": 1000,
        "K": 1000,
        "M": 10**6,
        "G": 10**9,
        "T": 10**12,
        "P": 10**15,
        "E": 10**18,
    }
    try:
        text = str(value)
        number = None
        for suffix, factor in factors.items():
            if text.endswith(suffix):
                number = Decimal(text[: -len(suffix)]) * Decimal(factor)
                break
        if number is None:
            number = Decimal(text)
        if not number.is_finite() or number < 0 or number > 2**63:
            raise ValueError()
        return int((number * (1000 if cpu else 1)).to_integral_value(rounding=ROUND_CEILING))
    except (InvalidOperation, ValueError, TypeError, OverflowError):
        raise ValidationFailedError("Recovery capacity contains an invalid resource quantity") from None


def container_request(container, resource):
    resources = container.get("resources", {})
    # Kubernetes defaults an omitted request to a supplied limit.
    return quantity(
        resources.get("requests", {}).get(resource, resources.get("limits", {}).get(resource, 0)), cpu=resource == "cpu"
    )


def pod_request(spec, resource):
    running = sum(container_request(c, resource) for c in spec.get("containers", []))
    sidecars = peak = 0
    for container in spec.get("initContainers", []):
        requested = container_request(container, resource)
        if container.get("restartPolicy") == "Always":
            sidecars += requested
            peak = max(peak, sidecars)
        else:
            peak = max(peak, sidecars + requested)
    effective = max(running + sidecars, peak)
    pod_level = spec.get("resources", {}).get("requests", {}).get(resource)
    if pod_level is not None:
        effective = max(effective, quantity(pod_level, cpu=resource == "cpu"))
    return effective + quantity(spec.get("overhead", {}).get(resource, 0), cpu=resource == "cpu")


def capacity(k, bundle, node_name):
    node = k.get("node", node_name)
    conditions = {c["type"]: c["status"] for c in node.get("status", {}).get("conditions", [])}
    if conditions.get("Ready") != "True" or node.get("spec", {}).get("unschedulable"):
        raise ValidationFailedError("Replacement node must be Ready and schedulable")
    if any(conditions.get(key) == "True" for key in ("MemoryPressure", "DiskPressure", "PIDPressure")):
        raise ValidationFailedError("Replacement node reports resource pressure")
    allocatable = node.get("status", {}).get("allocatable", {})
    alloc_cpu = quantity(allocatable.get("cpu", 0), cpu=True)
    alloc_memory = quantity(allocatable.get("memory", 0))
    alloc_pods = quantity(allocatable.get("pods", 0))
    if not all([alloc_cpu, alloc_memory, alloc_pods]):
        raise ValidationFailedError("Replacement node lacks complete allocatable CPU, memory or pod capacity")
    inventory = json.loads(k.command("get", "pods", "-A", "-o", "json"))
    pods = inventory.get("items", [])
    if len(pods) > 1000 or inventory.get("metadata", {}).get("continue"):
        raise ValidationFailedError("Recovery admission requires a complete bounded pod inventory")
    existing = [
        p
        for p in pods
        if p.get("status", {}).get("phase") not in {"Succeeded", "Failed"}
        and p.get("spec", {}).get("nodeName") in {None, "", node_name}
    ]
    used_cpu = sum(pod_request(p.get("spec", {}), "cpu") for p in existing)
    used_memory = sum(pod_request(p.get("spec", {}), "memory") for p in existing)
    required_cpu = 100  # helper plus scheduling headroom
    required_memory = 512 * 1024**2  # helper limit plus headroom
    for part in bundle["components"].values():
        spec = part["deployment"]["spec"]["template"]["spec"]
        required_cpu += pod_request(spec, "cpu")
        memory = pod_request(spec, "memory")
        limits = sum(
            quantity(c.get("resources", {}).get("limits", {}).get("memory", 0)) for c in spec.get("containers", [])
        )
        required_memory += max(memory, limits)
        for container in spec.get("containers", []):
            cpu_limit = container.get("resources", {}).get("limits", {}).get("cpu")
            if cpu_limit is not None and quantity(cpu_limit, cpu=True) > alloc_cpu:
                raise ValidationFailedError("A reviewed container CPU limit exceeds replacement node capacity")
    if used_cpu + required_cpu > alloc_cpu:
        raise ValidationFailedError("Insufficient replacement CPU reservations for the reviewed restore")
    if used_memory + required_memory > alloc_memory:
        raise ValidationFailedError("Insufficient replacement memory for workloads, helper and reserve")
    if len(existing) + 5 > alloc_pods:
        raise ValidationFailedError("Insufficient replacement pod slots for workloads and helper")
    return {
        "node_uid": node["metadata"]["uid"],
        "allocatable_cpu_millicores": alloc_cpu,
        "allocatable_memory_bytes": alloc_memory,
        "existing_cpu_requests_millicores": used_cpu,
        "existing_memory_requests_bytes": used_memory,
        "restore_cpu_requests_and_reserve_millicores": required_cpu,
        "restore_memory_budget_bytes": required_memory,
        "existing_and_pending_pods": len(existing),
        "notice": "Admission uses reservations and restored memory limits, not a runtime memory guarantee. "
        "Unassigned pending pods are counted conservatively. Confirm physical host/VM headroom and storage; "
        "Kubernetes allocatable capacity cannot account for unrelated host applications.",
    }

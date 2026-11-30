"""Bounded image-reference validation and single-container Deployment updates."""

from __future__ import annotations

import ipaddress
import re

from app.core.errors import InvalidStateError, ValidationFailedError

COMPONENT = re.compile(r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*")
TAG = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")
DOMAIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")


def valid_reference(value: object) -> bool:
    """Explicit tag and/or SHA-256 digest; no URLs, credentials or expansions."""
    if not isinstance(value, str) or not 1 <= len(value) <= 253 or not value.isascii():
        return False
    parts = value.split("@")
    if len(parts) > 2:
        return False
    digest = len(parts) == 2
    if digest and not re.fullmatch(r"sha256:[0-9a-f]{64}", parts[1]):
        return False
    name = parts[0]
    tag = name.rfind(":") > name.rfind("/")
    if tag:
        name, selected = name.rsplit(":", 1)
        if not TAG.fullmatch(selected):
            return False
    if not tag and not digest:
        return False
    path = name.split("/")
    if len(path) > 1 and (path[0] == "localhost" or any(c in path[0] for c in ".:[")):
        registry = path.pop(0)
        if registry.startswith("["):
            closing = registry.find("]")
            if closing < 0:
                return False
            try:
                # Zone identifiers are host-specific and deliberately unsupported.
                if "%" in registry[1:closing]:
                    return False
                ipaddress.IPv6Address(registry[1:closing])
            except ValueError:
                return False
            host, port = registry[: closing + 1], registry[closing + 1 :]
        else:
            host, separator, number = registry.partition(":")
            port = separator + number
            if not all(DOMAIN.fullmatch(label) for label in host.split(".")):
                return False
        if port and (not re.fullmatch(r":[0-9]{1,5}", port) or not 1 <= int(port[1:]) <= 65535):
            return False
    return bool(path) and all(COMPONENT.fullmatch(part) is not None for part in path)


def containers(live):
    values = live.get("spec", {}).get("template", {}).get("spec", {}).get("containers", [])
    if not values or not all(isinstance(c, dict) and isinstance(c.get("name"), str) for c in values):
        raise InvalidStateError("A Deployment with named regular containers is required")
    if len({c["name"] for c in values}) != len(values):
        raise InvalidStateError("Deployment contains ambiguous container names")
    return values


def public_containers(live):
    return {
        "deployment_uid": live["metadata"]["uid"],
        "paused": bool(live.get("spec", {}).get("paused")),
        "containers": [
            {"name": c["name"], "current_image": c.get("image") if valid_reference(c.get("image")) else None}
            for c in containers(live)
        ],
    }


def change(live, desired, step):
    if live.get("spec", {}).get("paused"):
        raise InvalidStateError("Resume the Deployment before reviewing an image update")
    selected = next((c for c in containers(live) if c["name"] == step.container), None)
    if selected is None:
        raise ValidationFailedError("Choose one existing regular container; init containers are not supported")
    next(c for c in containers(desired) if c["name"] == step.container)["image"] = step.image
    return {
        "container": step.container,
        "before_image": selected.get("image") if valid_reference(selected.get("image")) else None,
        "after_image": step.image,
    }


def public_changes(items):
    changes = [item["image_change"] for item in items if item.get("image_change")]
    unique = []
    for value in changes:
        if value not in unique:
            unique.append(value)
    return {"image_changes": unique} if unique else {}

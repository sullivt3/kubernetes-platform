"""Concurrency guards for direct, authenticated workload actions (not approvals)."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from typing import Any

from app.core.errors import ConfirmationRequiredError, ConflictError, PlatformError, ValidationFailedError
from app.modules.kubernetes import client as kc
from app.modules.workloads.reviews import MutationOutcomeUnknown, ReviewDeadlineExceeded, optional, response, stamp


def merge(base: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in changes.items():
        result[key] = (
            merge(result[key], value)
            if isinstance(value, dict) and isinstance(result.get(key), dict)
            else copy.deepcopy(value)
        )
    return result


class ActionAPI:
    def __init__(
        self,
        api: kc.ClusterAPI,
        path: str,
        expected: dict[str, Any],
        related: tuple[str, dict[str, Any] | None] | None = None,
        on_failure: Callable[[str, str, str], None] | None = None,
    ):
        self.api, self.path, self.expected, self.related = api, path, expected, related
        self.on_failure = on_failure
        self.verify()

    def verify(self) -> None:
        current = stamp(optional(self.api, self.path))
        if current != self.expected:
            raise ConflictError("Action target changed or was replaced; refresh its details before trying again")
        if self.related:
            path, identity = self.related
            if stamp(optional(self.api, path)) != identity:
                raise ConflictError("Scaling policy changed or was replaced; refresh its details before trying again")

    def close(self) -> None:
        pass  # Do not close the pooled client owned by KubernetesService.

    def request(self, method: str, path: str, **kwargs: Any) -> tuple[int, bytes]:
        if method in {"GET", "HEAD", "OPTIONS"}:
            status, raw = self.api.request(method, path, **kwargs)
            if status >= 400:
                response(method, status, raw)
            return status, raw
        self.verify()
        body: Any = kwargs.get("body")
        body = json.loads(body) if isinstance(body, (bytes, str)) else copy.deepcopy(body)
        params = kwargs.get("params") or {}
        root = self.path if path == self.path + "/scale" else path
        live = optional(self.api, root) if method != "POST" else None
        identity = stamp(live)
        pinned = (
            self.expected
            if root == self.path
            else self.related[1]
            if self.related and root == self.related[0]
            else identity
        )
        if identity != pinned:
            raise ConflictError("Mutation target changed during this request")
        identity = pinned
        if method != "POST" and identity is None:
            raise ConflictError("Mutation target is missing; refresh before trying again")
        if method == "DELETE":
            body = {**(body or {}), "preconditions": identity}
        elif method in {"PATCH", "PUT"}:
            if kwargs.get("content_type") == kc.JSON_PATCH:
                body = [
                    {"op": "test", "path": f"/metadata/{key}", "value": value}
                    for key, value in (identity or {}).items()
                ] + body
            else:
                # PUT replaces an object: retain unrepresented spec/metadata fields.
                if method == "PUT":
                    body = merge(live or {}, body)
                body.setdefault("metadata", {}).update(identity or {})
        else:
            if method != "POST":
                raise ValidationFailedError("Unsupported workload mutation method")
        kwargs.update(body=json.dumps(body).encode(), params=params)
        try:
            status, raw = self.api.request(method, path, **kwargs)
        except ReviewDeadlineExceeded:
            if self.on_failure:
                self.on_failure(method, path, "workload_deadline_exceeded")
            raise
        except PlatformError:
            if self.on_failure:
                self.on_failure(method, path, "mutation_outcome_unknown")
            raise MutationOutcomeUnknown("Action outcome is uncertain; inspect live state before retrying") from None
        try:
            response(method, status, raw)
        except PlatformError as exc:
            if self.on_failure:
                self.on_failure(method, path, exc.code)
            raise
        return status, raw


def require_expected(expected: dict[str, Any] | None) -> dict[str, Any]:
    if not expected or not expected.get("uid") or not expected.get("resource_version"):
        raise ConfirmationRequiredError("Read the current target and supply expected_target UID/resource_version")
    return {"uid": expected["uid"], "resourceVersion": expected["resource_version"]}

"""Value-free explanations of Kubernetes request rejections.

Kubernetes ``Status`` responses carry structured causes (field path and reason)
and free-text messages. The messages often echo submitted values (``Invalid
value: "hunter2": ...``), so they are never passed through. Instead each cause is
reduced to its field path, its reason code and an explanation built only from
allowlisted message patterns whose captured parts describe cluster limits or
schema constants, never what the user submitted.
"""

from __future__ import annotations

import json
import re
from typing import Any

MAX_CAUSES = 50
FIELD = re.compile(r"[A-Za-z0-9_.\[\]/:-]{1,256}")

REASONS = {
    "FieldValueRequired": "a required value is missing",
    "FieldValueInvalid": "the value is invalid",
    "FieldValueNotSupported": "the value is not supported",
    "FieldValueDuplicate": "the value duplicates another entry",
    "FieldValueForbidden": "this field may not be set here",
    "FieldValueTooLong": "the value is too long",
    "FieldValueTooMany": "too many items",
    "FieldValueNotFound": "refers to something that does not exist",
    "FieldValueTypeInvalid": "the value has the wrong type",
    "FieldManagerConflict": "the field is owned by another field manager",
}

# (pattern searched in the cause message, explanation template using only the captured limits)
PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"provided port is not in the valid range\. The range of valid ports is (\d{1,5}-\d{1,5})"),
        "outside the cluster's valid node port range ({0})",
    ),
    (re.compile(r"provided port is already allocated"), "already allocated to another Service"),
    (re.compile(r"provided IP is already allocated"), "this IP address is already allocated to another Service"),
    (re.compile(r"provided IP is not in the valid range"), "outside the cluster's Service IP range"),
    (re.compile(r"field is immutable"), "cannot be changed after creation"),
    (re.compile(r"must be no more than (\d{1,9}) (characters|bytes)"), "must be no more than {0} {1}"),
    (re.compile(r"must be between (\d{1,9}) and (\d{1,9}), inclusive"), "must be between {0} and {1}"),
    (re.compile(r"must be greater than or equal to (\d{1,9})"), "must be at least {0}"),
    (re.compile(r"must be less than or equal to (\d{1,9})"), "must be at most {0}"),
    (re.compile(r"must be greater than (\d{1,9})"), "must be greater than {0}"),
    (re.compile(r"a lowercase RFC 1123 (label|subdomain)"), "must be a lowercase RFC 1123 {0}"),
    (re.compile(r"a valid IANA_SVC_NAME"), "must be a valid port name (at most 15 lowercase letters, digits and '-')"),
    (re.compile(r"must be a valid port number"), "must be a valid port number (1-65535)"),
    (re.compile(r"must match the regex"), "does not match the required format"),
    (re.compile(r"may not be specified when"), "may not be set together with another field's current setting"),
]
SUPPORTED = re.compile(r"supported values: ((?:\"[A-Za-z0-9_.:/-]{1,63}\"(?:, )?){1,20})")
UNKNOWN_FIELD = re.compile(r"(unknown|duplicate) field \"([A-Za-z0-9_.\[\]-]{1,256})\"")
WEBHOOK = re.compile(r"admission webhook \"([a-z0-9][-a-z0-9.]{0,252})\" denied the request")
POLICY = re.compile(
    r"ValidatingAdmissionPolicy '([a-z0-9][-a-z0-9.]{0,252})' with binding '([a-z0-9][-a-z0-9.]{0,252})'"
)
QUOTA = re.compile(r"exceeded quota: ([a-z0-9][-a-z0-9.]{0,252})")


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _explain(reason: str, message: str) -> str:
    for pattern, template in PATTERNS:
        match = pattern.search(message)
        if match:
            return template.format(*match.groups())
    if reason == "FieldValueNotSupported":
        match = SUPPORTED.search(message)
        if match:
            values = [v.strip('"') for v in match.group(1).split(", ") if v]
            return f"not a supported value (supported: {', '.join(values)})"
    return REASONS.get(reason, "rejected")


def explain(raw: bytes | str | dict[str, Any] | None) -> dict[str, Any]:
    """Reduce a Kubernetes Status body to value-free causes and admission/quota names."""
    try:
        value = raw if isinstance(raw, dict) else json.loads(raw or b"{}")
    except (ValueError, TypeError):
        value = {}
    if not isinstance(value, dict):
        value = {}
    causes: list[dict[str, Any]] = []
    raw_details = value.get("details")
    details: dict[str, Any] = raw_details if isinstance(raw_details, dict) else {}
    raw_causes = details.get("causes")
    listed: list[Any] = raw_causes if isinstance(raw_causes, list) else []
    for cause in listed[:MAX_CAUSES]:
        if not isinstance(cause, dict):
            continue
        field, reason, message = (_text(cause.get(key)) for key in ("field", "reason", "message"))
        causes.append(
            {
                "field": field if FIELD.fullmatch(field) else None,
                "reason": reason if reason in REASONS or re.fullmatch(r"[A-Za-z]{1,64}", reason) else None,
                "message": _explain(reason, message),
            }
        )
    top = _text(value.get("message"))
    for kind, field in UNKNOWN_FIELD.findall(top)[:MAX_CAUSES]:
        causes.append(
            {
                "field": field,
                "reason": "FieldValueNotFound" if kind == "unknown" else "FieldValueDuplicate",
                "message": "unknown field (not in this API version's schema)"
                if kind == "unknown"
                else "the field appears more than once",
            }
        )
    result: dict[str, Any] = {"causes": causes}
    webhook, policy, quota = WEBHOOK.search(top), POLICY.search(top), QUOTA.search(top)
    if webhook:
        result["admission"] = {"kind": "webhook", "name": webhook.group(1)}
    elif policy:
        result["admission"] = {"kind": "policy", "name": policy.group(1), "binding": policy.group(2)}
    if quota:
        result["quota"] = quota.group(1)
    return result


def summary(explained: dict[str, Any], limit: int = 3) -> str:
    """One readable sentence: failing fields and why, or the admission/quota that refused."""
    parts = [
        f"{c['field']}: {c['message']}" if c.get("field") else c["message"] for c in explained.get("causes", [])[:limit]
    ]
    more = len(explained.get("causes", [])) - limit
    if more > 0:
        parts.append(f"{more} more")
    admission = explained.get("admission")
    if admission:
        parts.append(
            f"denied by admission webhook {admission['name']}"
            if admission["kind"] == "webhook"
            else f"denied by ValidatingAdmissionPolicy {admission['name']} (binding {admission['binding']})"
        )
    if explained.get("quota"):
        parts.append(f"exceeds ResourceQuota {explained['quota']}")
    return "; ".join(parts)

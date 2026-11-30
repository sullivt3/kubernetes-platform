"""Bounded typed workflow inputs. References are data substitution, never code."""

from __future__ import annotations

import json
import re
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, ValidationError, model_validator

from app.core.errors import ValidationFailedError
from app.modules.custom_workflows.conditions import Condition, InputName, Primitive, StepId, validate_condition
from app.modules.custom_workflows.images import valid_reference
from app.modules.helm.catalog import values as validate_mapping
from app.modules.kubernetes.custom_resources import DNS, NAME

REFERENCE = re.compile(r"\$\{\{\s*inputs\.([a-z][a-z0-9_]{0,31})\s*\}\}")
FIELDS = {
    "namespace": "string",
    "name": "string",
    "replicas": "integer",
    "timeout_seconds": "integer",
    "revision": "integer",
    "container": "string",
    "image": "string",
}
ACTION_FIELDS = {
    "cluster.check": set(),
    "resource.scale": {"namespace", "name", "replicas"},
    "resource.restart": {"namespace", "name"},
    "resource.wait": {"namespace", "name", "timeout_seconds"},
    "resource.rollout_undo": {"namespace", "name", "revision", "timeout_seconds"},
    "resource.set_image": {"namespace", "name", "container", "image", "timeout_seconds"},
    "resource.run_job": {"namespace", "name", "timeout_seconds"},
}


class Variable(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["string", "integer", "boolean"]
    label: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, max_length=256)
    required: StrictBool | None = None
    default: Primitive | None = None
    enum: list[Primitive] | None = Field(default=None, min_length=1, max_length=32)
    minimum: StrictInt | None = Field(default=None, ge=-1000000000, le=1000000000)
    maximum: StrictInt | None = Field(default=None, ge=-1000000000, le=1000000000)
    min_length: StrictInt | None = Field(default=None, ge=0, le=253)
    max_length: StrictInt | None = Field(default=None, ge=0, le=253)

    @property
    def has_default(self) -> bool:
        return "default" in self.model_fields_set

    @property
    def needed(self) -> bool:
        return self.required if self.required is not None else not self.has_default

    def accepts(self, value: object) -> bool:
        expected = {"string": str, "integer": int, "boolean": bool}[self.type]
        if type(value) is not expected:
            return False
        if (
            isinstance(value, str)
            and self.type == "string"
            and not (self.min_length or 0) <= len(value) <= (self.max_length if self.max_length is not None else 253)
        ):
            return False
        if (
            isinstance(value, int)
            and self.type == "integer"
            and not (self.minimum if self.minimum is not None else -1000000000)
            <= value
            <= (self.maximum if self.maximum is not None else 1000000000)
        ):
            return False
        return self.enum is None or any(type(v) is type(value) and v == value for v in self.enum)

    @model_validator(mode="after")
    def valid(self):
        if self.needed and self.has_default:
            raise ValueError("Required inputs cannot also have defaults")
        if not self.needed and not self.has_default:
            raise ValueError("Optional inputs need defaults")
        if self.type != "integer" and (self.minimum is not None or self.maximum is not None):
            raise ValueError("Numeric bounds require integer inputs")
        if self.type != "string" and (self.min_length is not None or self.max_length is not None):
            raise ValueError("Length bounds require string inputs")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("Input range is reversed")
        if self.min_length is not None and self.max_length is not None and self.min_length > self.max_length:
            raise ValueError("Input length range is reversed")
        if self.enum is not None and (
            len({json.dumps(v) for v in self.enum}) != len(self.enum) or not all(self.accepts(v) for v in self.enum)
        ):
            raise ValueError("Enum entries must be distinct typed values within bounds")
        if self.has_default and not self.accepts(self.default):
            raise ValueError("Input default must satisfy its type, enum and bounds")
        return self

    def public(self):
        result = self.model_dump(exclude={"default", "required"}, exclude_none=True)
        result["required"] = self.needed
        if self.has_default:
            result["default"] = self.default
        return result


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal[
        "cluster.check",
        "resource.scale",
        "resource.restart",
        "resource.wait",
        "resource.rollout_undo",
        "resource.set_image",
        "resource.run_job",
    ]
    kind: Literal["Deployment", "StatefulSet", "DaemonSet", "Pod", "Job", "CronJob"] = "Deployment"
    namespace: str = Field(default="default", pattern=DNS, max_length=63)
    name: str = Field(default="", pattern=r"^$|" + NAME, max_length=253)
    container: str | None = Field(
        default=None, pattern=r"^[a-z0-9](?:[-a-z0-9]*[a-z0-9])?$", max_length=63, strict=True
    )
    image: StrictStr | None = Field(default=None, max_length=253)
    revision: int | None = Field(default=None, ge=1, le=1000000000, strict=True)
    replicas: int | None = Field(default=None, ge=0, le=1000, strict=True)
    timeout_seconds: int = Field(default=120, ge=1, le=600, strict=True)

    @model_validator(mode="after")
    def valid_action(self):
        if self.action != "cluster.check" and not self.name:
            raise ValueError("Resource name required")
        if self.action == "resource.scale" and (
            self.kind not in {"Deployment", "StatefulSet"} or self.replicas is None
        ):
            raise ValueError("Scaling requires a Deployment/StatefulSet and replica count")
        if self.action == "resource.restart" and self.kind != "Deployment":
            raise ValueError("Restart supports Deployments")
        if self.action == "resource.rollout_undo":
            if self.kind != "Deployment" or self.revision is None or self.replicas is not None:
                raise ValueError(
                    "Rollout undo requires a Deployment, explicit previous revision and no replica override"
                )
        elif self.revision is not None:
            raise ValueError("Revision is used only by rollout undo")
        if self.action == "resource.set_image":
            if (
                self.kind != "Deployment"
                or not self.container
                or not valid_reference(self.image)
                or self.replicas is not None
            ):
                raise ValueError(
                    "Image updates need a Deployment, regular container and tagged/digested image; "
                    "replica overrides are refused"
                )
        elif self.container is not None or self.image is not None:
            raise ValueError("Container and image are used only by image updates")
        if self.action == "resource.run_job" and (self.kind != "CronJob" or self.replicas is not None):
            raise ValueError("Run Job requires an existing CronJob and no replica override")
        if self.action == "resource.wait" and self.kind == "CronJob":
            raise ValueError("Readiness waits do not support CronJobs")
        return self


class TemplateStep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: StepId | None = None
    when: Condition | None = None
    action: Literal[
        "cluster.check",
        "resource.scale",
        "resource.restart",
        "resource.wait",
        "resource.rollout_undo",
        "resource.set_image",
        "resource.run_job",
    ]
    kind: Literal["Deployment", "StatefulSet", "DaemonSet", "Pod", "Job", "CronJob"] = "Deployment"
    namespace: StrictStr = "default"
    name: StrictStr = ""
    container: StrictStr | None = None
    image: StrictStr | None = None
    revision: StrictInt | StrictStr | None = None
    replicas: StrictInt | StrictStr | None = None
    timeout_seconds: StrictInt | StrictStr = 120


def substitute(value, inputs):
    if not isinstance(value, str):
        return value
    match = REFERENCE.fullmatch(value)
    if match:
        return inputs[match[1]]
    return REFERENCE.sub(
        lambda m: str(inputs[m[1]]) if isinstance(inputs[m[1]], str) else json.dumps(inputs[m[1]]), value
    )


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid")
    variables: dict[InputName, Variable] = Field(default_factory=dict, max_length=32)
    steps: list[TemplateStep] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def valid(self):
        used = set()
        previous: dict[str, str] = {}
        for index, step in enumerate(self.steps):
            identifier = step.id or "step-" + str(index + 1)
            if identifier in previous:
                raise ValueError("Workflow step identifiers must be unique")
            if step.when is not None:
                used.update(validate_condition(step.when, self.variables, previous))
            previous[identifier] = step.action
            probe = step.model_dump(exclude={"id", "when"})
            for field, expected in FIELDS.items():
                value = probe[field]
                if not isinstance(value, str):
                    continue
                if len(value) > 1024:
                    raise ValueError("Step parameter template exceeds 1,024 characters")
                names = REFERENCE.findall(value)
                if "${{" in REFERENCE.sub("", value) or "}}" in REFERENCE.sub("", value):
                    raise ValueError("Use input references without expressions")
                if not names:
                    continue
                if field not in ACTION_FIELDS[step.action]:
                    raise ValueError("References may fill only parameters used by this action")
                used.update(names)
                if any(n not in self.variables for n in names):
                    raise ValueError("Unknown workflow input reference")
                whole = REFERENCE.fullmatch(value)
                if whole and self.variables[whole[1]].type != expected:
                    raise ValueError("Whole parameter references must have the parameter's type")
                if not whole and expected != "string":
                    raise ValueError("Integer parameters require a whole input reference")
                placeholders = {
                    n: v.default if v.has_default else {"string": "placeholder", "integer": 1, "boolean": True}[v.type]
                    for n, v in self.variables.items()
                }
                if field == "image" and whole and not self.variables[whole[1]].has_default:
                    # The required image is checked at review; a valid stand-in
                    # validates the rest of this action's template now.
                    probe[field] = "example.invalid/app:placeholder"
                else:
                    probe[field] = substitute(value, placeholders)
            Step.model_validate(probe)
        if used != set(self.variables):
            raise ValueError("Every declared input must be referenced by a step")
        return self


class ReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    generation: int | None = Field(default=None, ge=1, strict=True)
    inputs: dict[InputName, Primitive] = Field(default_factory=dict, max_length=32)


def resolve(doc, supplied):
    if set(supplied) - set(doc.variables):
        raise ValidationFailedError("Unknown workflow inputs; values withheld")
    resolved = {}
    for name, variable in doc.variables.items():
        if name not in supplied and variable.needed:
            raise ValidationFailedError("Required workflow inputs are missing; values withheld")
        value = supplied.get(name, variable.default)
        if not variable.accepts(value):
            raise ValidationFailedError(
                "Workflow inputs must satisfy their declared types, enums and bounds; values withheld"
            )
        resolved[name] = value
    try:
        concrete = [
            Step.model_validate(
                {k: substitute(v, resolved) for k, v in step.model_dump(exclude={"id", "when"}).items()}
            )
            for step in doc.steps
        ]
    except (ValidationError, KeyError):
        raise ValidationFailedError(
            "Resolved inputs must satisfy supported action parameters and target naming rules; values withheld"
        ) from None
    return resolved, concrete


class UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        keys = [self.construct_object(key, deep=deep) for key, _ in node.value]
        if len(set(keys)) != len(keys):
            raise ValueError("Duplicate mapping keys")
        return super().construct_mapping(node, deep)


def parse_document(text):
    validate_mapping(text)
    try:
        return Document.model_validate(yaml.load(text, Loader=UniqueLoader))
    except (ValidationError, ValueError, TypeError, yaml.YAMLError, RecursionError):
        raise ValidationFailedError(
            "Use 1-20 supported steps and at most 32 typed non-secret inputs "
            "with valid defaults, bounds and references. "
            "Actions and kinds are fixed; credentials, expressions and raw input are withheld."
        ) from None

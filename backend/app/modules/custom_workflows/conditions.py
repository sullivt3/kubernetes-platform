"""Typed, non-recursive conditions over frozen inputs and earlier step results."""

from __future__ import annotations

import operator
import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, model_validator

InputName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
StepId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")]
Primitive = (
    Annotated[StrictStr, Field(max_length=253)]
    | Annotated[StrictInt, Field(ge=-1000000000, le=1000000000)]
    | StrictBool
)
RESULT_FIELDS = {
    "cluster.check": {"ready_nodes": "integer"},
    "resource.scale": {"accepted": "boolean"},
    "resource.restart": {"accepted": "boolean"},
    "resource.wait": {"ready": "boolean"},
    "resource.rollout_undo": {"accepted": "boolean", "ready": "boolean"},
    "resource.set_image": {"accepted": "boolean", "ready": "boolean"},
    "resource.run_job": {"accepted": "boolean", "completed": "boolean"},
}
COMPARISONS = {
    "eq": operator.eq,
    "ne": operator.ne,
    "gt": operator.gt,
    "gte": operator.ge,
    "lt": operator.lt,
    "lte": operator.le,
}
UNKNOWN = object()
MISSING = object()


class Predicate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input: InputName | None = None
    step: StepId | None = None
    field: Literal["status", "ready_nodes", "accepted", "ready", "completed"] | None = None
    operator: Literal["eq", "ne", "gt", "gte", "lt", "lte"] = "eq"
    value: Primitive

    @model_validator(mode="after")
    def source(self):
        if (self.input is None) == (self.step is None):
            raise ValueError("A condition needs exactly one input or earlier step source")
        if (self.step is not None) != (self.field is not None):
            raise ValueError("Only step conditions require a result field")
        return self


class All(BaseModel):
    model_config = ConfigDict(extra="forbid")
    all: list[Predicate] = Field(min_length=1, max_length=8)


class AnyOf(BaseModel):
    model_config = ConfigDict(extra="forbid")
    any: list[Predicate] = Field(min_length=1, max_length=8)


Condition = Predicate | All | AnyOf


def clauses(condition):
    return (
        [condition]
        if isinstance(condition, Predicate)
        else condition.all
        if isinstance(condition, All)
        else condition.any
    )


def validate_condition(condition, variables, previous):
    used = set()
    for clause in clauses(condition):
        if clause.input is not None:
            if clause.input not in variables:
                raise ValueError("Condition references an undeclared input")
            used.add(clause.input)
            kind = variables[clause.input].type
        else:
            if clause.step not in previous:
                raise ValueError(
                    "Conditions can reference only earlier steps; cycles and forward references are forbidden"
                )
            if clause.field == "status":
                kind = "string"
                if clause.value not in {"completed", "skipped"}:
                    raise ValueError("Only completed/skipped statuses are available; action failure stops the run")
            else:
                kind = RESULT_FIELDS[previous[clause.step]].get(clause.field)
                if kind is None:
                    raise ValueError("The source action does not return this result field")
        if type(clause.value) is not {"string": str, "integer": int, "boolean": bool}[kind]:
            raise ValueError("Condition constants must have the source field's strict type")
        if kind != "integer" and clause.operator not in {"eq", "ne"}:
            raise ValueError("Ordering comparisons require integers")
    return used


def predicate_values(clause, inputs, results):
    value = (
        inputs.get(clause.input, MISSING)
        if clause.input is not None
        else results.get(clause.step, {}).get(clause.field, MISSING)
    )
    if value is MISSING:
        # A skipped producer has no result fields, including for a not-equal comparison.
        return {False}
    if value is UNKNOWN:
        # ready_nodes is a positive count. These representatives cover every region
        # for a single integer comparison; combinations conservatively overapproximate.
        expected = clause.value
        candidates = {
            1,
            1000000000,
            max(1, min(1000000000, expected)),
            max(1, min(1000000000, expected - 1)),
            max(1, min(1000000000, expected + 1)),
        }
        return {COMPARISONS[clause.operator](n, expected) for n in candidates}
    if type(value) is not type(clause.value):
        raise ValueError("Recorded condition result has the wrong type")
    return {COMPARISONS[clause.operator](value, clause.value)}


def possibilities(condition, inputs, results):
    if condition is None:
        return {True}
    choices = [predicate_values(c, inputs, results) for c in clauses(condition)]
    if isinstance(condition, AnyOf):
        return ({True} if any(True in c for c in choices) else set()) | (
            {False} if all(False in c for c in choices) else set()
        )
    return ({True} if all(True in c for c in choices) else set()) | (
        {False} if any(False in c for c in choices) else set()
    )


def successful_result(action, result):
    output: dict[str, Any] = {"status": "completed"}
    for field, kind in RESULT_FIELDS[action].items():
        value = result.get(field)
        if type(value) is not {"integer": int, "boolean": bool}[kind]:
            raise ValueError("Unexpected step result type")
        if kind == "integer" and isinstance(value, int) and not 1 <= value <= 1000000000:
            raise ValueError("Unexpected step result range")
        if kind == "boolean" and value is not True:
            raise ValueError("An unsuccessful action cannot complete a branch step")
        output[field] = value
    if action == "resource.run_job":
        name = result.get("job_name")
        if not isinstance(name, str) or not re.fullmatch(r"kwf-[a-f0-9]{32}", name):
            raise ValueError("Unexpected Job name")
        output["job_name"] = name
    return output


def count_regions(templates):
    """Represent every comparison interval without enumerating arbitrary node counts."""
    counts: dict[str, set[int]] = {}
    for template in templates:
        if template.when is None:
            continue
        for clause in clauses(template.when):
            if clause.step is not None and clause.field == "ready_nodes":
                points = counts.setdefault(clause.step, {1})
                for point in (clause.value, clause.value + 1):
                    if 1 <= point <= 1000000000:
                        points.add(point)
    return {name: frozenset(points) for name, points in counts.items()}


def refine(condition, inputs, results, worlds, counts, limit):
    """Partition count domains, preserving correlations between later conditions.

    A world is a product of allowed integer regions. Short-circuit partitions keep
    unions exact without evaluating a Cartesian product of arbitrary observations.
    """
    if condition is None:
        return {True: worlds}
    is_any = isinstance(condition, AnyOf)
    output: dict[bool, list[dict[str, frozenset[int]]]] = {True: [], False: []}
    pending = worlds
    predicates = clauses(condition)
    for index, clause in enumerate(predicates):
        following: list[dict[str, frozenset[int]]] = []
        for world in pending:
            symbolic = clause.step is not None and results.get(clause.step, {}).get(clause.field, MISSING) is UNKNOWN
            if symbolic:
                domain = world.get(clause.step, counts[clause.step])
                choices = []
                for truth in (False, True):
                    subset = frozenset(n for n in domain if COMPARISONS[clause.operator](n, clause.value) is truth)
                    if subset:
                        choices.append((truth, {**world, clause.step: subset}))
            else:
                choices = [(truth, world) for truth in predicate_values(clause, inputs, results)]
            for truth, narrowed in choices:
                if truth is is_any:  # True ends OR; False ends AND.
                    output[truth].append(narrowed)
                elif index == len(predicates) - 1:
                    output[not is_any].append(narrowed)
                else:
                    following.append(narrowed)
            if sum(len(v) for v in output.values()) + len(following) > limit:
                raise ValueError("Branch conditions exceed the supported symbolic-region budget")
        pending = following
    # Equivalent regions can arise through repeated clauses; retain each only once.
    result = {}
    for truth, regions in output.items():
        unique = {
            tuple(sorted((name, tuple(sorted(values))) for name, values in region.items())): region
            for region in regions
        }
        if unique:
            result[truth] = list(unique.values())
    return result

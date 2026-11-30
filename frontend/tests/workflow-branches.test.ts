import { describe, expect, it } from "vitest";
import { BRANCH_TEMPLATE, conditionText, executionLabel } from "@/features/custom-workflows/branches";
import { parse } from "yaml";

describe("workflow branches", () => {
  it("describes input and earlier-result conditions without evaluating expressions", () => {
    expect(conditionText({ all: [{ input: "deploy", operator: "eq", value: true }, { step: "health", field: "ready_nodes", operator: "gte", value: 2 }] })).toBe('input deploy equals true AND health.ready_nodes is at least 2');
    expect(conditionText({ any: [{ step: "one", field: "status", operator: "eq", value: "skipped" }, { input: "mode", operator: "ne", value: "test" }] })).toBe('one.status equals "skipped" OR input mode does not equal "test"');
  });
  it("distinguishes skipped decisions, failures and unreached steps", () => {
    expect(executionLabel("skipped", "succeeded")).toBe("Skipped · condition false");
    expect(executionLabel("pending", "running")).toBe("Decision recorded · action pending");
    expect(executionLabel("pending", "failed")).toBe("Failed or interrupted");
    expect(executionLabel("not_started", "failed")).toBe("Not reached · earlier failure");
    expect(executionLabel("pending", "cancelled")).toBe("Cancelled before completion");
  });
  it("ships an editable example with unique backward references and literal actions", () => {
    const doc = parse(BRANCH_TEMPLATE);
    expect(doc.variables.deploy.type).toBe("boolean");
    expect(doc.steps.map((s: { id: string }) => s.id)).toEqual(["health", "deploy", "ready", "unchanged"]);
    expect(doc.steps[1].name).toBe("${{ inputs.target }}");
    expect(doc.steps[1].when.all[1].step).toBe("health");
    expect(doc.steps[3].when.value).toBe("skipped");
  });
});

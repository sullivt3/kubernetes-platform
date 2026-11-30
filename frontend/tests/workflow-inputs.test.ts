import { describe, expect, it } from "vitest";
import { defaultInputs, reviewInputs, type InputSchema, type DraftInputs, type Variable } from "@/features/custom-workflows/inputs";

const schema: InputSchema = { generation: 3, variables: {
  target: { type: "string", required: true, min_length: 1, max_length: 63 },
  replicas: { type: "integer", required: false, default: 0, minimum: 0, maximum: 5 },
  flag: { type: "boolean", required: false, default: false },
  zone: { type: "string", required: false, default: "test", enum: ["test", "prod"] },
} };

describe("workflow run inputs", () => {
  it("preserves zero/false defaults and typed overrides", () => {
    expect(defaultInputs(schema)).toEqual({ replicas: "0", flag: "false", zone: "test" });
    expect(reviewInputs(schema, { ...defaultInputs(schema), target: "proof", replicas: "2", flag: "true" })).toEqual({ target: "proof", replicas: 2, flag: true, zone: "test" });
  });
  it("omits absent optional values for server defaults", () => {
    expect(reviewInputs(schema, { target: "proof", replicas: "" })).toEqual({ target: "proof" });
  });
  it.each(["1.5", "2e1", "true", "NaN", "-1", "6", "999999999999999999999999"])("rejects invalid replica input %s", (replicas) => {
    expect(() => reviewInputs(schema, { target: "proof", replicas })).toThrow();
  });
  it("checks required inputs, booleans, lengths and enums without echoing values", () => {
    const cases: DraftInputs[] = [{}, { target: "" }, { target: "x".repeat(64) }, { target: "proof", flag: "FALSE" }, { target: "proof", zone: "private-value-fixture" }];
    for (const input of cases) expect(() => reviewInputs(schema, input)).toThrow();
    try { reviewInputs(schema, { target: "proof", zone: "private-value-fixture" }); } catch (e) { expect(String(e)).not.toContain("private-value-fixture"); }
  });
  it("does not treat inherited object properties as supplied inputs", () => {
    const variable: Variable = { type: "string", required: true };
    expect(() => reviewInputs({ generation: 1, variables: Object.fromEntries([["constructor", variable]]) }, {})).toThrow();
  });
});

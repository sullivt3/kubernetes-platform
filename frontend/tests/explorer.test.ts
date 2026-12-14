import { describe, expect, it } from "vitest";
import { parse } from "yaml";

import type { ExplorerCatalog, ExplorerDescriptor } from "@/lib/api/explorer";
import { explorerHref, explorerState, filterCatalog, ownerHref, resolveSelection, selectType, splitGroupVersion, updateExplorer } from "@/features/explorer/explorer-state";
import {
  controlFor, documentToYaml, emptyContainer, getAt, moveItem, newDocument, parseScalar, removeAt, setAt,
  undescribedFields, unsupportedValues, validate, yamlToDocument, type Json, type Schema,
} from "@/features/explorer/schema-model";

const policy = { list: true, get: true, content: "withheld" as const, registry_key: null, mutations: { mode: null, enabled: false, actions: [], reason: "inspect only" }, subresources: "" };
function descriptor(over: Partial<ExplorerDescriptor>): ExplorerDescriptor {
  return {
    group: "example.com", version: "v1", group_version: "example.com/v1", resource: "widgets", kind: "Widget", namespaced: true,
    verbs: ["get", "list"], short_names: ["wd"], preferred_version: "v1", preferred: true, source: "crd", schema: "structural",
    subresources: [], crd_definition: "widgets.example.com", policy, ...over,
  };
}
function catalog(descriptors: ExplorerDescriptor[], partial: ExplorerCatalog["partial"] = [], truncated = false): ExplorerCatalog {
  return { descriptors, partial, truncated, rejected_entries: 0, requests: 3, bytes: 10, fetched_at: "", cache: { source: "live", age_seconds: 0 }, limits: {} };
}

describe("explorer URL identity and history", () => {
  it("round-trips type, namespace, filter and a UID-pinned object with its tab", () => {
    const query = updateExplorer(new URLSearchParams(), "a", { api: "apps/v1", res: "deployments", ns: "web", filter: "api", obj: "front", objNs: "web", uid: "u1", tab: "content" });
    expect(explorerState(query, "a")).toEqual({
      selection: { group: "apps", version: "v1", resource: "deployments" }, invalid: false, namespace: "web", search: "", allVersions: false, filter: "api",
      target: { name: "front", namespace: "web", uid: "u1", tab: "content" },
    });
    expect(explorerState(updateExplorer(query, "a", { obj: "", objNs: "", uid: "", tab: "" }), "a").target).toBeNull();
    expect(explorerState(query, "a").target?.uid).toBe("u1"); // earlier history entry unchanged
  });
  it("reads the core group and rejects malformed identities without guessing", () => {
    expect(splitGroupVersion("v1")).toEqual({ group: "", version: "v1" });
    expect(splitGroupVersion("Apps/v1")).toBeNull();
    expect(splitGroupVersion("a/b/c")).toBeNull();
    expect(explorerState(new URLSearchParams("cluster=a&api=apps/v1&res=../secrets"), "a")).toMatchObject({ selection: null, invalid: true });
    expect(explorerState(new URLSearchParams("cluster=a&api=v1&res=pods&obj=x&tab=bogus"), "a").target?.tab).toBe("overview");
    expect(explorerState(new URLSearchParams("cluster=a&api=v1&res=pods&obj=a/b"), "a").target).toBeNull();
  });
  it("cannot carry a selection or object across clusters", () => {
    const old = new URLSearchParams("cluster=a&api=v1&res=pods&ns=x&obj=p&uid=1&q=pod&all=1");
    expect(explorerState(old, "b")).toMatchObject({ selection: null, target: null, search: "" });
    expect(updateExplorer(old, "b", {}).toString()).toBe("cluster=b");
  });
  it("keeps the namespace only for namespaced types when switching type", () => {
    expect(selectType(descriptor({ namespaced: false }), "web")).toMatchObject({ ns: "", obj: "" });
    expect(selectType(descriptor({}), "web")).toMatchObject({ ns: "web", api: "example.com/v1", res: "widgets" });
  });
});

describe("explorer catalog selection", () => {
  const v1 = descriptor({});
  const beta = descriptor({ version: "v1beta1", group_version: "example.com/v1beta1", preferred: false });
  it("never substitutes another version for a missing selection", () => {
    const result = resolveSelection(catalog([beta]), { group: "example.com", version: "v1", resource: "widgets" });
    expect(result).toEqual({ state: "missing", alternatives: [beta] });
  });
  it("labels a selection missing from a partial catalog with the failing source", () => {
    expect(resolveSelection(catalog([], [{ source: "example.com/v1", reason: "forbidden" }]), { group: "example.com", version: "v1", resource: "widgets" }))
      .toMatchObject({ state: "partial", reason: "forbidden", source: "example.com/v1" });
    expect(resolveSelection(catalog([], [{ source: "catalog", reason: "descriptor_limit" }], true), { group: "x.io", version: "v1", resource: "things" }))
      .toMatchObject({ state: "partial", reason: "descriptor_limit" });
    expect(resolveSelection(catalog([v1]), { group: "example.com", version: "v1", resource: "widgets" })).toEqual({ state: "found", descriptor: v1 });
  });
  it("filters by kind, resource, group and short name; preferred versions unless all", () => {
    expect(filterCatalog([v1, beta], "", false)).toEqual([v1]);
    expect(filterCatalog([v1, beta], "WD", true)).toEqual([v1, beta]);
    expect(filterCatalog([descriptor({ group: "", group_version: "v1", kind: "Pod", resource: "pods", short_names: [] })], "core", false)).toHaveLength(1);
  });
  it("links owners to dedicated workspaces or one unambiguous explorer type", () => {
    expect(ownerHref("a", catalog([]), { kind: "Deployment", name: "web" }, "apps")).toContain("/workloads/deployments?");
    const owner = descriptor({ kind: "Gadget", resource: "gadgets", policy: { ...policy } });
    const href = ownerHref("a", catalog([owner]), { kind: "Gadget", name: "g1" }, "apps")!;
    expect(explorerState(new URLSearchParams(href.split("?")[1]), "a")).toMatchObject({ selection: { resource: "gadgets" }, target: { name: "g1", namespace: "apps" } });
    const twin = descriptor({ group: "other.io", group_version: "other.io/v1", kind: "Gadget", resource: "gadgets" });
    expect(ownerHref("a", catalog([owner, twin]), { kind: "Gadget", name: "g1" }, "apps")).toBeNull();
    expect(explorerHref("a", descriptor({ namespaced: false }), { name: "c", namespace: "ignored" })).not.toContain("objNs");
  });
});

const schema: Schema = {
  type: "object",
  required: ["metadata", "spec"],
  properties: {
    apiVersion: { type: "string", "x-kplatform-fixed": true },
    kind: { type: "string", "x-kplatform-fixed": true },
    metadata: { type: "object", required: ["name"], properties: { name: { type: "string" }, labels: { type: "object", additionalProperties: { type: "string" } } } },
    spec: {
      type: "object",
      required: ["size"],
      properties: {
        size: { type: "integer", minimum: 1, maximum: 10 },
        ratio: { type: "number", exclusiveMinimum: true, minimum: 0 },
        mode: { type: "string", enum: ["Fast", "Safe"] },
        enabled: { type: "boolean" },
        note: { type: "string", nullable: true, maxLength: 5, pattern: "^[a-z]+$" },
        port: { "x-kubernetes-int-or-string": true },
        amount: { "x-kplatform-scalar-union": ["number", "string"] },
        tags: { type: "array", items: { type: "string" }, "x-kubernetes-list-type": "set", maxItems: 2 },
        rules: { type: "array", items: { type: "object", required: ["name"], properties: { name: { type: "string" }, weight: { type: "integer" } } }, "x-kubernetes-list-type": "map", "x-kubernetes-list-map-keys": ["name"] },
        limits: { type: "object", additionalProperties: { type: "object", properties: { max: { type: "integer" } } }, maxProperties: 2 },
        raw: { "x-kplatform-unsupported": "preserve_unknown" },
        loop: { "x-kplatform-unsupported": "recursive" },
      },
    },
  },
};

describe("schema-driven form model", () => {
  it("maps every declared construct to a control, and marks the rest unsupported", () => {
    const spec = schema.properties!.spec.properties!;
    expect(Object.fromEntries(Object.entries(spec).map(([k, v]) => [k, controlFor(v)]))).toEqual({
      size: "integer", ratio: "number", mode: "enum", enabled: "boolean", note: "string", port: "int-or-string", amount: "scalar-union",
      tags: "array", rules: "array", limits: "map", raw: "unsupported", loop: "unsupported",
    });
    expect(controlFor(schema.properties!.apiVersion)).toBe("fixed");
    expect(controlFor({})).toBe("unsupported");
    expect(emptyContainer(spec.rules.items!)).toEqual({});
    expect(emptyContainer(spec.size)).toBeUndefined(); // scalars need typed input; nothing invented
  });
  it("edits nested arrays and maps immutably", () => {
    let doc: Json = { spec: { rules: [{ name: "a" }], limits: {} } };
    const before = JSON.stringify(doc);
    doc = setAt(doc, ["spec", "rules", 1], { name: "b", weight: 2 });
    doc = setAt(doc, ["spec", "limits", "cpu", "max"], 4);
    doc = moveItem(doc, ["spec", "rules"], 1, 0);
    expect(getAt(doc, ["spec", "rules", 0, "name"])).toBe("b");
    expect(getAt(doc, ["spec", "limits", "cpu"])).toEqual({ max: 4 });
    doc = removeAt(doc, ["spec", "rules", 0]);
    expect(getAt(doc, ["spec", "rules"])).toEqual([{ name: "a" }]);
    expect(removeAt({ a: 1, b: 2 }, ["a"])).toEqual({ b: 2 });
    expect(JSON.stringify({ spec: { rules: [{ name: "a" }], limits: {} } })).toBe(before);
  });
  it("parses typed input without silent coercion", () => {
    const spec = schema.properties!.spec.properties!;
    expect(parseScalar(spec.size, "3")).toEqual({ ok: true, value: 3 });
    expect(parseScalar(spec.size, "3.5").ok).toBe(false);
    expect(parseScalar(spec.size, "9007199254740993").ok).toBe(false);
    expect(parseScalar(spec.ratio, "0.25")).toEqual({ ok: true, value: 0.25 });
    expect(parseScalar(spec.ratio, "1x").ok).toBe(false);
    expect(parseScalar(spec.port, "8080")).toEqual({ ok: true, value: 8080 });
    expect(parseScalar(spec.port, "http")).toEqual({ ok: true, value: "http" });
    expect(parseScalar(spec.amount, "1.5")).toEqual({ ok: true, value: 1.5 });
    expect(parseScalar(spec.amount, "500m")).toEqual({ ok: true, value: "500m" });
    expect(parseScalar(spec.enabled, "yes").ok).toBe(false);
  });
  it("validates required, nullable, enum, bounds, pattern, list and map constraints", () => {
    const doc: Json = {
      apiVersion: "example.com/v1", kind: "Widget", metadata: {},
      spec: { size: 11, ratio: 0, mode: "Slow", enabled: "true", note: "TOOLONG", tags: ["x", "x", "y"], rules: [{ name: "a" }, { name: "a" }, {}], limits: { a: {}, b: {}, c: { max: "1" } } },
    };
    const messages = validate(schema, doc).map((i) => `${i.path}: ${i.message}`);
    expect(messages).toEqual(expect.arrayContaining([
      "$.metadata.name: Required", "$.spec.size: Must be at most 10", "$.spec.ratio: Must be greater than 0", "$.spec.mode: Choose one of the allowed values",
      "$.spec.enabled: Expected boolean", "$.spec.note: Must be at most 5 characters", "$.spec.note: Does not match the required pattern",
      "$.spec.tags: Allows at most 2 items", "$.spec.tags: Items must be unique", "$.spec.rules: Items must have unique name", "$.spec.rules[2].name: Required",
      "$.spec.limits: Allows at most 2 entries", "$.spec.limits.c.max: Expected integer",
    ]));
    expect(validate(schema, { metadata: { name: "x" }, spec: { size: 2, note: null } })).toEqual([]);
    expect(validate(schema, { metadata: { name: "x" }, spec: { size: 2, mode: null } }).map((i) => i.message)).toEqual(["null is not allowed here"]);
  });
  it("keeps undescribed fields and reports unsupported values instead of dropping them", () => {
    const doc: Json = { metadata: { name: "x" }, spec: { size: 1, future: { a: 1 }, raw: { anything: [1] }, loop: { x: 1 } }, extra: true };
    expect(undescribedFields(schema, doc)).toEqual(["$.spec.future", "$.extra"]);
    expect(unsupportedValues(schema, doc)).toEqual([{ path: "$.spec.raw", reason: "preserve_unknown" }, { path: "$.spec.loop", reason: "recursive" }]);
    const edited = setAt(doc, ["spec", "size"], 2);
    expect(getAt(edited, ["spec", "future"])).toEqual({ a: 1 });
    expect(getAt(edited, ["extra"])).toBe(true);
  });
});

describe("reviewed YAML fallback conversion", () => {
  it("round-trips YAML 1.1 ambiguous strings and preserves unknown fields", () => {
    const text = 'apiVersion: example.com/v1\nkind: Widget\nmetadata:\n  name: w\nspec:\n  flag: "on"\n  mode: "0777"\n  answer: "yes"\n  count: 3\n  unknownBlock:\n    deep: [1, "two", null]\n';
    const converted = yamlToDocument(text);
    expect(converted.ok).toBe(true);
    if (!converted.ok) return;
    expect(converted.doc).toMatchObject({ spec: { flag: "on", mode: "0777", answer: "yes", count: 3, unknownBlock: { deep: [1, "two", null] } } });
    const written = documentToYaml(converted.doc);
    expect(written).toContain('flag: "on"');
    expect(parse(written, { version: "1.1" })).toEqual(converted.doc);
    const again = yamlToDocument(written);
    expect(again.ok && again.doc).toEqual(converted.doc);
  });
  it("refuses conversions that could change meaning", () => {
    const refused = (text: string) => { const r = yamlToDocument(text); return r.ok ? "" : r.reason; };
    expect(refused("a: 1\n---\nb: 2\n")).toMatch(/more than one/);
    expect(refused("- a\n")).toMatch(/mapping/);
    expect(refused("a: &x {b: 1}\nc: *x\n")).toMatch(/aliases/);
    expect(refused("a: !custom 1\n")).toMatch(/tags/);
    expect(refused("? [1]\n: v\n")).toMatch(/non-string key/);
    expect(refused("size: 9007199254740993\n")).toMatch(/too large/);
    expect(refused("enabled: y\n")).toMatch(/read differently/);
    expect(refused("when: 2026-01-01\n")).toMatch(/timestamp/);
    expect(refused("a: [1\n")).not.toBe("");
    expect(refused("")).toMatch(/empty/);
  });
  it("notes that comments are not kept, and new objects get identity only", () => {
    const converted = yamlToDocument("# note\na: 1 # trailing\n");
    expect(converted.ok && converted.notes).toEqual(["YAML comments are not kept when you edit with the form."]);
    expect(newDocument("example.com/v1", "Widget", "web")).toEqual({ apiVersion: "example.com/v1", kind: "Widget", metadata: { name: "", namespace: "web" } });
    expect(newDocument("example.com/v1", "Widget", null)).toEqual({ apiVersion: "example.com/v1", kind: "Widget", metadata: { name: "" } });
  });
});

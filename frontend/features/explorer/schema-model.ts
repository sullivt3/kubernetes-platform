import { isAlias, isMap, isScalar, isSeq, parseAllDocuments, stringify, visit, type Node as YamlNode } from "yaml";

// Pure model behind the schema-driven form. The form edits the manifest document itself, so
// fields the schema does not describe are kept as they are, and nothing is filled in unless the
// user sets it: no defaults, examples or placeholder values are invented.
//
// The server parses manifests with PyYAML (YAML 1.1), so the form parses and writes YAML 1.1:
// strings such as "on", "yes" or "0777" stay quoted strings across a round trip.

export interface Schema {
  type?: "object" | "array" | "string" | "integer" | "number" | "boolean";
  format?: string;
  description?: string;
  properties?: Record<string, Schema>;
  required?: string[];
  items?: Schema;
  additionalProperties?: Schema;
  enum?: unknown[];
  nullable?: boolean;
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: boolean | number;
  exclusiveMaximum?: boolean | number;
  multipleOf?: number;
  minLength?: number;
  maxLength?: number;
  pattern?: string;
  minItems?: number;
  maxItems?: number;
  uniqueItems?: boolean;
  minProperties?: number;
  maxProperties?: number;
  "x-kubernetes-int-or-string"?: boolean;
  "x-kubernetes-list-type"?: string;
  "x-kubernetes-list-map-keys"?: string[];
  "x-kplatform-scalar-union"?: string[];
  "x-kplatform-unsupported"?: string;
  "x-kplatform-fixed"?: boolean;
  "x-kplatform-metadata"?: boolean;
  "x-kplatform-validation-rules"?: number;
  "x-kplatform-preserves-unknown"?: boolean;
}

export type Path = (string | number)[];
export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export type JsonObject = { [key: string]: Json };
export type Control =
  | "unsupported" | "fixed" | "object" | "map" | "array" | "enum" | "boolean"
  | "integer" | "number" | "string" | "int-or-string" | "scalar-union";

export const UNSUPPORTED_LABELS: Record<string, string> = {
  recursive: "recursive schema",
  union: "anyOf/oneOf/allOf schema",
  embedded_resource: "embedded Kubernetes object",
  preserve_unknown: "free-form content (unknown fields preserved)",
  free_form: "free-form content",
  untyped: "no declared type",
  unknown_type: "unrecognized type",
  enum_values: "non-scalar enum values",
  array_items: "array without an item schema",
  depth_limit: "nesting deeper than the form limit",
  unresolved_reference: "unresolved schema reference",
  invalid: "invalid schema node",
};

export function controlFor(schema: Schema): Control {
  if (schema["x-kplatform-unsupported"]) return "unsupported";
  if (schema["x-kplatform-fixed"]) return "fixed";
  if (schema["x-kubernetes-int-or-string"]) return "int-or-string";
  if (schema["x-kplatform-scalar-union"]) return "scalar-union";
  if (schema.enum) return "enum";
  if (schema.type === "object") return schema.properties || !schema.additionalProperties ? "object" : "map";
  if (schema.type === "array") return "array";
  if (schema.type === "boolean" || schema.type === "integer" || schema.type === "number" || schema.type === "string") return schema.type;
  return "unsupported";
}

export const isObject = (value: unknown): value is JsonObject => typeof value === "object" && value !== null && !Array.isArray(value);

export function getAt(doc: Json | undefined, path: Path): Json | undefined {
  let node: Json | undefined = doc;
  for (const key of path) {
    if (Array.isArray(node) && typeof key === "number") node = node[key];
    else if (isObject(node) && typeof key === "string") node = Object.prototype.hasOwnProperty.call(node, key) ? node[key] : undefined;
    else return undefined;
  }
  return node;
}

/** Immutable set; missing parents are created (objects for string keys, arrays for indexes). */
export function setAt(doc: Json, path: Path, value: Json): Json {
  if (path.length === 0) return value;
  const [key, ...rest] = path;
  if (typeof key === "number") {
    const list = Array.isArray(doc) ? [...doc] : [];
    list[key] = setAt(list[key] ?? (typeof rest[0] === "number" ? [] : {}), rest, value);
    return list;
  }
  const object = isObject(doc) ? { ...doc } : {};
  object[key] = setAt(object[key] ?? (typeof rest[0] === "number" ? [] : {}), rest, value);
  return object;
}

/** Immutable removal: an object key is deleted, an array item is spliced out. */
export function removeAt(doc: Json, path: Path): Json {
  if (path.length === 0) return doc;
  const [key, ...rest] = path;
  if (rest.length === 0) {
    if (Array.isArray(doc) && typeof key === "number") return doc.filter((_, i) => i !== key);
    if (isObject(doc) && typeof key === "string") return Object.fromEntries(Object.entries(doc).filter(([k]) => k !== key));
    return doc;
  }
  const child = getAt(doc, [key]);
  if (child === undefined) return doc;
  return setAt(doc, [key], removeAt(child, rest));
}

export function moveItem(doc: Json, path: Path, from: number, to: number): Json {
  const list = getAt(doc, path);
  if (!Array.isArray(list) || to < 0 || to >= list.length) return doc;
  const next = [...list];
  const [item] = next.splice(from, 1);
  next.splice(to, 0, item);
  return setAt(doc, path, next);
}

export const pathLabel = (path: Path) => "$" + path.map((p) => (typeof p === "number" ? `[${p}]` : /^[A-Za-z_][A-Za-z0-9_-]*$/.test(p) ? `.${p}` : `[${JSON.stringify(p)}]`)).join("");

/** Parse typed text for a scalar control. Never coerces silently: invalid text is reported. */
export function parseScalar(schema: Schema, text: string): { ok: true; value: Json } | { ok: false; message: string } {
  const control = controlFor(schema);
  const integer = /^-?(0|[1-9][0-9]*)$/;
  const asInteger = (): { ok: true; value: Json } | { ok: false; message: string } => {
    if (!integer.test(text.trim())) return { ok: false, message: "Enter a whole number." };
    const value = Number(text.trim());
    return Number.isSafeInteger(value) ? { ok: true, value } : { ok: false, message: "This number is too large to edit safely in the form; use YAML." };
  };
  switch (control) {
    case "integer":
      return asInteger();
    case "number": {
      const value = Number(text.trim());
      if (!text.trim() || !Number.isFinite(value) || !/^-?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$/.test(text.trim())) return { ok: false, message: "Enter a number." };
      return { ok: true, value };
    }
    case "boolean":
      return text === "true" ? { ok: true, value: true } : text === "false" ? { ok: true, value: false } : { ok: false, message: "Choose true or false." };
    case "int-or-string":
      return integer.test(text.trim()) ? asInteger() : text ? { ok: true, value: text } : { ok: false, message: "Enter a number or a name." };
    case "scalar-union": {
      const types = schema["x-kplatform-scalar-union"] ?? [];
      if ((types.includes("integer") || types.includes("number")) && integer.test(text.trim())) return asInteger();
      if (types.includes("number") && /^-?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$/.test(text.trim())) return { ok: true, value: Number(text.trim()) };
      if (types.includes("boolean") && (text === "true" || text === "false")) return { ok: true, value: text === "true" };
      if (types.includes("string")) return { ok: true, value: text };
      return { ok: false, message: `Enter a ${types.join(" or ")}.` };
    }
    default:
      return { ok: true, value: text };
  }
}

export interface Issue { path: string; message: string }
const ISSUE_LIMIT = 200;

function typeMatches(schema: Schema, value: Json): boolean {
  switch (controlFor(schema)) {
    case "object": case "map": return isObject(value);
    case "array": return Array.isArray(value);
    case "string": return typeof value === "string";
    case "integer": return typeof value === "number" && Number.isInteger(value);
    case "number": return typeof value === "number";
    case "boolean": return typeof value === "boolean";
    case "int-or-string": return typeof value === "string" || (typeof value === "number" && Number.isInteger(value));
    case "scalar-union": return (schema["x-kplatform-scalar-union"] ?? []).some((t) => (t === "integer" ? typeof value === "number" && Number.isInteger(value) : typeof value === t));
    default: return true;
  }
}

/**
 * Advisory validation of the declared constraints. Kubernetes stays authoritative (CEL rules,
 * formats and admission are checked by its dry run); a pattern JavaScript cannot compile is skipped.
 */
export function validate(schema: Schema, doc: Json): Issue[] {
  const issues: Issue[] = [];
  const add = (path: Path, message: string) => { if (issues.length < ISSUE_LIMIT) issues.push({ path: pathLabel(path), message }); };
  const walk = (node: Schema, value: Json, path: Path, depth: number) => {
    if (issues.length >= ISSUE_LIMIT || depth > 64) return;
    const control = controlFor(node);
    if (control === "unsupported") return;
    if (value === null) { if (!node.nullable) add(path, "null is not allowed here"); return; }
    if (!typeMatches(node, value)) { add(path, `Expected ${control === "map" ? "object" : control}`); return; }
    if (node.enum && !node.enum.some((v) => v === value)) add(path, "Choose one of the allowed values");
    if (typeof value === "number") {
      const exMin = node.exclusiveMinimum, exMax = node.exclusiveMaximum;
      if (typeof node.minimum === "number" && (exMin === true ? value <= node.minimum : value < node.minimum)) add(path, `Must be ${exMin === true ? "greater than" : "at least"} ${node.minimum}`);
      if (typeof node.maximum === "number" && (exMax === true ? value >= node.maximum : value > node.maximum)) add(path, `Must be ${exMax === true ? "less than" : "at most"} ${node.maximum}`);
      if (typeof exMin === "number" && value <= exMin) add(path, `Must be greater than ${exMin}`);
      if (typeof exMax === "number" && value >= exMax) add(path, `Must be less than ${exMax}`);
      if (typeof node.multipleOf === "number" && node.multipleOf > 0 && Math.abs(value / node.multipleOf - Math.round(value / node.multipleOf)) > 1e-9) add(path, `Must be a multiple of ${node.multipleOf}`);
      if (node.format === "int32" && (value < -2147483648 || value > 2147483647)) add(path, "Must fit in a 32-bit integer");
    }
    if (typeof value === "string" && control !== "fixed") {
      const length = [...value].length;
      if (typeof node.minLength === "number" && length < node.minLength) add(path, `Must be at least ${node.minLength} characters`);
      if (typeof node.maxLength === "number" && length > node.maxLength) add(path, `Must be at most ${node.maxLength} characters`);
      if (node.pattern) {
        let re: RegExp | null = null;
        try { re = new RegExp(node.pattern, "u"); } catch { re = null; }
        if (re && !re.test(value)) add(path, "Does not match the required pattern");
      }
    }
    if (Array.isArray(value)) {
      if (typeof node.minItems === "number" && value.length < node.minItems) add(path, `Needs at least ${node.minItems} items`);
      if (typeof node.maxItems === "number" && value.length > node.maxItems) add(path, `Allows at most ${node.maxItems} items`);
      const listType = node["x-kubernetes-list-type"];
      if (node.uniqueItems || listType === "set") {
        const seen = new Set(value.map((v) => JSON.stringify(v)));
        if (seen.size !== value.length) add(path, "Items must be unique");
      }
      if (listType === "map" && node["x-kubernetes-list-map-keys"]?.length) {
        const keys = value.map((v) => JSON.stringify(node["x-kubernetes-list-map-keys"]!.map((k) => (isObject(v) ? v[k] : undefined))));
        if (new Set(keys).size !== keys.length) add(path, `Items must have unique ${node["x-kubernetes-list-map-keys"]!.join("/")}`);
      }
      if (node.items) value.forEach((item, i) => walk(node.items!, item, [...path, i], depth + 1));
    }
    if (isObject(value)) {
      const count = Object.keys(value).length;
      if (typeof node.minProperties === "number" && count < node.minProperties) add(path, `Needs at least ${node.minProperties} entries`);
      if (typeof node.maxProperties === "number" && count > node.maxProperties) add(path, `Allows at most ${node.maxProperties} entries`);
      for (const key of node.required ?? []) if (!(key in value)) add([...path, key], "Required");
      for (const [key, child] of Object.entries(value)) {
        const childSchema = node.properties?.[key] ?? node.additionalProperties;
        if (childSchema) walk(childSchema, child, [...path, key], depth + 1);
      }
    }
  };
  walk(schema, doc, [], 0);
  return issues;
}

/** Fields present in the document that the schema does not describe: kept, never discarded. */
export function undescribedFields(schema: Schema, doc: Json, limit = 50): string[] {
  const found: string[] = [];
  const walk = (node: Schema, value: Json, path: Path, depth: number) => {
    if (found.length >= limit || depth > 64 || controlFor(node) === "unsupported") return;
    if (Array.isArray(value) && node.items) value.forEach((item, i) => walk(node.items!, item, [...path, i], depth + 1));
    if (isObject(value) && (node.properties || node.additionalProperties)) {
      for (const [key, child] of Object.entries(value)) {
        const childSchema = node.properties?.[key] ?? node.additionalProperties;
        if (childSchema) walk(childSchema, child, [...path, key], depth + 1);
        else if (found.length < limit) found.push(pathLabel([...path, key]));
      }
    }
  };
  walk(schema, doc, [], 0);
  return found;
}

/** Unsupported schema nodes that hold a value in this document (shown read-only in the form). */
export function unsupportedValues(schema: Schema, doc: Json, limit = 50): { path: string; reason: string }[] {
  const found: { path: string; reason: string }[] = [];
  const walk = (node: Schema, value: Json | undefined, path: Path, depth: number) => {
    if (value === undefined || found.length >= limit || depth > 64) return;
    if (node["x-kplatform-unsupported"]) { found.push({ path: pathLabel(path), reason: node["x-kplatform-unsupported"] }); return; }
    if (Array.isArray(value) && node.items) value.forEach((item, i) => walk(node.items!, item, [...path, i], depth + 1));
    if (isObject(value)) for (const [key, child] of Object.entries(value)) {
      const childSchema = node.properties?.[key] ?? node.additionalProperties;
      if (childSchema) walk(childSchema, child, [...path, key], depth + 1);
    }
  };
  walk(schema, doc, [], 0);
  return found;
}

export type Conversion = { ok: true; doc: JsonObject; notes: string[] } | { ok: false; reason: string };
const AMBIGUOUS_11 = new Set(["y", "Y", "n", "N"]);

/**
 * YAML → form document. Refuses rather than changes meaning: multiple documents, aliases, tags,
 * non-string keys, timestamps/binary values, integers beyond exact JavaScript precision and the
 * plain y/n scalars this parser and the server's PyYAML read differently all stay in YAML.
 */
export function yamlToDocument(text: string): Conversion {
  let docs;
  try { docs = parseAllDocuments(text, { version: "1.1", intAsBigInt: true, uniqueKeys: true, prettyErrors: false }); } catch { return { ok: false, reason: "The YAML could not be parsed." }; }
  if (!Array.isArray(docs)) return { ok: false, reason: "The YAML could not be parsed." };
  const real = docs.filter((d) => d.contents !== null);
  if (real.length !== 1) return { ok: false, reason: real.length ? "The editor holds more than one YAML document; edit one object at a time." : "The YAML is empty." };
  const document = real[0];
  if (document.errors.length) return { ok: false, reason: `The YAML is invalid: ${document.errors[0].message.split("\n")[0]}` };
  if (!isMap(document.contents)) return { ok: false, reason: "The manifest must be a YAML mapping (an object)." };
  let refusal = "";
  let comments = Boolean(document.commentBefore || document.comment);
  visit(document, {
    Node(_key, node: YamlNode) {
      if (isAlias(node)) { refusal = "The YAML uses anchors or aliases; keep editing in YAML."; return visit.BREAK; }
      if (node.tag && !(isMap(node) || isSeq(node))) { refusal = "The YAML uses explicit tags; keep editing in YAML."; return visit.BREAK; }
      if ((node as { commentBefore?: string; comment?: string }).commentBefore || (node as { comment?: string }).comment) comments = true;
      if (isScalar(node) && typeof node.value === "boolean" && AMBIGUOUS_11.has(String(node.source ?? ""))) {
        refusal = `The value "${String(node.source)}" is read differently by YAML parsers; quote it and keep editing in YAML.`;
        return visit.BREAK;
      }
      return undefined;
    },
    Pair(_key, pair) {
      if (!isScalar(pair.key) || typeof pair.key.value !== "string") { refusal = "The YAML has a non-string key; keep editing in YAML."; return visit.BREAK; }
      return undefined;
    },
  });
  if (refusal) return { ok: false, reason: refusal };
  const convert = (value: unknown, depth: number): Json => {
    if (depth > 64) throw new Error("This manifest is nested too deeply for the form.");
    if (value === null || typeof value === "string" || typeof value === "boolean") return value;
    if (typeof value === "bigint") {
      if (value > BigInt(Number.MAX_SAFE_INTEGER) || value < BigInt(Number.MIN_SAFE_INTEGER)) throw new Error("A number is too large to edit exactly in the form; keep editing in YAML.");
      return Number(value);
    }
    if (typeof value === "number") { if (!Number.isFinite(value)) throw new Error("The YAML holds a non-finite number; keep editing in YAML."); return value; }
    if (Array.isArray(value)) return value.map((item) => convert(item, depth + 1));
    if (Object.prototype.toString.call(value) === "[object Object]") {
      const out: JsonObject = {};
      for (const [key, child] of Object.entries(value as Record<string, unknown>)) out[key] = convert(child, depth + 1);
      return out;
    }
    throw new Error("The YAML holds a timestamp, binary or set value; quote it and keep editing in YAML.");
  };
  try {
    const doc = convert(document.toJS({ maxAliasCount: 0 }), 0) as JsonObject;
    return { ok: true, doc, notes: comments ? ["YAML comments are not kept when you edit with the form."] : [] };
  } catch (error) {
    return { ok: false, reason: (error as Error).message };
  }
}

export const documentToYaml = (doc: Json) => stringify(doc, { version: "1.1", lineWidth: 0 });

/** Skeleton for a new object: identity only. Nothing else is filled in for the user. */
export function newDocument(apiVersion: string, kind: string, namespace: string | null): JsonObject {
  return { apiVersion, kind, metadata: namespace ? { name: "", namespace } : { name: "" } };
}

/** Value a control adds for a new array item or map entry, when it needs no typed input first. */
export function emptyContainer(schema: Schema): Json | undefined {
  const control = controlFor(schema);
  return control === "object" || control === "map" ? {} : control === "array" ? [] : undefined;
}

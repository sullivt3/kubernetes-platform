// ConfigMap and Secret forms (Phase 2 Step 8): pure parse/build/validate helpers.
//
// ConfigMap values are ordinary configuration and are edited directly. Secret values are
// never sent to the browser: an existing key is kept, replaced or deleted by explicit choice,
// and a kept key's value is filled in by the server inside the sealed review.
import { assign, kvMap, kvRows, validateKVs, type KV } from "./deployment-manifest";

type Raw = Record<string, unknown>;
const isObj = (v: unknown): v is Raw => typeof v === "object" && v !== null && !Array.isArray(v);
const obj = (v: unknown): Raw => (isObj(v) ? v : {});
const str = (v: unknown) => (v === undefined || v === null ? "" : String(v));

const SUBDOMAIN = /^(?=.{1,253}$)[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*$/;
const DNS = /^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$/;
const DATA_KEY = /^[-._a-zA-Z0-9]{1,253}$/;
const BASE64 = /^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/;
/** Kubernetes stores each object in etcd; ConfigMaps and Secrets are limited to 1 MiB of data. */
export const DATA_LIMIT = 1024 * 1024;
/** Markers that only ever stand for a withheld value; they are refused as values. */
export const PLACEHOLDERS = ["<redacted>", "••••••••"];

// --------------------------------------------------------------------------- encoding

export function utf8ToBase64(text: string): string {
  return bytesToBase64(new TextEncoder().encode(text));
}
export function bytesToBase64(bytes: Uint8Array): string {
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(binary);
}
export const isBase64 = (value: string) => BASE64.test(value.replace(/\s+/g, ""));
export const base64Size = (value: string) => {
  const clean = value.replace(/\s+/g, "");
  return Math.floor((clean.length * 3) / 4) - (clean.endsWith("==") ? 2 : clean.endsWith("=") ? 1 : 0);
};
const utf8Size = (text: string) => new TextEncoder().encode(text).length;

// --------------------------------------------------------------------------- rows

/** new: added here; keep: unchanged; replace: a new value; delete: removed on apply. */
export type KeyMode = "new" | "keep" | "replace" | "delete";
export interface DataRow {
  key: string;
  mode: KeyMode;
  /** Text, or base64 when `binary`. Empty for a kept Secret key: its value is not in the browser. */
  value: string;
  binary: boolean;
  /** Existing ConfigMap value (shown and restored on keep); never set for Secrets. */
  original?: string;
  /** Key required by the Secret type (cannot be deleted or renamed). */
  required?: boolean;
}
export const newRow = (key = "", required = false): DataRow => ({ key, mode: "new", value: "", binary: false, required });

function existingRows(data: unknown, binaryData: unknown, known: boolean): DataRow[] {
  const text = Object.entries(obj(data)).map(([key, v]) => ({ key, mode: "keep" as const, value: known ? str(v) : "", binary: false, ...(known ? { original: str(v) } : {}) }));
  const binary = Object.entries(obj(binaryData)).map(([key, v]) => ({ key, mode: "keep" as const, value: str(v), binary: true, original: str(v) }));
  return [...text, ...binary].sort((a, b) => a.key.localeCompare(b.key));
}

/** Byte size a row contributes; kept Secret values are unknown here (null). */
function rowBytes(row: DataRow): number | null {
  if (row.mode === "delete") return 0;
  if (row.mode === "keep" && row.original === undefined) return null;
  const value = row.mode === "keep" ? row.original ?? "" : row.value;
  return row.binary ? base64Size(value) : utf8Size(value);
}

function validateRows(rows: DataRow[], errors: string[], secret: boolean) {
  const live = rows.filter((r) => r.mode !== "delete");
  const keys = rows.map((r) => r.key.trim()).filter(Boolean);
  if (rows.some((r) => !r.key.trim())) errors.push("Every data entry needs a key");
  if (keys.some((k) => !DATA_KEY.test(k) || k === "." || k === ".."))
    errors.push("Data keys may contain letters, digits, '-', '_' and '.' (≤253 characters, not '.' or '..')");
  if (new Set(keys).size !== keys.length)
    errors.push("Data keys must be unique; to change an existing key's value, choose Replace instead of adding it again");
  for (const r of live) {
    if (r.mode === "keep") continue;
    if (r.binary && !isBase64(r.value)) errors.push(`${r.key || "Entry"}: binary data must be base64`);
    if (secret && PLACEHOLDERS.includes(r.value.trim()))
      errors.push(`${r.key || "Entry"}: "${r.value.trim()}" only stands for a withheld value; enter the real value or keep the key unchanged`);
  }
  const sizes = live.map(rowBytes);
  const known = sizes.filter((n): n is number => n !== null).reduce((a, b) => a + b, 0);
  if (known > DATA_LIMIT) errors.push(`Data totals ${known.toLocaleString()} bytes; Kubernetes limits ${secret ? "a Secret" : "a ConfigMap"} to 1 MiB`);
}

// --------------------------------------------------------------------------- ConfigMaps

export interface ConfigMapInput {
  name: string;
  namespace: string;
  labels: KV[];
  annotations: KV[];
  immutable: boolean;
  rows: DataRow[];
}

export const newConfigMap = (namespace = "default"): ConfigMapInput => ({ name: "", namespace, labels: [], annotations: [], immutable: false, rows: [newRow()] });

export function parseConfigMap(object: Raw): { input: ConfigMapInput; locked: boolean } {
  const meta = obj(object.metadata);
  return {
    input: {
      name: str(meta.name), namespace: str(meta.namespace) || "default", labels: kvRows(meta.labels), annotations: kvRows(meta.annotations),
      immutable: object.immutable === true, rows: existingRows(object.data, object.binaryData, true),
    },
    // An immutable ConfigMap's data and immutable flag cannot change; metadata still can.
    locked: object.immutable === true,
  };
}

export function buildConfigMap(c: ConfigMapInput, base?: Raw): Raw {
  const live = c.rows.filter((r) => r.mode !== "delete" && r.key.trim());
  const value = (r: DataRow) => (r.mode === "keep" ? r.original ?? r.value : r.binary ? r.value.replace(/\s+/g, "") : r.value);
  const meta = assign(obj(base?.metadata), { name: c.name.trim(), namespace: c.namespace, labels: kvMap(c.labels), annotations: kvMap(c.annotations) });
  return assign(base, {
    apiVersion: "v1", kind: "ConfigMap", metadata: meta,
    immutable: c.immutable ? true : base?.immutable === false ? false : undefined,
    data: Object.fromEntries(live.filter((r) => !r.binary).map((r) => [r.key.trim(), value(r)])),
    binaryData: Object.fromEntries(live.filter((r) => r.binary).map((r) => [r.key.trim(), value(r)])),
  });
}

export function validateConfigMap(c: ConfigMapInput, editing = false, locked = false): string[] {
  const errors: string[] = [];
  if (!editing && !SUBDOMAIN.test(c.name.trim())) errors.push("Name must be a lowercase DNS subdomain (letters, digits, '-' and '.', ≤253 characters)");
  if (!DNS.test(c.namespace)) errors.push("Namespace is required");
  validateKVs("Labels", c.labels, errors, true);
  validateKVs("Annotations", c.annotations, errors, false);
  validateRows(c.rows, errors, false);
  if (locked && (!c.immutable || c.rows.some((r) => r.mode !== "keep")))
    errors.push("This ConfigMap is immutable: its data and immutable flag cannot change. Create a new ConfigMap (and point consumers at it) instead");
  return errors;
}

// --------------------------------------------------------------------------- Secrets

export type SecretType = "Opaque" | "kubernetes.io/dockerconfigjson" | "kubernetes.io/tls";
export const SECRET_TYPES: [SecretType, string][] = [
  ["Opaque", "Opaque (arbitrary keys)"],
  ["kubernetes.io/dockerconfigjson", "Registry credentials (image pull)"],
  ["kubernetes.io/tls", "TLS certificate and key"],
];
const REQUIRED_KEYS: Record<SecretType, string[]> = {
  Opaque: [],
  "kubernetes.io/dockerconfigjson": [".dockerconfigjson"],
  "kubernetes.io/tls": ["tls.crt", "tls.key"],
};

export interface RegistryInput { server: string; username: string; password: string; email: string }
export interface SecretInput {
  name: string;
  namespace: string;
  labels: KV[];
  annotations: KV[];
  type: SecretType;
  immutable: boolean;
  rows: DataRow[];
  /** Structured input that produces `.dockerconfigjson` when that key is new or replaced. */
  registry: RegistryInput;
}

const emptyRegistry = (): RegistryInput => ({ server: "", username: "", password: "", email: "" });

export function newSecret(namespace = "default", type: SecretType = "Opaque"): SecretInput {
  return { name: "", namespace, labels: [], annotations: [], type, immutable: false, rows: secretRows(type, []), registry: emptyRegistry() };
}

/** Rows for a type: required keys first (added if missing), other rows kept. */
export function secretRows(type: SecretType, rows: DataRow[]): DataRow[] {
  const required = REQUIRED_KEYS[type];
  const current = rows.map((r) => ({ ...r, required: required.includes(r.key) }));
  const missing = required.filter((key) => !current.some((r) => r.key === key)).map((key) => newRow(key, true));
  const others = type === "Opaque" ? current : current.filter((r) => r.required || r.mode !== "new" || r.key || r.value);
  const result = [...missing, ...others];
  return result.length ? result : [newRow()];
}

export function parseSecret(object: Raw): { input: SecretInput; locked: boolean; unsupported: string | null } {
  const meta = obj(object.metadata);
  const rawType = str(object.type) || "Opaque";
  const supported = SECRET_TYPES.some(([t]) => t === rawType);
  const type = (supported ? rawType : "Opaque") as SecretType;
  return {
    input: {
      name: str(meta.name), namespace: str(meta.namespace) || "default", labels: kvRows(meta.labels), annotations: kvRows(meta.annotations),
      type, immutable: object.immutable === true,
      rows: existingRows(object.data, undefined, false).map((r) => ({ ...r, required: REQUIRED_KEYS[type].includes(r.key) })),
      registry: emptyRegistry(),
    },
    locked: object.immutable === true,
    unsupported: supported ? null : `Secrets of type ${rawType} are not represented in this form; edit them in YAML (values stay withheld unless revealed with permission).`,
  };
}

export function dockerConfigJson(r: RegistryInput): string {
  const entry = { username: r.username, password: r.password, ...(r.email.trim() ? { email: r.email.trim() } : {}), auth: utf8ToBase64(`${r.username}:${r.password}`) };
  return JSON.stringify({ auths: { [r.server.trim()]: entry } });
}

/** The value a new/replaced row submits, before base64 encoding. */
function secretText(s: SecretInput, r: DataRow): string {
  return s.type === "kubernetes.io/dockerconfigjson" && r.key === ".dockerconfigjson" ? dockerConfigJson(s.registry) : r.value;
}

export interface SecretKeyChoices { keep: string[]; remove: string[] }
export interface BuiltSecret {
  /** The object to submit: values only for new/replaced keys, base64 in `data`. */
  object: Raw;
  /** Per-key choices for an existing Secret (null on create). */
  secretKeys: SecretKeyChoices | null;
  /** Display-only preview with every value hidden; it is never submitted. */
  preview: Raw;
  kept: string[];
  removed: string[];
}

export function buildSecret(s: SecretInput, base?: Raw): BuiltSecret {
  const changed = s.rows.filter((r) => (r.mode === "new" || r.mode === "replace") && r.key.trim());
  const encoded = (r: DataRow) => (r.binary ? r.value.replace(/\s+/g, "") : utf8ToBase64(secretText(s, r)));
  // The edit base carries only redaction markers for values: never reuse its data.
  const { data: _data, stringData: _stringData, ...rest } = base ?? {};
  void _data; void _stringData;
  const meta = assign(obj(rest.metadata), { name: s.name.trim(), namespace: s.namespace, labels: kvMap(s.labels), annotations: kvMap(s.annotations) });
  const object = assign(base ? rest : undefined, {
    apiVersion: "v1", kind: "Secret", metadata: meta, type: s.type,
    immutable: s.immutable ? true : base?.immutable === false ? false : undefined,
    data: Object.fromEntries(changed.map((r) => [r.key.trim(), encoded(r)])),
  });
  const kept = s.rows.filter((r) => r.mode === "keep").map((r) => r.key);
  const removed = s.rows.filter((r) => r.mode === "delete").map((r) => r.key);
  const hidden = (r: DataRow) => {
    const bytes = r.binary ? base64Size(r.value) : utf8Size(secretText(s, r));
    return `<hidden: ${bytes} byte${bytes === 1 ? "" : "s"}${r.mode === "replace" ? ", replaces the current value" : ""}>`;
  };
  const preview = {
    ...object,
    data: Object.fromEntries([...changed.map((r) => [r.key.trim(), hidden(r)]), ...kept.map((k) => [k, "<kept unchanged on the server>"])]),
  };
  return { object, secretKeys: base ? { keep: kept, remove: removed } : null, preview, kept, removed };
}

const PEM_CERT = /-----BEGIN CERTIFICATE-----[\s\S]+?-----END CERTIFICATE-----/;
const PEM_KEY = /-----BEGIN ((RSA|EC|ENCRYPTED) )?PRIVATE KEY-----[\s\S]+?-----END ((RSA|EC|ENCRYPTED) )?PRIVATE KEY-----/;

export function validateSecret(s: SecretInput, editing = false, locked = false, original?: Raw): string[] {
  const errors: string[] = [];
  if (!editing && !SUBDOMAIN.test(s.name.trim())) errors.push("Name must be a lowercase DNS subdomain (letters, digits, '-' and '.', ≤253 characters)");
  if (!DNS.test(s.namespace)) errors.push("Namespace is required");
  validateKVs("Labels", s.labels, errors, true);
  validateKVs("Annotations", s.annotations, errors, false);
  validateRows(s.rows, errors, true);
  if (editing && original && (str(original.type) || "Opaque") !== s.type) errors.push("A Secret's type cannot be changed; create a new Secret instead");
  for (const key of REQUIRED_KEYS[s.type]) {
    const row = s.rows.find((r) => r.key === key);
    if (!row || row.mode === "delete") errors.push(`${key} is required for this Secret type and cannot be deleted`);
  }
  const changing = (key: string) => s.rows.find((r) => r.key === key && (r.mode === "new" || r.mode === "replace"));
  if (s.type === "kubernetes.io/tls") {
    const cert = changing("tls.crt"), key = changing("tls.key");
    if (cert && !cert.binary && !PEM_CERT.test(cert.value)) errors.push("tls.crt must be a PEM certificate (-----BEGIN CERTIFICATE-----)");
    if (key && !key.binary && !PEM_KEY.test(key.value)) errors.push("tls.key must be a PEM private key (-----BEGIN PRIVATE KEY-----)");
  }
  if (s.type === "kubernetes.io/dockerconfigjson" && changing(".dockerconfigjson")) {
    const r = s.registry;
    if (!r.server.trim() || /\s/.test(r.server.trim())) errors.push("Registry server is required (for example registry.example.com)");
    if (!r.username) errors.push("Registry username is required");
    if (!r.password) errors.push("Registry password or token is required");
    if (PLACEHOLDERS.includes(r.password.trim())) errors.push("Registry password: enter the real value, not a placeholder");
  }
  if (locked && (!s.immutable || s.rows.some((r) => r.mode !== "keep")))
    errors.push("This Secret is immutable: its data and immutable flag cannot change. Create a new Secret (and point consumers at it) instead");
  return errors;
}

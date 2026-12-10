// Pure manifest generation, parsing and validation for the shared Pod, Deployment,
// ReplicaSet, StatefulSet, DaemonSet, Job and CronJob forms (unit tested). Edits start from the server's
// cleaned object and change only declared form fields; every unrepresented field is
// carried through unchanged.

import { parse, stringify } from "yaml";

export type WorkloadKind = "Pod" | "Deployment" | "ReplicaSet" | "StatefulSet" | "DaemonSet" | "Job" | "CronJob";
type Raw = Record<string, unknown>;

const DNS = /^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$/;
const SUBDOMAIN = /^(?=.{1,253}$)[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*$/;
const LABEL_VALUE = /^(([A-Za-z0-9][-A-Za-z0-9_.]{0,61})?[A-Za-z0-9])?$/;
const LABEL_NAME = /^[A-Za-z0-9]([-A-Za-z0-9_.]{0,61}[A-Za-z0-9])?$/;
const PORT_NAME = /^(?=.{1,15}$)(?!.*--)[a-z0-9]([-a-z0-9]*[a-z0-9])?$/;
const ENV_NAME = /^[A-Za-z_][A-Za-z0-9_.-]*$/;
const CONFIG_KEY = /^[-._a-zA-Z0-9]+$/;
const INT_OR_PERCENT = /^$|^[0-9]+%?$/;
export const QTY = /^$|^[0-9]+(\.[0-9]+)?(m|Ki|Mi|Gi|Ti|k|M|G|T)?$/;

export interface KV { key: string; value: string; locked?: boolean }
export interface PortRow { name: string; containerPort: string; protocol: "TCP" | "UDP" | "SCTP"; raw?: Raw }
export interface EnvRow { type: "value" | "configMapKey" | "secretKey" | "advanced"; name: string; value: string; source: string; key: string; optional: boolean; raw?: Raw }
export interface EnvFromRow { type: "configMap" | "secret" | "advanced"; source: string; prefix: string; optional: boolean; raw?: Raw }
export type ProbeType = "none" | "http" | "tcp" | "exec" | "advanced";
export interface ProbeInput {
  type: ProbeType; path: string; port: string; command: string;
  initialDelaySeconds: string; periodSeconds: string; timeoutSeconds: string; failureThreshold: string; successThreshold: string;
  raw?: Raw;
}
export interface MountRow { volume: string; mountPath: string; readOnly: boolean; subPath: string; raw?: Raw }
export interface ContainerInput {
  name: string; image: string; imagePullPolicy: "" | "Always" | "IfNotPresent" | "Never";
  command: string; args: string; commandLocked?: boolean; argsLocked?: boolean;
  ports: PortRow[]; env: EnvRow[]; envFrom: EnvFromRow[];
  requests: { cpu: string; memory: string }; limits: { cpu: string; memory: string };
  startup: ProbeInput; readiness: ProbeInput; liveness: ProbeInput;
  mounts: MountRow[];
  raw?: Raw;
}
export interface VolumeRow { name: string; type: "emptyDir" | "configMap" | "secret" | "persistentVolumeClaim" | "advanced"; source: string; readOnly: boolean; raw?: Raw }
export type AccessMode = "ReadWriteOnce" | "ReadWriteOncePod" | "ReadOnlyMany" | "ReadWriteMany";
/** StatefulSet volumeClaimTemplates entry; `advanced` entries are kept exactly as read. */
export interface ClaimTemplateRow { name: string; storageClass: string; accessMode: AccessMode; size: string; advanced?: boolean; raw?: Raw }
export interface TolerationRow { key: string; operator: "Equal" | "Exists"; value: string; effect: "" | "NoSchedule" | "PreferNoSchedule" | "NoExecute"; seconds: string; raw?: Raw }

export interface WorkloadInput {
  kind: WorkloadKind;
  name: string;
  namespace: string;
  labels: KV[];
  annotations: KV[];
  /** Controller selector matchLabels (ignored for Pods). */
  selector: KV[];
  /** Pod-template labels; for Pods these are the Pod's own metadata labels. */
  templateLabels: KV[];
  templateAnnotations: KV[];
  /** Ignored for Pods and DaemonSets (a DaemonSet runs one Pod per eligible node). */
  replicas: number;
  /** Deployment: RollingUpdate/Recreate. StatefulSet and DaemonSet: RollingUpdate/OnDelete. */
  strategy: "RollingUpdate" | "Recreate" | "OnDelete";
  /** Deployment and DaemonSet rolling-update limits. */
  maxSurge: string;
  maxUnavailable: string;
  /** StatefulSet rolling-update partition: only ordinals at or above it are updated. */
  partition: string;
  /** StatefulSet/DaemonSet minimum ready time before a Pod counts as available. */
  minReadySeconds: string;
  /** StatefulSet governing (headless) Service name; immutable after creation. */
  serviceName: string;
  podManagementPolicy: "OrderedReady" | "Parallel";
  claimTemplates: ClaimTemplateRow[];
  /** StatefulSet PVC retention policy; "" leaves the cluster default (Retain). */
  retainOnDelete: "" | "Retain" | "Delete";
  retainOnScale: "" | "Retain" | "Delete";
  restartPolicy: "Always" | "OnFailure" | "Never";
  containers: ContainerInput[];
  volumes: VolumeRow[];
  pullSecrets: string;
  serviceAccountName: string;
  nodeSelector: KV[];
  tolerations: TolerationRow[];
  spreadAcrossNodes: boolean;
  /** Job (or CronJob jobTemplate) run settings; "" leaves the Kubernetes default. */
  completions: string;
  parallelism: string;
  backoffLimit: string;
  activeDeadlineSeconds: string;
  ttlSecondsAfterFinished: string;
  completionMode: "NonIndexed" | "Indexed";
  /** CronJob schedule settings. */
  schedule: string;
  timeZone: string;
  concurrencyPolicy: "Allow" | "Forbid" | "Replace";
  startingDeadlineSeconds: string;
  successfulJobsHistoryLimit: string;
  failedJobsHistoryLimit: string;
  suspend: boolean;
  /** Optional companion Service on create: Deployment ClusterIP/NodePort/LoadBalancer; StatefulSet Headless. */
  service: "none" | "ClusterIP" | "NodePort" | "LoadBalancer" | "Headless";
}

export const API_VERSION: Record<WorkloadKind, string> = { Pod: "v1", Deployment: "apps/v1", ReplicaSet: "apps/v1", StatefulSet: "apps/v1", DaemonSet: "apps/v1", Job: "batch/v1", CronJob: "batch/v1" };
/** Run-to-completion kinds: their Pods restart OnFailure or Never and the Job controller owns the selector. */
export const isBatch = (kind: WorkloadKind) => kind === "Job" || kind === "CronJob";
/** Controllers whose selector the form edits. */
export const hasSelector = (kind: WorkloadKind) => kind === "Deployment" || kind === "ReplicaSet" || kind === "StatefulSet" || kind === "DaemonSet";
/** CronJob timeZone is served from Kubernetes 1.25 (beta, on by default) and GA in 1.27. */
export const TIME_ZONE_MIN_MINOR = 25;
/** Kinds with a replica count (DaemonSets follow eligible nodes instead). */
export const hasReplicas = (kind: WorkloadKind) => kind === "Deployment" || kind === "ReplicaSet" || kind === "StatefulSet";
/** Pod names are `<name>-<ordinal>` and revision labels `<name>-<hash>`, both ≤63 characters. */
export const STATEFULSET_NAME_MAX = 52;

export const emptyProbe = (type: ProbeType = "none", port = ""): ProbeInput => ({
  type, path: "/", port, command: "", initialDelaySeconds: "", periodSeconds: type === "none" ? "" : "10", timeoutSeconds: "", failureThreshold: "", successThreshold: "",
});

export function emptyContainer(name = ""): ContainerInput {
  return {
    name, image: "", imagePullPolicy: "", command: "", args: "",
    ports: [], env: [], envFrom: [],
    requests: { cpu: "100m", memory: "128Mi" }, limits: { cpu: "", memory: "256Mi" },
    startup: emptyProbe(), readiness: emptyProbe(), liveness: emptyProbe(), mounts: [],
  };
}

/** Defaults for a new object of the given kind. */
export function newWorkload(kind: WorkloadKind, namespace = "default"): WorkloadInput {
  const container = emptyContainer("app");
  if (kind === "Deployment") {
    container.ports = [{ name: "http", containerPort: "80", protocol: "TCP" }];
    container.readiness = emptyProbe("http", "80");
  }
  return {
    kind, name: "", namespace, labels: [], annotations: [], selector: [], templateLabels: [], templateAnnotations: [],
    replicas: kind === "Pod" || kind === "StatefulSet" ? 1 : 2, strategy: "RollingUpdate", maxSurge: "", maxUnavailable: "",
    partition: "", minReadySeconds: "", serviceName: "", podManagementPolicy: "OrderedReady", claimTemplates: [], retainOnDelete: "", retainOnScale: "",
    completions: "", parallelism: "", backoffLimit: "", activeDeadlineSeconds: "", ttlSecondsAfterFinished: "", completionMode: "NonIndexed",
    schedule: "", timeZone: "", concurrencyPolicy: "Allow", startingDeadlineSeconds: "", successfulJobsHistoryLimit: "", failedJobsHistoryLimit: "", suspend: false,
    restartPolicy: isBatch(kind) ? "Never" : "Always", containers: [container], volumes: [], pullSecrets: "", serviceAccountName: "",
    nodeSelector: [], tolerations: [], spreadAcrossNodes: kind === "Deployment" || kind === "ReplicaSet" || kind === "StatefulSet",
    service: kind === "Deployment" ? "ClusterIP" : kind === "StatefulSet" ? "Headless" : "none",
  };
}

// --------------------------------------------------------------------------- helpers

const isObj = (v: unknown): v is Raw => typeof v === "object" && v !== null && !Array.isArray(v);
const obj = (v: unknown): Raw => (isObj(v) ? v : {});
const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const str = (v: unknown) => (v === undefined || v === null ? "" : String(v));
const clone = <T,>(v: T): T => (v === undefined ? v : structuredClone(v));

/** Apply managed values onto a raw base: undefined/empty removes the key, key order is retained. */
export function assign(base: Raw | undefined, managed: Raw): Raw {
  const out: Raw = { ...(clone(base) ?? {}) };
  for (const [key, value] of Object.entries(managed)) {
    const empty = value === undefined || value === "" || (Array.isArray(value) && value.length === 0) || (isObj(value) && Object.keys(value).length === 0);
    // An empty value removes the key, unless the base already holds that same empty value.
    if (empty) { if (JSON.stringify(out[key]) !== JSON.stringify(value)) delete out[key]; }
    else out[key] = value;
  }
  return out;
}

export const kvMap = (rows: KV[]) => Object.fromEntries(rows.filter((r) => r.key).map((r) => [r.key, r.value]));
export const kvRows = (value: unknown): KV[] => Object.entries(obj(value)).map(([key, v]) => ({ key, value: str(v), ...(typeof v !== "string" || v.includes("\n") ? { locked: true } : {}) }));
const lineSafe = (value: unknown) => Array.isArray(value) && value.every((s) => typeof s === "string" && s !== "" && !s.includes("\n"));
const lines = (text: string) => text.split("\n").map((s) => s.trim()).filter(Boolean);
const intOrName = (v: string): number | string => (/^\d+$/.test(v) ? Number(v) : v);
const num = (v: string) => (v.trim() === "" ? undefined : Number(v));
const intOrPercent = (v: string) => (v === "" ? undefined : /^\d+$/.test(v) ? Number(v) : v);
/** A form default is written only when the live object already states it (avoids adding defaulted keys). */
const keepDefault = <T,>(value: T, fallback: T, old: unknown) => (value === fallback && old === undefined ? undefined : value);

const PROBE_HANDLERS = ["httpGet", "tcpSocket", "exec", "grpc"];
const PROBE_TIMING = ["initialDelaySeconds", "periodSeconds", "timeoutSeconds", "failureThreshold", "successThreshold"] as const;

// --------------------------------------------------------------------------- parse

function parseProbe(value: unknown): ProbeInput {
  if (!isObj(value)) return emptyProbe();
  const timing = Object.fromEntries(PROBE_TIMING.map((k) => [k, str(value[k])])) as Pick<ProbeInput, (typeof PROBE_TIMING)[number]>;
  const base = { ...emptyProbe(), ...timing, raw: value };
  if (isObj(value.httpGet)) return { ...base, type: "http", path: str(value.httpGet.path), port: str(value.httpGet.port) };
  if (isObj(value.tcpSocket)) return { ...base, type: "tcp", port: str(value.tcpSocket.port) };
  if (isObj(value.exec) && lineSafe(value.exec.command)) return { ...base, type: "exec", command: (value.exec.command as string[]).join("\n") };
  return { ...base, type: "advanced" };
}

function parseEnv(value: unknown): EnvRow {
  const e = obj(value);
  const row = { name: str(e.name), value: "", source: "", key: "", optional: false, raw: e };
  const from = obj(e.valueFrom);
  const ref = isObj(from.configMapKeyRef) ? { type: "configMapKey" as const, ref: from.configMapKeyRef } : isObj(from.secretKeyRef) ? { type: "secretKey" as const, ref: from.secretKeyRef } : null;
  if (ref && Object.keys(from).length === 1) return { ...row, type: ref.type, source: str(ref.ref.name), key: str(ref.ref.key), optional: ref.ref.optional === true };
  if (e.valueFrom === undefined && !str(e.value).includes("\n")) return { ...row, type: "value", value: str(e.value) };
  return { ...row, type: "advanced" };
}

function parseEnvFrom(value: unknown): EnvFromRow {
  const e = obj(value);
  const ref = isObj(e.configMapRef) ? { type: "configMap" as const, ref: e.configMapRef } : isObj(e.secretRef) ? { type: "secret" as const, ref: e.secretRef } : null;
  if (!ref) return { type: "advanced", source: "", prefix: "", optional: false, raw: e };
  return { type: ref.type, source: str(ref.ref.name), prefix: str(e.prefix), optional: ref.ref.optional === true, raw: e };
}

function parseContainer(value: unknown): ContainerInput {
  const c = obj(value);
  const resources = obj(c.resources);
  const requests = obj(resources.requests), limits = obj(resources.limits);
  return {
    name: str(c.name), image: str(c.image), imagePullPolicy: str(c.imagePullPolicy) as ContainerInput["imagePullPolicy"],
    command: lineSafe(c.command) ? (c.command as string[]).join("\n") : "", commandLocked: c.command !== undefined && !lineSafe(c.command),
    args: lineSafe(c.args) ? (c.args as string[]).join("\n") : "", argsLocked: c.args !== undefined && !lineSafe(c.args),
    ports: arr(c.ports).map((p) => { const port = obj(p); return { name: str(port.name), containerPort: str(port.containerPort), protocol: (str(port.protocol) || "TCP") as PortRow["protocol"], raw: port }; }),
    env: arr(c.env).map(parseEnv),
    envFrom: arr(c.envFrom).map(parseEnvFrom),
    requests: { cpu: str(requests.cpu), memory: str(requests.memory) },
    limits: { cpu: str(limits.cpu), memory: str(limits.memory) },
    startup: parseProbe(c.startupProbe), readiness: parseProbe(c.readinessProbe), liveness: parseProbe(c.livenessProbe),
    mounts: arr(c.volumeMounts).map((m) => { const mount = obj(m); return { volume: str(mount.name), mountPath: str(mount.mountPath), readOnly: mount.readOnly === true, subPath: str(mount.subPath), raw: mount }; }),
    raw: c,
  };
}

function parseVolume(value: unknown): VolumeRow {
  const v = obj(value);
  const name = str(v.name);
  const sources = Object.keys(v).filter((k) => k !== "name");
  const row = { name, source: "", readOnly: false, raw: v };
  if (sources.length !== 1) return { ...row, type: "advanced" };
  if (isObj(v.emptyDir)) return { ...row, type: "emptyDir" };
  if (isObj(v.configMap)) return { ...row, type: "configMap", source: str(v.configMap.name) };
  if (isObj(v.secret)) return { ...row, type: "secret", source: str(v.secret.secretName) };
  if (isObj(v.persistentVolumeClaim)) return { ...row, type: "persistentVolumeClaim", source: str(v.persistentVolumeClaim.claimName), readOnly: v.persistentVolumeClaim.readOnly === true };
  return { ...row, type: "advanced" };
}

const CLAIM_SPEC = ["accessModes", "resources", "storageClassName", "volumeMode"];

function parseClaim(value: unknown): ClaimTemplateRow {
  const c = obj(value);
  const meta = obj(c.metadata), spec = obj(c.spec), resources = obj(spec.resources), requests = obj(resources.requests);
  const modes = arr(spec.accessModes);
  const simple = modes.length === 1 && typeof modes[0] === "string"
    && Object.keys(spec).every((k) => CLAIM_SPEC.includes(k)) && (spec.volumeMode === undefined || spec.volumeMode === "Filesystem")
    && Object.keys(resources).every((k) => k === "requests") && Object.keys(requests).every((k) => k === "storage")
    && Object.keys(meta).every((k) => k === "name");
  return { name: str(meta.name), storageClass: str(spec.storageClassName), accessMode: (str(modes[0]) || "ReadWriteOnce") as AccessMode, size: str(requests.storage), advanced: !simple, raw: c };
}

function isSpreadConstraint(value: unknown): boolean {
  const c = obj(value);
  const selector = obj(c.labelSelector);
  return c.topologyKey === "kubernetes.io/hostname" && c.whenUnsatisfiable === "ScheduleAnyway" && c.maxSkew === 1
    && Object.keys(c).every((k) => ["topologyKey", "whenUnsatisfiable", "maxSkew", "labelSelector"].includes(k))
    && Object.keys(selector).length === 1 && isObj(selector.matchLabels);
}

const JOB_MANAGED = ["completions", "parallelism", "backoffLimit", "activeDeadlineSeconds", "ttlSecondsAfterFinished", "completionMode", "template", "selector"];
const SPEC_MANAGED: Partial<Record<WorkloadKind, string[]>> = {
  Job: JOB_MANAGED,
  CronJob: ["schedule", "timeZone", "concurrencyPolicy", "startingDeadlineSeconds", "successfulJobsHistoryLimit", "failedJobsHistoryLimit", "suspend", "jobTemplate"],
  StatefulSet: ["replicas", "selector", "template", "serviceName", "podManagementPolicy", "updateStrategy", "minReadySeconds", "volumeClaimTemplates", "persistentVolumeClaimRetentionPolicy"],
  DaemonSet: ["selector", "template", "updateStrategy", "minReadySeconds"],
};

/** Reads an existing (cleaned) object into form state, recording what stays YAML-only. */
export function parseWorkload(object: Raw): { input: WorkloadInput; preserved: string[] } {
  const kind = object.kind as WorkloadKind;
  const meta = obj(object.metadata);
  const spec = obj(object.spec);
  const jobSpec = kind === "Job" ? spec : kind === "CronJob" ? obj(obj(spec.jobTemplate).spec) : {};
  const template = kind === "Pod" ? object : isBatch(kind) ? obj(jobSpec.template) : obj(spec.template);
  const podMeta = obj(template.metadata);
  const podSpec = obj((template as Raw).spec);
  const strategy = obj(kind === "StatefulSet" || kind === "DaemonSet" ? spec.updateStrategy : spec.strategy);
  const rolling = obj(strategy.rollingUpdate);
  const retention = obj(spec.persistentVolumeClaimRetentionPolicy);
  const input: WorkloadInput = {
    kind, name: str(meta.name), namespace: str(meta.namespace) || "default",
    labels: kind === "Pod" ? [] : kvRows(meta.labels), annotations: kind === "Pod" ? [] : kvRows(meta.annotations),
    selector: kvRows(obj(spec.selector).matchLabels),
    templateLabels: kvRows(podMeta.labels), templateAnnotations: kvRows(podMeta.annotations),
    replicas: typeof spec.replicas === "number" ? spec.replicas : 1,
    strategy: strategy.type === "Recreate" || strategy.type === "OnDelete" ? strategy.type : "RollingUpdate",
    maxSurge: kind === "StatefulSet" ? "" : str(rolling.maxSurge), maxUnavailable: kind === "StatefulSet" ? "" : str(rolling.maxUnavailable),
    partition: kind === "StatefulSet" ? str(rolling.partition) : "",
    minReadySeconds: str(spec.minReadySeconds),
    serviceName: str(spec.serviceName),
    podManagementPolicy: spec.podManagementPolicy === "Parallel" ? "Parallel" : "OrderedReady",
    claimTemplates: arr(spec.volumeClaimTemplates).map(parseClaim),
    retainOnDelete: (str(retention.whenDeleted) || "") as WorkloadInput["retainOnDelete"],
    retainOnScale: (str(retention.whenScaled) || "") as WorkloadInput["retainOnScale"],
    restartPolicy: (str(podSpec.restartPolicy) || (isBatch(kind) ? "Never" : "Always")) as WorkloadInput["restartPolicy"],
    completions: str(jobSpec.completions), parallelism: str(jobSpec.parallelism), backoffLimit: str(jobSpec.backoffLimit),
    activeDeadlineSeconds: str(jobSpec.activeDeadlineSeconds), ttlSecondsAfterFinished: str(jobSpec.ttlSecondsAfterFinished),
    completionMode: jobSpec.completionMode === "Indexed" ? "Indexed" : "NonIndexed",
    schedule: kind === "CronJob" ? str(spec.schedule) : "", timeZone: kind === "CronJob" ? str(spec.timeZone) : "",
    concurrencyPolicy: spec.concurrencyPolicy === "Forbid" || spec.concurrencyPolicy === "Replace" ? spec.concurrencyPolicy : "Allow",
    startingDeadlineSeconds: kind === "CronJob" ? str(spec.startingDeadlineSeconds) : "",
    successfulJobsHistoryLimit: kind === "CronJob" ? str(spec.successfulJobsHistoryLimit) : "",
    failedJobsHistoryLimit: kind === "CronJob" ? str(spec.failedJobsHistoryLimit) : "",
    suspend: kind === "CronJob" && spec.suspend === true,
    containers: arr(podSpec.containers).map(parseContainer),
    volumes: arr(podSpec.volumes).map(parseVolume),
    pullSecrets: arr(podSpec.imagePullSecrets).map((s) => str(obj(s).name)).filter(Boolean).join(", "),
    serviceAccountName: str(podSpec.serviceAccountName),
    nodeSelector: kvRows(podSpec.nodeSelector),
    tolerations: arr(podSpec.tolerations).map((t) => { const tol = obj(t); return { key: str(tol.key), operator: (str(tol.operator) || "Equal") as TolerationRow["operator"], value: str(tol.value), effect: str(tol.effect) as TolerationRow["effect"], seconds: str(tol.tolerationSeconds), raw: tol }; }),
    spreadAcrossNodes: arr(podSpec.topologySpreadConstraints).some(isSpreadConstraint),
    service: "none",
  };
  const preserved: string[] = [];
  const note = (count: number, text: string) => count && preserved.push(`${count} ${text}`);
  const podManaged = new Set(["containers", "volumes", "imagePullSecrets", "serviceAccountName", "serviceAccount", "nodeSelector", "tolerations", "topologySpreadConstraints", ...(kind === "Pod" || isBatch(kind) ? ["restartPolicy"] : [])]);
  const containerManaged = new Set(["name", "image", "imagePullPolicy", "command", "args", "ports", "env", "envFrom", "resources", "startupProbe", "readinessProbe", "livenessProbe", "volumeMounts"]);
  const advancedPod = Object.keys(podSpec).filter((k) => !podManaged.has(k));
  if (advancedPod.length) preserved.push(`Pod spec fields: ${advancedPod.join(", ")}`);
  note(arr(podSpec.topologySpreadConstraints).filter((c) => !isSpreadConstraint(c)).length, "other topology spread constraint(s)");
  note(input.volumes.filter((v) => v.type === "advanced").length, "advanced volume(s)");
  if (isObj(obj(spec.selector).matchExpressions) || arr(obj(spec.selector).matchExpressions).length) preserved.push("selector matchExpressions");
  const specManaged = SPEC_MANAGED[kind];
  const advancedSpec = specManaged ? Object.keys(spec).filter((k) => !specManaged.includes(k)) : [];
  if (advancedSpec.length) preserved.push(`${kind} spec fields: ${advancedSpec.join(", ")}`);
  if (kind === "CronJob") {
    const extra = Object.keys(jobSpec).filter((k) => !JOB_MANAGED.includes(k));
    if (extra.length) preserved.push(`Job template fields: ${extra.join(", ")}`);
  }
  if (kind === "StatefulSet") {
    const rollingExtra = Object.keys(rolling).filter((k) => k !== "partition");
    if (rollingExtra.length) preserved.push(`rolling update settings: ${rollingExtra.join(", ")}`);
    note(input.claimTemplates.filter((c) => c.advanced).length, "advanced volume claim template(s)");
  }
  for (const c of input.containers) {
    const extra = Object.keys(c.raw ?? {}).filter((k) => !containerManaged.has(k));
    if (extra.length) preserved.push(`container ${c.name}: ${extra.join(", ")}`);
    note(c.env.filter((e) => e.type === "advanced").length, `advanced env entr(ies) in ${c.name}`);
    note(c.envFrom.filter((e) => e.type === "advanced").length, `advanced envFrom entr(ies) in ${c.name}`);
    note([c.startup, c.readiness, c.liveness].filter((p) => p.type === "advanced").length, `advanced probe(s) in ${c.name}`);
    if (c.commandLocked || c.argsLocked) preserved.push(`multi-line command/args in ${c.name}`);
    const res = obj(c.raw?.resources);
    const otherResources = [...Object.keys(obj(res.requests)), ...Object.keys(obj(res.limits))].filter((k) => k !== "cpu" && k !== "memory");
    if (otherResources.length || Object.keys(res).some((k) => k !== "requests" && k !== "limits")) preserved.push(`other resource settings in ${c.name}`);
  }
  if ([...input.labels, ...input.annotations, ...input.templateLabels, ...input.templateAnnotations].some((r) => r.locked)) preserved.push("multi-line metadata values (read-only here)");
  return { input, preserved };
}

// --------------------------------------------------------------------------- build

function buildProbe(p: ProbeInput): Raw | undefined {
  if (p.type === "none") return undefined;
  if (p.type === "advanced") return clone(p.raw);
  const raw = obj(clone(p.raw));
  const keepHandler = (key: string) => (isObj(raw[key]) ? raw[key] : {});
  const handler: Raw =
    p.type === "http" ? { httpGet: assign(keepHandler("httpGet") as Raw, { path: p.path || "/", port: intOrName(p.port) }) }
      : p.type === "tcp" ? { tcpSocket: assign(keepHandler("tcpSocket") as Raw, { port: intOrName(p.port) }) }
        : { exec: assign(keepHandler("exec") as Raw, { command: lines(p.command) }) };
  for (const key of PROBE_HANDLERS) if (!(key in handler)) delete raw[key];
  return assign(raw, { ...handler, ...Object.fromEntries(PROBE_TIMING.map((k) => [k, num(p[k])])) });
}

function buildContainer(c: ContainerInput): Raw {
  const raw = obj(c.raw);
  const res = obj(clone(raw.resources));
  const resources = assign(res, {
    requests: assign(obj(res.requests), { cpu: c.requests.cpu, memory: c.requests.memory }),
    limits: assign(obj(res.limits), { cpu: c.limits.cpu, memory: c.limits.memory }),
  });
  return assign(raw, {
    name: c.name,
    image: c.image.trim(),
    imagePullPolicy: c.imagePullPolicy,
    command: c.commandLocked ? clone(raw.command) : lines(c.command),
    args: c.argsLocked ? clone(raw.args) : lines(c.args),
    ports: c.ports.filter((p) => p.containerPort).map((p) => assign(p.raw, { name: p.name, containerPort: Number(p.containerPort), protocol: p.protocol === "TCP" && !p.raw?.protocol ? undefined : p.protocol })),
    env: c.env.filter((e) => e.name || e.type === "advanced").map((e) => {
      if (e.type === "advanced") return clone(e.raw);
      if (e.type === "value") { const out = assign(e.raw, { name: e.name, value: e.value }); delete out.valueFrom; if (e.value === "" && (!e.raw || "value" in e.raw)) out.value = ""; return out; }
      const refKey = e.type === "configMapKey" ? "configMapKeyRef" : "secretKeyRef";
      const oldRef = obj(obj(e.raw?.valueFrom)[refKey]);
      const out = assign(e.raw, { name: e.name, valueFrom: { [refKey]: assign(oldRef, { name: e.source, key: e.key, optional: e.optional ? true : oldRef.optional === false ? false : undefined }) } });
      delete out.value;
      return out;
    }),
    envFrom: c.envFrom.filter((e) => e.source || e.type === "advanced").map((e) => {
      if (e.type === "advanced") return clone(e.raw);
      const refKey = e.type === "configMap" ? "configMapRef" : "secretRef";
      const other = e.type === "configMap" ? "secretRef" : "configMapRef";
      const oldRef = obj(obj(e.raw)[refKey]);
      const out = assign(e.raw, { prefix: e.prefix, [refKey]: assign(oldRef, { name: e.source, optional: e.optional ? true : oldRef.optional === false ? false : undefined }) });
      delete out[other];
      return out;
    }),
    resources,
    startupProbe: buildProbe(c.startup),
    readinessProbe: buildProbe(c.readiness),
    livenessProbe: buildProbe(c.liveness),
    volumeMounts: c.mounts.filter((m) => m.volume && m.mountPath).map((m) => assign(m.raw, { name: m.volume, mountPath: m.mountPath, readOnly: m.readOnly ? true : m.raw?.readOnly === false ? false : undefined, subPath: m.subPath })),
  });
}

function buildVolume(v: VolumeRow): Raw {
  if (v.type === "advanced") return clone(v.raw) ?? { name: v.name };
  const raw = obj(v.raw);
  const keep = (key: string) => (isObj(raw[key]) ? (raw[key] as Raw) : {});
  const source: Raw =
    v.type === "emptyDir" ? { emptyDir: clone(keep("emptyDir")) }
      : v.type === "configMap" ? { configMap: assign(keep("configMap"), { name: v.source }) }
        : v.type === "secret" ? { secret: assign(keep("secret"), { secretName: v.source }) }
          : { persistentVolumeClaim: assign(keep("persistentVolumeClaim"), { claimName: v.source, readOnly: v.readOnly ? true : keep("persistentVolumeClaim").readOnly === false ? false : undefined }) };
  return { name: v.name, ...source };
}

function buildClaim(c: ClaimTemplateRow): Raw {
  if (c.advanced) return clone(c.raw) ?? {};
  const raw = obj(clone(c.raw));
  const spec = obj(raw.spec), resources = obj(spec.resources);
  return assign(raw, {
    metadata: assign(obj(raw.metadata), { name: c.name }),
    spec: assign(spec, {
      accessModes: [c.accessMode],
      storageClassName: c.storageClass.trim(),
      resources: assign(resources, { requests: assign(obj(resources.requests), { storage: c.size.trim() }) }),
    }),
  });
}

function buildPodSpec(f: WorkloadInput, base: Raw | undefined, spreadLabels: Record<string, string>): Raw {
  const raw = obj(clone(base));
  const pullSecrets = f.pullSecrets.split(",").map((s) => s.trim()).filter(Boolean);
  const oldPull = arr(raw.imagePullSecrets).map(obj);
  // An existing spread constraint keeps its position and content (reordering a template
  // would start an unintended rollout); a new one is appended, a disabled one removed.
  const existing = arr(raw.topologySpreadConstraints);
  const constraints = f.spreadAcrossNodes ? existing.filter((c, i) => !isSpreadConstraint(c) || existing.findIndex(isSpreadConstraint) === i) : existing.filter((c) => !isSpreadConstraint(c));
  if (f.spreadAcrossNodes && !existing.some(isSpreadConstraint)) {
    constraints.push({ maxSkew: 1, topologyKey: "kubernetes.io/hostname", whenUnsatisfiable: "ScheduleAnyway", labelSelector: { matchLabels: spreadLabels } });
  }
  if (raw.serviceAccount !== undefined && raw.serviceAccount !== f.serviceAccountName) delete raw.serviceAccount;
  const volumes = f.volumes.filter((v) => v.name).map(buildVolume);
  return assign(raw, {
    containers: f.containers.map(buildContainer),
    restartPolicy: f.kind === "Pod" || isBatch(f.kind) ? f.restartPolicy : raw.restartPolicy,
    volumes,
    imagePullSecrets: pullSecrets.map((name) => oldPull.find((s) => s.name === name) ?? { name }),
    serviceAccountName: f.serviceAccountName.trim(),
    nodeSelector: kvMap(f.nodeSelector),
    tolerations: f.tolerations.filter((t) => t.key || t.operator === "Exists").map((t) => assign(t.raw, {
      key: t.key, operator: t.operator === "Equal" && !t.raw?.operator ? undefined : t.operator,
      value: t.operator === "Exists" ? undefined : t.value, effect: t.effect, tolerationSeconds: num(t.seconds),
    })),
    topologySpreadConstraints: constraints,
  });
}

function buildMetadata(base: Raw | undefined, name: string, namespace: string, labels: KV[], annotations: KV[]): Raw {
  return assign(base, { name, namespace, labels: kvMap(labels), annotations: kvMap(annotations) });
}

/** The object the form describes, merged onto `base` (the cleaned live object) when editing. */
export function buildWorkloadObject(f: WorkloadInput, base?: Raw): Raw {
  const original = obj(clone(base));
  if (f.kind === "Pod") {
    const labels = kvMap(f.templateLabels);
    return assign(original, {
      apiVersion: "v1", kind: "Pod",
      metadata: buildMetadata(obj(original.metadata), f.name, f.namespace, f.templateLabels, f.templateAnnotations),
      spec: buildPodSpec(f, obj(original.spec), labels),
    });
  }
  if (isBatch(f.kind)) return buildBatch(f, original);
  const spec = obj(original.spec);
  const template = obj(spec.template);
  const selector = assign(obj(spec.selector), { matchLabels: kvMap(f.selector) });
  const managed: Raw = {
    ...(hasReplicas(f.kind) ? { replicas: f.replicas } : {}),
    selector,
    template: assign(template, {
      metadata: assign(obj(template.metadata), { labels: kvMap(f.templateLabels), annotations: kvMap(f.templateAnnotations) }),
      spec: buildPodSpec(f, obj(template.spec), kvMap(f.selector)),
    }),
  };
  if (f.kind === "Deployment") {
    const oldStrategy = obj(spec.strategy);
    const changed = base !== undefined || f.strategy === "Recreate" || f.maxSurge || f.maxUnavailable;
    if (changed) {
      const strategy = assign(oldStrategy, { type: f.strategy, rollingUpdate: f.strategy === "Recreate" ? undefined : assign(obj(oldStrategy.rollingUpdate), { maxSurge: intOrPercent(f.maxSurge), maxUnavailable: intOrPercent(f.maxUnavailable) }) });
      managed.strategy = strategy;
    }
  }
  if (f.kind === "StatefulSet" || f.kind === "DaemonSet") {
    const old = obj(spec.updateStrategy);
    const oldRolling = obj(old.rollingUpdate);
    const rollingValues: Raw = f.kind === "StatefulSet"
      ? { partition: num(f.partition) }
      : { maxUnavailable: intOrPercent(f.maxUnavailable), maxSurge: intOrPercent(f.maxSurge) };
    managed.updateStrategy = assign(old, {
      type: keepDefault(f.strategy, "RollingUpdate", old.type),
      rollingUpdate: f.strategy === "OnDelete" ? undefined : assign(oldRolling, rollingValues),
    });
    managed.minReadySeconds = num(f.minReadySeconds);
  }
  if (f.kind === "StatefulSet") {
    const retention = obj(spec.persistentVolumeClaimRetentionPolicy);
    managed.serviceName = f.serviceName.trim();
    managed.podManagementPolicy = keepDefault(f.podManagementPolicy, "OrderedReady", spec.podManagementPolicy);
    managed.volumeClaimTemplates = f.claimTemplates.filter((c) => c.name || c.advanced).map(buildClaim);
    managed.persistentVolumeClaimRetentionPolicy = assign(retention, { whenDeleted: f.retainOnDelete, whenScaled: f.retainOnScale });
  }
  return assign(original, {
    apiVersion: "apps/v1", kind: f.kind,
    metadata: buildMetadata(obj(original.metadata), f.name, f.namespace, f.labels, f.annotations),
    spec: assign(spec, managed),
  });
}

/** Job, or CronJob with its jobTemplate; the Job controller generates the selector. */
function buildBatch(f: WorkloadInput, original: Raw): Raw {
  const spec = obj(original.spec);
  const jobBase = f.kind === "Job" ? spec : obj(obj(spec.jobTemplate).spec);
  const template = obj(jobBase.template);
  const jobSpec = assign(jobBase, {
    completions: num(f.completions),
    parallelism: num(f.parallelism),
    backoffLimit: num(f.backoffLimit),
    activeDeadlineSeconds: num(f.activeDeadlineSeconds),
    ttlSecondsAfterFinished: num(f.ttlSecondsAfterFinished),
    completionMode: keepDefault(f.completionMode, "NonIndexed", jobBase.completionMode),
    template: assign(template, {
      metadata: assign(obj(template.metadata), { labels: kvMap(f.templateLabels), annotations: kvMap(f.templateAnnotations) }),
      spec: buildPodSpec(f, obj(template.spec), {}),
    }),
  });
  const metadata = buildMetadata(obj(original.metadata), f.name, f.namespace, f.labels, f.annotations);
  if (f.kind === "Job") return assign(original, { apiVersion: "batch/v1", kind: "Job", metadata, spec: jobSpec });
  return assign(original, {
    apiVersion: "batch/v1", kind: "CronJob", metadata,
    spec: assign(spec, {
      schedule: f.schedule.trim(),
      timeZone: f.timeZone.trim(),
      concurrencyPolicy: keepDefault(f.concurrencyPolicy, "Allow", spec.concurrencyPolicy),
      startingDeadlineSeconds: num(f.startingDeadlineSeconds),
      successfulJobsHistoryLimit: num(f.successfulJobsHistoryLimit),
      failedJobsHistoryLimit: num(f.failedJobsHistoryLimit),
      suspend: keepDefault(f.suspend, false, spec.suspend),
      jobTemplate: assign(obj(spec.jobTemplate), { spec: jobSpec }),
    }),
  });
}

/**
 * Companion Service on create: a Deployment's ClusterIP/NodePort/LoadBalancer Service for its
 * TCP/UDP container ports, or a StatefulSet's governing headless Service (clusterIP: None),
 * which gives each Pod a stable DNS name `<pod>.<service>.<namespace>.svc`. Both go through the
 * same builder as the standalone Service form.
 */
export function serviceFromWorkload(f: WorkloadInput): ServiceInput | null {
  const ports = f.containers.flatMap((c) => c.ports).filter((p) => p.containerPort && p.protocol !== "SCTP");
  const rows: ServicePortRow[] = ports.map((p) => ({ name: p.name || `p${p.containerPort}`, port: p.containerPort, targetPort: p.name || p.containerPort, protocol: p.protocol, nodePort: "" }));
  const common = { ...newService(f.namespace), selector: f.selector, labels: f.labels, ports: rows };
  if (f.kind === "StatefulSet" && f.service === "Headless" && f.serviceName.trim()) return { ...common, name: f.serviceName.trim(), type: "Headless" };
  if (f.kind !== "Deployment" || f.service === "none" || f.service === "Headless" || !ports.length) return null;
  return { ...common, name: f.name, type: f.service };
}

export function buildService(f: WorkloadInput): Raw | null {
  const service = serviceFromWorkload(f);
  return service ? buildServiceObject(service) : null;
}

/** YAML documents for review: the workload, plus an optional companion Service on create. */
export function buildManifest(f: WorkloadInput, base?: Raw): string {
  const docs: Raw[] = [buildWorkloadObject(f, base)];
  const service = base ? null : buildService(f);
  // A StatefulSet's governing Service is applied first so Pod DNS exists when Pods start.
  if (service) { if (f.kind === "StatefulSet") docs.unshift(service); else docs.push(service); }
  return docs.map((d) => stringify(d)).join("---\n");
}

/** Parse the YAML returned by the detail endpoint into an edit base. */
export function editBase(yamlText: string): Raw | null {
  try { const value = parse(yamlText); return isObj(value) ? value : null; } catch { return null; }
}

// --------------------------------------------------------------------------- validation

function labelKeyValid(key: string) {
  const parts = key.split("/");
  if (parts.length > 2) return false;
  if (parts.length === 2 && (!SUBDOMAIN.test(parts[0]) || !parts[1])) return false;
  return LABEL_NAME.test(parts[parts.length - 1]);
}
const portRef = (v: string) => (/^\d+$/.test(v) ? Number(v) >= 1 && Number(v) <= 65535 : PORT_NAME.test(v) && /[a-z]/.test(v));
const intField = (v: string, min: number) => v === "" || (/^\d+$/.test(v) && Number(v) >= min);

function validateProbe(label: string, p: ProbeInput, errors: string[], namedPorts: Set<string>) {
  if (p.type === "none" || p.type === "advanced") return;
  if ((p.type === "http" || p.type === "tcp") && !portRef(p.port)) errors.push(`${label}: port must be 1–65535 or a port name`);
  else if ((p.type === "http" || p.type === "tcp") && !/^\d+$/.test(p.port) && !namedPorts.has(p.port)) errors.push(`${label}: port name "${p.port}" is not declared by this container`);
  if (p.type === "http" && p.path && !p.path.startsWith("/")) errors.push(`${label}: HTTP path must start with /`);
  if (p.type === "exec" && !lines(p.command).length) errors.push(`${label}: exec command is required`);
  if (!intField(p.initialDelaySeconds, 0) || !intField(p.periodSeconds, 1) || !intField(p.timeoutSeconds, 1) || !intField(p.failureThreshold, 1) || !intField(p.successThreshold, 1)) errors.push(`${label}: timings must be whole numbers (delay ≥ 0, others ≥ 1)`);
  if (!label.includes("readiness") && p.successThreshold !== "" && p.successThreshold !== "1") errors.push(`${label}: success threshold must be 1`);
}

export function validateKVs(label: string, rows: KV[], errors: string[], labels: boolean) {
  const keys = rows.filter((r) => r.key).map((r) => r.key);
  if (new Set(keys).size !== keys.length) errors.push(`${label}: duplicate keys`);
  if (keys.some((k) => !labelKeyValid(k))) errors.push(`${label}: keys must be valid qualified names (optional prefix/, ≤63 characters)`);
  if (labels && rows.some((r) => r.key && !LABEL_VALUE.test(r.value))) errors.push(`${label}: values must be ≤63 alphanumeric characters, '-', '_' or '.'`);
}

const MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"];
const DAYS = ["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"];
const CRON_MACROS = ["@yearly", "@annually", "@monthly", "@weekly", "@daily", "@midnight", "@hourly"];
const CRON_FIELDS: [string, number, number, string[] | null, number][] = [
  ["minute", 0, 59, null, 0], ["hour", 0, 23, null, 0], ["day of month", 1, 31, null, 0], ["month", 1, 12, MONTHS, 1], ["day of week", 0, 7, DAYS, 0],
];

function cronFieldValid(text: string, min: number, max: number, names: string[] | null, offset: number, wildcard: boolean): boolean {
  const value = (v: string) => { const i = names ? names.indexOf(v.toUpperCase()) : -1; return i >= 0 ? i + offset : /^\d+$/.test(v) ? Number(v) : NaN; };
  return text.split(",").every((part) => {
    const [range, step, ...rest] = part.split("/");
    if (rest.length || (step !== undefined && (!/^\d+$/.test(step) || Number(step) === 0))) return false;
    if (range === "*" || (wildcard && range === "?")) return true;
    const [a, b, ...more] = range.split("-");
    if (more.length || a === "") return false;
    const lo = value(a), hi = b === undefined ? lo : value(b);
    return Number.isInteger(lo) && Number.isInteger(hi) && lo >= min && hi <= max && lo <= hi;
  });
}

/** A CronJob schedule error, or null: five cron fields (names allowed for month/day) or a supported macro. */
export function cronScheduleError(schedule: string): string | null {
  const text = schedule.trim();
  if (!text) return "Schedule is required (five cron fields, e.g. 0 3 * * *)";
  if (/^(CRON_)?TZ=/i.test(text)) return "Put the time zone in the Time zone field; TZ= or CRON_TZ= in the schedule is not supported";
  if (text.startsWith("@")) return CRON_MACROS.includes(text) ? null : `Unsupported schedule macro; use one of ${CRON_MACROS.join(", ")}`;
  const fields = text.split(/\s+/);
  if (fields.length !== 5) return `A schedule has five fields (minute hour day-of-month month day-of-week); found ${fields.length}`;
  const bad = fields.map((field, i) => (cronFieldValid(field, CRON_FIELDS[i][1], CRON_FIELDS[i][2], CRON_FIELDS[i][3], CRON_FIELDS[i][4], i === 2 || i === 4) ? null : CRON_FIELDS[i][0])).filter(Boolean);
  return bad.length ? `Invalid ${bad.join(", ")} in schedule` : null;
}

/** Major/minor from a reported Kubernetes version such as v1.31.4, or null. */
export function kubernetesMinor(version: string | null | undefined): number | null {
  const match = /^v?(\d+)\.(\d+)/.exec(version ?? "");
  return match && match[1] === "1" ? Number(match[2]) : null;
}

export interface ValidationContext { kubernetesVersion?: string | null }

/** Kubernetes 1.36 enables RelaxedServiceNameValidation by default: Service names may then start with a digit. */
export const RELAXED_SERVICE_NAME_MIN_MINOR = 36;

/**
 * Service name check. A DNS-1035 label (starts with a letter) is valid everywhere; a DNS-1123 label
 * starting with a digit is allowed only when the cluster reports 1.36 or later. An unknown
 * version keeps the portable rule.
 */
export function serviceNameError(name: string, context: ValidationContext = {}): string | null {
  if (DNS_1035.test(name)) return null;
  if (!DNS.test(name)) return "Service name must be a lowercase DNS label: letters, digits and '-' (≤63 characters)";
  const minor = kubernetesMinor(context.kubernetesVersion);
  if (minor !== null && minor >= RELAXED_SERVICE_NAME_MIN_MINOR) return null;
  return minor === null
    ? `Service name starts with a digit, which needs Kubernetes 1.${RELAXED_SERVICE_NAME_MIN_MINOR} or later; the cluster's version is unknown here, so it must start with a letter`
    : `Service name starts with a digit, which needs Kubernetes 1.${RELAXED_SERVICE_NAME_MIN_MINOR} or later; this cluster reports ${context.kubernetesVersion}, so it must start with a letter`;
}

export function validateWorkload(f: WorkloadInput, editing = false, context: ValidationContext = {}): string[] {
  const errors: string[] = [];
  const controller = f.kind !== "Pod";
  if (!DNS.test(f.name)) errors.push("Name: lowercase letters, digits and '-' (max 63)");
  else if (f.kind === "StatefulSet" && f.name.length > STATEFULSET_NAME_MAX) errors.push(`StatefulSet names are limited to ${STATEFULSET_NAME_MAX} characters so Pod names and revision labels stay within 63`);
  if (!DNS.test(f.namespace)) errors.push("Namespace is required");
  if (hasReplicas(f.kind) && (!Number.isInteger(f.replicas) || f.replicas < 0 || f.replicas > 1000)) errors.push("Replicas must be 0–1000");
  const strategies = f.kind === "Deployment" ? ["RollingUpdate", "Recreate"] : f.kind === "StatefulSet" || f.kind === "DaemonSet" ? ["RollingUpdate", "OnDelete"] : null;
  if (strategies && !strategies.includes(f.strategy)) errors.push(`Update strategy must be ${strategies.join(" or ")}`);
  if ((f.kind === "StatefulSet" || f.kind === "DaemonSet") && !intField(f.minReadySeconds, 0)) errors.push("Minimum ready seconds must be a whole number");
  if (f.kind === "Pod" && !["Always", "OnFailure", "Never"].includes(f.restartPolicy)) errors.push("Restart policy must be Always, OnFailure or Never");
  if (isBatch(f.kind)) {
    if (!["OnFailure", "Never"].includes(f.restartPolicy)) errors.push("Job Pods restart OnFailure or Never (Always is not allowed)");
    if (!intField(f.completions, 1) || !intField(f.parallelism, 0) || !intField(f.backoffLimit, 0) || !intField(f.activeDeadlineSeconds, 1) || !intField(f.ttlSecondsAfterFinished, 0)) {
      errors.push("Completions (≥1), parallelism, retry limit and TTL (≥0) and active deadline (≥1 s) must be whole numbers");
    }
    if (f.completionMode === "Indexed" && !f.completions) errors.push("Indexed completion mode needs a completions count");
  }
  if (f.kind === "CronJob") {
    const scheduleError = cronScheduleError(f.schedule);
    if (scheduleError) errors.push(scheduleError);
    const zone = f.timeZone.trim();
    if (zone) {
      const minor = kubernetesMinor(context.kubernetesVersion);
      if (zone === "Local" || !/^[A-Za-z][A-Za-z0-9_+-]*(\/[A-Za-z0-9_+-]+)*$/.test(zone)) errors.push("Time zone must be an IANA name such as Etc/UTC or Europe/Berlin");
      else if (minor !== null && minor < TIME_ZONE_MIN_MINOR) errors.push(`Time zone needs Kubernetes 1.${TIME_ZONE_MIN_MINOR} or later; this cluster reports ${context.kubernetesVersion}. Leave it empty to use the controller's time zone`);
    }
    if (!intField(f.startingDeadlineSeconds, 0) || !intField(f.successfulJobsHistoryLimit, 0) || !intField(f.failedJobsHistoryLimit, 0)) errors.push("Starting deadline and history limits must be whole numbers");
    if (!["Allow", "Forbid", "Replace"].includes(f.concurrencyPolicy)) errors.push("Concurrency policy must be Allow, Forbid or Replace");
  }
  validateKVs("Labels", f.labels, errors, true);
  validateKVs("Annotations", f.annotations, errors, false);
  validateKVs(controller ? "Pod template labels" : "Pod labels", f.templateLabels, errors, true);
  validateKVs(controller ? "Pod template annotations" : "Pod annotations", f.templateAnnotations, errors, false);
  if (hasSelector(f.kind)) {
    validateKVs("Selector", f.selector, errors, true);
    const selector = f.selector.filter((s) => s.key);
    if (!selector.length && !editing) errors.push("Selector needs at least one label");
    const template = kvMap(f.templateLabels);
    if (selector.some((s) => template[s.key] !== s.value)) errors.push("Every selector label must also be a pod template label with the same value");
  }
  if ((f.kind === "Deployment" || f.kind === "DaemonSet") && f.strategy === "RollingUpdate") {
    if (!INT_OR_PERCENT.test(f.maxSurge) || !INT_OR_PERCENT.test(f.maxUnavailable)) errors.push("Max surge/unavailable must be a whole number or percentage");
    else if (f.maxSurge !== "" && f.maxUnavailable !== "" && /^0%?$/.test(f.maxSurge) && /^0%?$/.test(f.maxUnavailable)) errors.push("Max surge and max unavailable cannot both be zero");
  }
  if (f.kind === "StatefulSet") {
    if (f.strategy === "RollingUpdate" && !intField(f.partition, 0)) errors.push("Partition must be a whole number (0 updates every ordinal)");
    if (f.serviceName.trim() && !DNS.test(f.serviceName.trim())) errors.push("Governing Service name must be a lowercase DNS label");
    if (!editing && f.service === "Headless" && !f.serviceName.trim()) errors.push("Name the governing Service to create it as a headless Service");
    const claims = f.claimTemplates.filter((c) => !c.advanced);
    const claimNames = f.claimTemplates.map((c) => c.name).filter(Boolean);
    if (new Set(claimNames).size !== claimNames.length) errors.push("Volume claim template names must be unique");
    if (claims.some((c) => !DNS.test(c.name))) errors.push("Each volume claim template needs a lowercase DNS-label name");
    if (claims.some((c) => !/^[0-9]+(\.[0-9]+)?(Ki|Mi|Gi|Ti|Pi|k|M|G|T|P)?$/.test(c.size.trim()) || /^0+(\.0+)?[A-Za-z]*$/.test(c.size.trim()))) errors.push("Each volume claim template needs a storage size such as 1Gi");
    if (claims.some((c) => c.storageClass.trim() && !SUBDOMAIN.test(c.storageClass.trim()))) errors.push("Storage class must be a valid name (leave empty for the cluster default)");
    if (claimNames.some((n) => f.volumes.some((v) => v.name === n))) errors.push("A volume claim template and a Pod volume cannot share a name");
  }
  if (!f.containers.length) errors.push("At least one container is required");
  const containerNames = f.containers.map((c) => c.name);
  if (new Set(containerNames).size !== containerNames.length) errors.push("Container names must be unique");
  const podVolumeNames = f.volumes.map((v) => v.name).filter(Boolean);
  if (new Set(podVolumeNames).size !== podVolumeNames.length) errors.push("Volume names must be unique");
  // StatefulSet mounts may also name a volume claim template (one PVC per Pod).
  const volumeNames = [...podVolumeNames, ...(f.kind === "StatefulSet" ? f.claimTemplates.map((c) => c.name).filter(Boolean) : [])];
  if (f.volumes.some((v) => v.type !== "advanced" && (!DNS.test(v.name) || (v.type !== "emptyDir" && !SUBDOMAIN.test(v.source))))) errors.push("Each volume needs a valid name and source object name");
  const podPortNames: string[] = [];
  for (const c of f.containers) {
    const label = `Container ${c.name || "(unnamed)"}`;
    if (!DNS.test(c.name)) errors.push(`${label}: name must be lowercase letters, digits and '-'`);
    if (!c.image.trim() || /\s/.test(c.image.trim())) errors.push(`${label}: image is required (no spaces)`);
    for (const q of [c.requests.cpu, c.requests.memory, c.limits.cpu, c.limits.memory]) if (!QTY.test(q)) errors.push(`${label}: invalid quantity "${q}" (e.g. 250m, 512Mi)`);
    const ports = c.ports.filter((p) => p.containerPort || p.name);
    if (ports.some((p) => !/^\d+$/.test(p.containerPort) || Number(p.containerPort) < 1 || Number(p.containerPort) > 65535)) errors.push(`${label}: ports must be 1–65535`);
    if (ports.some((p) => p.name && !(PORT_NAME.test(p.name) && /[a-z]/.test(p.name)))) errors.push(`${label}: port names are ≤15 lowercase letters, digits and '-' with at least one letter`);
    const pairs = ports.map((p) => `${p.containerPort}/${p.protocol}`);
    if (new Set(pairs).size !== pairs.length) errors.push(`${label}: duplicate port and protocol`);
    podPortNames.push(...ports.map((p) => p.name).filter(Boolean));
    if (c.env.some((e) => e.type !== "advanced" && e.name && !ENV_NAME.test(e.name))) errors.push(`${label}: environment variable names must start with a letter or _`);
    if (c.env.some((e) => (e.type === "configMapKey" || e.type === "secretKey") && e.name && (!SUBDOMAIN.test(e.source) || !CONFIG_KEY.test(e.key)))) errors.push(`${label}: ConfigMap/Secret references need an object name and key`);
    if (c.envFrom.some((e) => e.type !== "advanced" && e.source && !SUBDOMAIN.test(e.source))) errors.push(`${label}: envFrom needs a valid ConfigMap/Secret name`);
    if (c.envFrom.some((e) => e.type !== "advanced" && e.prefix && !ENV_NAME.test(e.prefix))) errors.push(`${label}: envFrom prefix must be a valid variable name prefix`);
    const named = new Set(ports.map((p) => p.name).filter(Boolean));
    validateProbe(`${label} startup probe`, c.startup, errors, named);
    validateProbe(`${label} readiness probe`, c.readiness, errors, named);
    validateProbe(`${label} liveness probe`, c.liveness, errors, named);
    const mounts = c.mounts.filter((m) => m.volume || m.mountPath);
    if (mounts.some((m) => !volumeNames.includes(m.volume))) errors.push(`${label}: each mount must reference a declared volume`);
    if (mounts.some((m) => !m.mountPath.startsWith("/"))) errors.push(`${label}: mount paths must be absolute`);
    if (new Set(mounts.map((m) => m.mountPath)).size !== mounts.length) errors.push(`${label}: mount paths must be unique`);
    if (mounts.some((m) => m.subPath.startsWith("/") || m.subPath.split("/").includes(".."))) errors.push(`${label}: sub-paths must be relative without '..'`);
  }
  if (new Set(podPortNames).size !== podPortNames.length) errors.push("Port names must be unique across the pod's containers");
  if (f.pullSecrets.split(",").map((s) => s.trim()).filter(Boolean).some((s) => !SUBDOMAIN.test(s))) errors.push("Image pull secrets must be Secret names");
  if (f.serviceAccountName.trim() && !SUBDOMAIN.test(f.serviceAccountName.trim())) errors.push("Service account must be a valid name");
  validateKVs("Node selector", f.nodeSelector, errors, true);
  for (const t of f.tolerations) {
    if (t.operator === "Exists" && t.value) errors.push("Tolerations with Exists cannot have a value");
    if (t.key && !labelKeyValid(t.key)) errors.push(`Toleration key "${t.key}" is not a valid qualified name`);
    if (t.seconds && (t.effect !== "NoExecute" || !/^\d+$/.test(t.seconds))) errors.push("Toleration seconds need the NoExecute effect and a whole number");
  }
  if (!editing && f.kind === "Deployment" && f.service !== "none" && !buildService(f)) errors.push("A Service needs at least one TCP or UDP container port");
  // The companion Service is named after the Deployment (or the governing Service name), so it
  // follows the Service name rule for this cluster's version as well.
  const companion = editing ? null : serviceFromWorkload(f);
  const companionError = companion && DNS.test(companion.name) ? serviceNameError(companion.name, context) : null;
  if (companionError) errors.push(`Companion ${companionError.charAt(0).toLowerCase()}${companionError.slice(1)}`);
  return errors;
}

// --------------------------------------------------------------------------- immutable fields

const same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

/**
 * Field paths whose change the API server would reject on update. The form refuses these
 * instead of silently deleting and recreating the object; replacement stays an explicit
 * create of a new object or an owner edit.
 */
export function immutableChanges(base: Raw, next: Raw): string[] {
  const changes: string[] = [];
  const bm = obj(base.metadata), nm = obj(next.metadata);
  if (bm.name !== nm.name) changes.push("metadata.name");
  if ((bm.namespace ?? "") !== (nm.namespace ?? "")) changes.push("metadata.namespace");
  if (base.kind !== next.kind) changes.push("kind");
  const bs = obj(base.spec), ns = obj(next.spec);
  if (base.kind === "Deployment" || base.kind === "ReplicaSet" || base.kind === "DaemonSet") {
    if (!same(bs.selector, ns.selector)) changes.push("spec.selector");
    return changes;
  }
  if (base.kind === "CronJob") return changes; // every CronJob spec field can change; existing Jobs keep theirs
  if (base.kind === "Job") {
    // Job selectors, Pod templates and completion settings are fixed once created; only
    // parallelism, deadlines, retry limit, TTL and suspension can change.
    for (const key of ["selector", "manualSelector", "template", "completionMode", "podFailurePolicy", "backoffLimitPerIndex", "managedBy", "successPolicy"]) if (!same(bs[key], ns[key])) changes.push(`spec.${key}`);
    const elastic = ns.completionMode === "Indexed" && ns.completions === ns.parallelism;
    if (!same(bs.completions, ns.completions) && !elastic) changes.push("spec.completions");
    return changes;
  }
  if (base.kind === "StatefulSet") {
    // The API server accepts StatefulSet spec updates only to these fields; storage
    // templates, service identity, pod management and selector are fixed after creation.
    const mutable = new Set(["replicas", "ordinals", "template", "updateStrategy", "revisionHistoryLimit", "persistentVolumeClaimRetentionPolicy", "minReadySeconds"]);
    for (const key of new Set([...Object.keys(bs), ...Object.keys(ns)])) if (!mutable.has(key) && !same(bs[key], ns[key])) changes.push(`spec.${key}`);
    return changes;
  }
  if (base.kind !== "Pod") return changes;
  // Pod updates may change container/init-container images, activeDeadlineSeconds,
  // terminationGracePeriodSeconds and add tolerations; everything else in spec is fixed.
  const mutable = new Set(["containers", "initContainers", "activeDeadlineSeconds", "terminationGracePeriodSeconds", "tolerations"]);
  for (const key of new Set([...Object.keys(bs), ...Object.keys(ns)])) if (!mutable.has(key) && !same(bs[key], ns[key])) changes.push(`spec.${key}`);
  for (const group of ["containers", "initContainers"]) {
    const before = arr(bs[group]).map(obj), after = arr(ns[group]).map(obj);
    if (before.length !== after.length || before.some((c, i) => c.name !== after[i].name)) { changes.push(`spec.${group} (added, removed, renamed or reordered)`); continue; }
    before.forEach((c, i) => {
      for (const key of new Set([...Object.keys(c), ...Object.keys(after[i])])) if (key !== "image" && !same(c[key], after[i][key])) changes.push(`spec.${group}[${String(c.name)}].${key}`);
    });
  }
  const tolerations = arr(ns.tolerations);
  if (arr(bs.tolerations).some((t) => !tolerations.some((u) => same(t, u)))) changes.push("spec.tolerations (existing entries can only be kept; new ones may be added)");
  return changes;
}

/** The controller owning this object, if any (ownerReferences[].controller). */
export function controllerOwner(object: Raw | null | undefined): { kind: string; name: string; uid?: string } | null {
  const owner = arr(obj(object?.metadata).ownerReferences).map(obj).find((o) => o.controller === true);
  return owner ? { kind: str(owner.kind), name: str(owner.name), uid: typeof owner.uid === "string" ? owner.uid : undefined } : null;
}

// --------------------------------------------------------------------------- scheduling preview

export interface NodeInfo { name: string; labels: Record<string, string>; taints: { key: string; value: string | null; effect: string }[] }

/** Tolerations the DaemonSet controller adds to every DaemonSet Pod. */
const DAEMONSET_TOLERATIONS: Pick<TolerationRow, "key" | "operator" | "value" | "effect">[] = [
  ...["not-ready", "unreachable"].map((k) => ({ key: `node.kubernetes.io/${k}`, operator: "Exists" as const, value: "", effect: "NoExecute" as const })),
  ...["disk-pressure", "memory-pressure", "pid-pressure", "unschedulable"].map((k) => ({ key: `node.kubernetes.io/${k}`, operator: "Exists" as const, value: "", effect: "NoSchedule" as const })),
];

const tolerates = (t: Pick<TolerationRow, "key" | "operator" | "value" | "effect">, taint: NodeInfo["taints"][number]) =>
  (!t.effect || t.effect === taint.effect)
  && (t.operator === "Exists" ? !t.key || t.key === taint.key : t.key === taint.key && t.value === (taint.value ?? ""));

/**
 * Which nodes a DaemonSet's node selector and tolerations admit, from node labels and
 * NoSchedule/NoExecute taints only. Node affinity, resources and admission are not
 * evaluated: this is a preview, and the controller's desired count stays authoritative.
 */
export function daemonSetEligibility(nodes: NodeInfo[], nodeSelector: KV[], tolerations: TolerationRow[]) {
  const selector = nodeSelector.filter((r) => r.key);
  const all = [...tolerations.filter((t) => t.key || t.operator === "Exists"), ...DAEMONSET_TOLERATIONS];
  const eligible: string[] = [], labelMismatch: string[] = [], tainted: string[] = [];
  for (const node of nodes) {
    if (selector.some((r) => node.labels[r.key] !== r.value)) { labelMismatch.push(node.name); continue; }
    const blocking = node.taints.filter((taint) => (taint.effect === "NoSchedule" || taint.effect === "NoExecute") && !all.some((t) => tolerates(t, taint)));
    (blocking.length ? tainted : eligible).push(node.name);
  }
  return { eligible, labelMismatch, tainted };
}

// --------------------------------------------------------------------------- Services

export type ServiceType = "ClusterIP" | "Headless" | "NodePort" | "LoadBalancer";
export interface ServicePortRow { name: string; port: string; targetPort: string; protocol: "TCP" | "UDP" | "SCTP"; nodePort: string; raw?: Raw }
export interface ServiceInput {
  name: string; namespace: string; type: ServiceType;
  selector: KV[]; labels: KV[]; annotations: KV[]; ports: ServicePortRow[];
  sessionAffinity: "None" | "ClientIP";
  externalTrafficPolicy: "" | "Cluster" | "Local";
  internalTrafficPolicy: "" | "Cluster" | "Local";
  loadBalancerClass: string;
  publishNotReadyAddresses: boolean;
}

/** Kubernetes' default NodePort range; a cluster can configure another, so the dry run decides. */
export const NODE_PORT_RANGE: [number, number] = [30000, 32767];
const DNS_1035 = /^[a-z]([-a-z0-9]{0,61}[a-z0-9])?$/;
const SERVICE_MANAGED = ["type", "clusterIP", "clusterIPs", "selector", "ports", "sessionAffinity", "externalTrafficPolicy", "internalTrafficPolicy", "loadBalancerClass", "publishNotReadyAddresses", "healthCheckNodePort", "allocateLoadBalancerNodePorts"];
const SERVICE_ASSIGNED = ["ipFamilies", "ipFamilyPolicy", "healthCheckNodePort"];
const PORT_FIELDS = ["name", "port", "targetPort", "protocol", "nodePort"];
const isExternal = (type: ServiceType) => type === "NodePort" || type === "LoadBalancer";

export function newService(namespace = "default"): ServiceInput {
  return {
    name: "", namespace, type: "ClusterIP", selector: [{ key: "app", value: "" }], labels: [], annotations: [],
    ports: [{ name: "http", port: "80", targetPort: "", protocol: "TCP", nodePort: "" }],
    sessionAffinity: "None", externalTrafficPolicy: "", internalTrafficPolicy: "", loadBalancerClass: "", publishNotReadyAddresses: false,
  };
}

/**
 * Read a live Service into the form. ExternalName and other unrepresented types are refused
 * (YAML only); allocated cluster IPs, node ports and other spec fields are listed as kept.
 */
export function parseService(object: Raw): { input: ServiceInput; preserved: string[]; unsupported: string | null } {
  const meta = obj(object.metadata), spec = obj(object.spec);
  const rawType = str(spec.type) || "ClusterIP";
  const headless = spec.clusterIP === "None";
  const unsupported = rawType === "ExternalName"
    ? "ExternalName Services are YAML-only here: they have no selector, ports or endpoints, only a DNS alias to another name."
    : ["ClusterIP", "NodePort", "LoadBalancer"].includes(rawType) ? null : `Service type ${rawType} is not represented in this form; edit it in YAML.`;
  const ports: ServicePortRow[] = arr(spec.ports).map((p) => {
    const port = obj(p);
    return { name: str(port.name), port: str(port.port), targetPort: str(port.targetPort), protocol: (str(port.protocol) || "TCP") as ServicePortRow["protocol"], nodePort: str(port.nodePort), raw: port };
  });
  const preserved = [
    ...(!headless && spec.clusterIP ? [`spec.clusterIP ${str(spec.clusterIP)} (assigned by the cluster)`] : []),
    ...SERVICE_ASSIGNED.filter((k) => spec[k] !== undefined).map((k) => `spec.${k} (assigned by the cluster)`),
    ...Object.keys(spec).filter((k) => !SERVICE_MANAGED.includes(k) && !SERVICE_ASSIGNED.includes(k)).map((k) => `spec.${k}`),
    ...ports.flatMap((p) => Object.keys(p.raw ?? {}).filter((k) => !PORT_FIELDS.includes(k)).map((k) => `spec.ports[${p.name || p.port}].${k}`)),
  ];
  return {
    input: {
      name: str(meta.name), namespace: str(meta.namespace) || "default", type: headless ? "Headless" : (rawType as ServiceType),
      selector: kvRows(spec.selector), labels: kvRows(meta.labels), annotations: kvRows(meta.annotations), ports,
      sessionAffinity: (str(spec.sessionAffinity) || "None") as ServiceInput["sessionAffinity"],
      externalTrafficPolicy: str(spec.externalTrafficPolicy) as ServiceInput["externalTrafficPolicy"],
      internalTrafficPolicy: str(spec.internalTrafficPolicy) as ServiceInput["internalTrafficPolicy"],
      loadBalancerClass: str(spec.loadBalancerClass), publishNotReadyAddresses: spec.publishNotReadyAddresses === true,
    },
    preserved,
    unsupported,
  };
}

function servicePort(row: ServicePortRow, type: ServiceType): Raw {
  const base = row.raw;
  // A blank node port keeps the one the cluster already allocated; ClusterIP/headless drop it.
  const nodePort = !isExternal(type) ? undefined : row.nodePort.trim() ? Number(row.nodePort) : base?.nodePort;
  return assign(base, {
    name: row.name.trim(),
    port: Number(row.port),
    targetPort: row.targetPort.trim() === "" ? undefined : intOrName(row.targetPort.trim()),
    protocol: keepDefault(row.protocol, "TCP", base?.protocol),
    nodePort,
  });
}

/**
 * Build a Service, merging onto the live object when editing: allocated cluster IPs, IP
 * families and node ports are kept, fields the new type does not allow are removed, and every
 * unrepresented field is carried through unchanged.
 */
export function buildServiceObject(s: ServiceInput, original?: Raw): Raw {
  const base = original ? clone(original) : { apiVersion: "v1", kind: "Service" };
  const meta = obj(base.metadata), spec = obj(base.spec);
  const headless = s.type === "Headless";
  const type = headless ? "ClusterIP" : s.type;
  const wasHeadless = spec.clusterIP === "None";
  const lb = type === "LoadBalancer";
  const external = isExternal(s.type);
  const managed: Raw = {
    type: original ? type : headless ? undefined : type,
    ...(headless ? { clusterIP: "None", ...(original && !wasHeadless ? { clusterIPs: undefined } : {}) } : wasHeadless ? { clusterIP: undefined, clusterIPs: undefined } : {}),
    selector: kvMap(s.selector),
    ports: s.ports.map((p) => servicePort(p, s.type)),
    sessionAffinity: keepDefault(s.sessionAffinity, "None", spec.sessionAffinity),
    externalTrafficPolicy: external ? s.externalTrafficPolicy || undefined : undefined,
    internalTrafficPolicy: s.internalTrafficPolicy || undefined,
    loadBalancerClass: lb ? s.loadBalancerClass.trim() || undefined : undefined,
    publishNotReadyAddresses: keepDefault(s.publishNotReadyAddresses, false, spec.publishNotReadyAddresses),
    ...(!(lb && s.externalTrafficPolicy === "Local") ? { healthCheckNodePort: undefined } : {}),
    ...(!lb ? { allocateLoadBalancerNodePorts: undefined } : {}),
  };
  return assign(base, {
    apiVersion: "v1", kind: "Service",
    metadata: assign(meta, { name: s.name.trim(), namespace: s.namespace, labels: kvMap(s.labels), annotations: kvMap(s.annotations) }),
    spec: assign(spec, managed),
  });
}

/** Node ports already used by other Services, from list rows such as "80:30080/TCP". */
export function usedNodePorts(rows: { name?: string; namespace?: string | null; ports?: unknown }[], self?: { name: string; namespace: string }): Map<number, string> {
  const used = new Map<number, string>();
  for (const row of rows) {
    if (self && row.name === self.name && row.namespace === self.namespace) continue;
    for (const text of arr(row.ports)) {
      const match = /^\d+:(\d+)\//.exec(str(text));
      if (match) used.set(Number(match[1]), `${row.namespace}/${row.name}`);
    }
  }
  return used;
}

export function validateService(s: ServiceInput, editing = false, original?: Raw, context: ValidationContext = {}): string[] {
  const errors: string[] = [];
  // An existing Service's name cannot change and was already accepted by its cluster.
  const nameError = editing ? null : serviceNameError(s.name, context);
  if (nameError) errors.push(nameError);
  if (!s.namespace) errors.push("Namespace is required");
  const selectorRequired = !editing || Object.keys(obj(obj(original?.spec).selector)).length > 0;
  if (selectorRequired && !s.selector.some((r) => r.key)) errors.push("Selector labels are required to choose Pods; selectorless Services with hand-made endpoints are YAML-only");
  validateKVs("Selector", s.selector, errors, true);
  validateKVs("Labels", s.labels, errors, true);
  validateKVs("Annotations", s.annotations, errors, false);
  if (!s.ports.length && s.type !== "Headless") errors.push("At least one port is required (only a headless Service may have none)");
  if (s.ports.length > 1 && s.ports.some((p) => !p.name.trim())) errors.push("Every port needs a name when a Service has more than one port");
  const names = s.ports.map((p) => p.name.trim()).filter(Boolean);
  if (new Set(names).size !== names.length) errors.push("Port names must be unique");
  if (names.some((n) => !DNS.test(n))) errors.push("Port names must be lowercase DNS labels");
  const pairs = s.ports.map((p) => `${p.port}/${p.protocol}`);
  if (new Set(pairs).size !== pairs.length) errors.push("Each port number and protocol pair can appear only once");
  for (const p of s.ports) {
    const label = p.name || p.port || "port";
    if (!/^\d+$/.test(p.port) || Number(p.port) < 1 || Number(p.port) > 65535) errors.push(`Port ${label}: port must be 1–65535`);
    if (p.targetPort.trim() && !portRef(p.targetPort.trim())) errors.push(`Port ${label}: target port must be 1–65535 or a container port name`);
    // Node ports and the external traffic policy are dropped by the builder for other types.
    if (isExternal(s.type) && p.nodePort.trim() && (!/^\d+$/.test(p.nodePort) || Number(p.nodePort) < 1 || Number(p.nodePort) > 65535)) errors.push(`Port ${label}: node port must be a number`);
  }
  const nodePorts = isExternal(s.type) ? s.ports.map((p) => p.nodePort.trim()).filter(Boolean) : [];
  if (new Set(nodePorts).size !== nodePorts.length) errors.push("Node ports must be unique");
  if (s.loadBalancerClass.trim() && !labelKeyValid(s.loadBalancerClass.trim())) errors.push("Load balancer class must be a qualified name such as example.com/internal");
  return errors;
}

/**
 * Fields Kubernetes refuses to change on an existing Service: the cluster IP (so switching
 * between headless and a virtual IP needs a new Service) and a LoadBalancer's class.
 */
export function serviceImmutableChanges(base: Raw, next: Raw): string[] {
  const a = obj(base.spec), b = obj(next.spec);
  const changed: string[] = [];
  if (a.clusterIP !== undefined && a.clusterIP !== "" && a.clusterIP !== b.clusterIP) changed.push("spec.clusterIP");
  if (a.type === "LoadBalancer" && b.type === "LoadBalancer" && a.loadBalancerClass !== undefined && a.loadBalancerClass !== b.loadBalancerClass) changed.push("spec.loadBalancerClass");
  return changed;
}

/** Prefill from a workload's "Create a Service" link: `selector=k=v,k2=v2` and `ports=name:port:target/PROTO;…`. */
export function servicePrefill(params: URLSearchParams): Partial<ServiceInput> {
  const prefill: Partial<ServiceInput> = {};
  const name = params.get("name"), namespace = params.get("namespace"), selector = params.get("selector"), ports = params.get("ports");
  if (name) prefill.name = name;
  if (namespace) prefill.namespace = namespace;
  if (selector) prefill.selector = selector.split(",").map((pair) => { const [key, ...rest] = pair.split("="); return { key, value: rest.join("=") }; }).filter((r) => r.key);
  if (ports) {
    prefill.ports = ports.split(";").filter(Boolean).map((text) => {
      const [spec, proto] = text.split("/");
      const [portName = "", port = "", target = ""] = spec.split(":");
      return { name: portName, port, targetPort: target, protocol: (["TCP", "UDP", "SCTP"].includes(proto) ? proto : "TCP") as ServicePortRow["protocol"], nodePort: "" };
    });
  }
  return prefill;
}

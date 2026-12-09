"use client";

import { ArrowDown, ArrowLeft, ArrowUp, Plus, X } from "lucide-react";
import Link from "next/link";
import { useMemo, useState, type ReactNode } from "react";

import { PageHeader, Section } from "@/components/common/page";
import { YamlEditor } from "@/components/common/yaml-editor";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { ClusterScope } from "@/features/kubernetes/shared";
import { useCluster } from "@/lib/api/hooks";
import { useClusterNamespaces, useClusterNodes } from "@/lib/api/kube";
import { useResources, type ApplyResponse, type ExpectedTarget } from "@/lib/api/workloads";
import { cn } from "@/lib/utils";
import {
  buildManifest,
  buildWorkloadObject,
  cronScheduleError,
  daemonSetEligibility,
  emptyContainer,
  emptyProbe,
  hasReplicas,
  hasSelector,
  immutableChanges,
  isBatch,
  kubernetesMinor,
  newWorkload,
  parseWorkload,
  QTY,
  TIME_ZONE_MIN_MINOR,
  validateWorkload,
  type AccessMode,
  type ClaimTemplateRow,
  type ContainerInput,
  type EnvFromRow,
  type EnvRow,
  type KV,
  type MountRow,
  type PortRow,
  type ProbeInput,
  type TolerationRow,
  type VolumeRow,
  type WorkloadInput,
  type WorkloadKind,
} from "./deployment-manifest";
import { workloadHref } from "./workspace-state";
import { YamlApplyPanel } from "./yaml-apply";

const mono = "font-mono text-xs";
const update = <T,>(items: T[], i: number, patch: Partial<T>) => items.map((x, j) => (j === i ? { ...x, ...patch } : x));
const move = <T,>(items: T[], i: number, by: number) => { const next = [...items]; const [item] = next.splice(i, 1); next.splice(i + by, 0, item); return next; };

export function Field({ label, children, className }: { label: string; children: ReactNode; className?: string }) {
  return <div className={cn("space-y-1.5", className)}><Label className="text-xs text-muted-foreground">{label}</Label>{children}</div>;
}

export function Choice<T extends string>({ value, onChange, options, label, className, disabled }: { value: T; onChange: (v: T) => void; options: [T, string][]; label: string; className?: string; disabled?: boolean }) {
  return (
    <Select value={value || "__default"} onValueChange={(v) => onChange((v === "__default" ? "" : v) as T)} disabled={disabled}>
      <SelectTrigger className={cn("w-full", className)} aria-label={label}><SelectValue /></SelectTrigger>
      <SelectContent>{options.map(([v, text]) => <SelectItem key={v || "__default"} value={v || "__default"}>{text}</SelectItem>)}</SelectContent>
    </Select>
  );
}

export function RowList<T>({ items, onChange, render, blank, add, label }: { items: T[]; onChange: (v: T[]) => void; render: (item: T, set: (patch: Partial<T>) => void) => ReactNode; blank: T; add: string; label: string }) {
  return (
    <div className="space-y-2">
      {items.map((item, i) => (
        <div key={i} className="flex flex-wrap items-center gap-2">
          {render(item, (patch) => onChange(update(items, i, patch)))}
          <Button variant="ghost" size="icon" aria-label={`Remove ${label}`} onClick={() => onChange(items.filter((_, j) => j !== i))}><X /></Button>
        </div>
      ))}
      <Button variant="ghost" size="xs" onClick={() => onChange([...items, structuredClone(blank)])}><Plus /> {add}</Button>
    </div>
  );
}

export function KVEditor({ items, onChange, placeholder, add, disabled }: { items: KV[]; onChange: (v: KV[]) => void; placeholder: [string, string]; add: string; disabled?: boolean }) {
  if (disabled) return <p className={cn(mono, "text-muted-foreground")}>{items.filter((i) => i.key).map((i) => `${i.key}=${i.value}`).join(", ") || "—"}</p>;
  return (
    <RowList items={items} onChange={onChange} blank={{ key: "", value: "" }} add={add} label="entry" render={(item, set) => item.locked
      ? <span className={cn(mono, "flex-1 text-muted-foreground")} title="Multi-line value: edit in YAML">{item.key} (multi-line value, kept unchanged)</span>
      : <>
        <Input aria-label={`${placeholder[0]}`} placeholder={placeholder[0]} value={item.key} onChange={(e) => set({ key: e.target.value })} className={cn(mono, "flex-1")} />
        <Input aria-label={`${placeholder[1]}`} placeholder={placeholder[1]} value={item.value} onChange={(e) => set({ value: e.target.value })} className={cn(mono, "flex-1")} />
      </>} />
  );
}

function Advanced({ text }: { text: string }) {
  return <span className="flex-1 text-xs text-muted-foreground">{text} — advanced, kept unchanged (edit in YAML)</span>;
}

const TIMING: [keyof ProbeInput, string][] = [["initialDelaySeconds", "Delay s"], ["periodSeconds", "Period s"], ["timeoutSeconds", "Timeout s"], ["failureThreshold", "Failures"], ["successThreshold", "Successes"]];

function ProbeEditor({ label, value, onChange }: { label: string; value: ProbeInput; onChange: (v: ProbeInput) => void }) {
  const set = (patch: Partial<ProbeInput>) => onChange({ ...value, ...patch });
  return (
    <div className="space-y-2 rounded-md border border-border/60 p-2">
      <div className="flex flex-wrap gap-2">
        <Label className="w-20 pt-2 text-xs text-muted-foreground">{label}</Label>
        {value.type === "advanced"
          ? <><Advanced text="Probe handler not represented here" /><Button size="xs" variant="ghost" onClick={() => onChange(emptyProbe())}>Remove</Button></>
          : <>
            <Choice label={`${label} type`} className="w-28" value={value.type} onChange={(type) => set({ type, periodSeconds: value.periodSeconds || (type === "none" ? "" : "10") })} options={[["none", "None"], ["http", "HTTP"], ["tcp", "TCP"], ["exec", "Command"]]} />
            {value.type === "http" && <Input aria-label={`${label} path`} value={value.path} onChange={(e) => set({ path: e.target.value })} placeholder="/healthz" className={cn(mono, "w-32")} />}
            {(value.type === "http" || value.type === "tcp") && <Input aria-label={`${label} port`} value={value.port} onChange={(e) => set({ port: e.target.value })} placeholder="port or name" className={cn(mono, "w-28")} />}
          </>}
      </div>
      {value.type === "exec" && <Textarea aria-label={`${label} command`} value={value.command} onChange={(e) => set({ command: e.target.value })} placeholder={"one argument per line\ncat\n/tmp/healthy"} className={cn(mono, "min-h-14")} />}
      {value.type !== "none" && value.type !== "advanced" && (
        <div className="grid grid-cols-5 gap-2">
          {TIMING.map(([key, text]) => <Input key={key} aria-label={`${label} ${text}`} placeholder={text} value={String(value[key])} onChange={(e) => set({ [key]: e.target.value })} className="text-xs" />)}
        </div>
      )}
    </div>
  );
}

const blankEnv: EnvRow = { type: "value", name: "", value: "", source: "", key: "", optional: false };
const blankEnvFrom: EnvFromRow = { type: "configMap", source: "", prefix: "", optional: false };
const blankPort: PortRow = { name: "", containerPort: "", protocol: "TCP" };
const blankMount: MountRow = { volume: "", mountPath: "", readOnly: false, subPath: "" };

function ContainerEditor({ c, set, volumes, editingPod }: { c: ContainerInput; set: (patch: Partial<ContainerInput>) => void; volumes: string[]; editingPod: boolean }) {
  return (
    <div className="space-y-4">
      {editingPod && <p className="text-xs text-muted-foreground">Kubernetes only lets an existing Pod change its container images. Other container changes are refused below.</p>}
      <div className="grid gap-3 md:grid-cols-[10rem_1fr_10rem]">
        <Field label="Container name"><Input aria-label="Container name" value={c.name} onChange={(e) => set({ name: e.target.value })} className={mono} /></Field>
        <Field label="Image"><Input aria-label="Image" value={c.image} onChange={(e) => set({ image: e.target.value })} placeholder="registry.example.com/team/app:1.4.2" className={mono} /></Field>
        <Field label="Pull policy"><Choice label="Pull policy" value={c.imagePullPolicy} onChange={(imagePullPolicy) => set({ imagePullPolicy })} options={[["", "Default"], ["IfNotPresent", "IfNotPresent"], ["Always", "Always"], ["Never", "Never"]]} /></Field>
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        <Field label="Command (one item per line)">{c.commandLocked ? <Advanced text="Multi-line command" /> : <Textarea aria-label="Command" value={c.command} onChange={(e) => set({ command: e.target.value })} placeholder="image default" className={cn(mono, "min-h-14")} />}</Field>
        <Field label="Arguments (one item per line)">{c.argsLocked ? <Advanced text="Multi-line arguments" /> : <Textarea aria-label="Arguments" value={c.args} onChange={(e) => set({ args: e.target.value })} placeholder="image default" className={cn(mono, "min-h-14")} />}</Field>
      </div>
      <Field label="Ports">
        <RowList items={c.ports} onChange={(ports) => set({ ports })} blank={blankPort} add="Add port" label="port" render={(p, setP) => <>
          <Input aria-label="Port name" placeholder="name" value={p.name} onChange={(e) => setP({ name: e.target.value })} className={cn(mono, "w-28")} />
          <Input aria-label="Container port" placeholder="8080" value={p.containerPort} onChange={(e) => setP({ containerPort: e.target.value })} className={cn(mono, "w-24")} />
          <Choice label="Protocol" className="w-24" value={p.protocol} onChange={(protocol) => setP({ protocol })} options={[["TCP", "TCP"], ["UDP", "UDP"], ["SCTP", "SCTP"]]} />
        </>} />
      </Field>
      <Field label="Environment variables">
        <RowList items={c.env} onChange={(env) => set({ env })} blank={blankEnv} add="Add variable" label="variable" render={(e, setE) => e.type === "advanced" ? <Advanced text={`${e.name || "Entry"} (field/resource reference)`} /> : <>
          <Input aria-label="Variable name" placeholder="NAME" value={e.name} onChange={(ev) => setE({ name: ev.target.value })} className={cn(mono, "w-36")} />
          <Choice label="Variable source" className="w-36" value={e.type} onChange={(type) => setE({ type })} options={[["value", "Literal"], ["configMapKey", "ConfigMap key"], ["secretKey", "Secret key"]]} />
          {e.type === "value"
            ? <Input aria-label="Variable value" placeholder="value" value={e.value} onChange={(ev) => setE({ value: ev.target.value })} className={cn(mono, "flex-1")} />
            : <>
              <Input aria-label="Referenced object" placeholder={e.type === "secretKey" ? "secret name" : "configmap name"} value={e.source} onChange={(ev) => setE({ source: ev.target.value })} className={cn(mono, "w-36")} />
              <Input aria-label="Referenced key" placeholder="key" value={e.key} onChange={(ev) => setE({ key: ev.target.value })} className={cn(mono, "w-28")} />
              <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={e.optional} onChange={(ev) => setE({ optional: ev.target.checked })} /> optional</label>
            </>}
        </>} />
      </Field>
      <Field label="Load all keys from (envFrom)">
        <RowList items={c.envFrom} onChange={(envFrom) => set({ envFrom })} blank={blankEnvFrom} add="Add source" label="source" render={(e, setE) => e.type === "advanced" ? <Advanced text="Source" /> : <>
          <Choice label="envFrom kind" className="w-32" value={e.type} onChange={(type) => setE({ type })} options={[["configMap", "ConfigMap"], ["secret", "Secret"]]} />
          <Input aria-label="envFrom object" placeholder="name" value={e.source} onChange={(ev) => setE({ source: ev.target.value })} className={cn(mono, "w-40")} />
          <Input aria-label="envFrom prefix" placeholder="prefix (optional)" value={e.prefix} onChange={(ev) => setE({ prefix: ev.target.value })} className={cn(mono, "w-36")} />
          <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={e.optional} onChange={(ev) => setE({ optional: ev.target.checked })} /> optional</label>
        </>} />
      </Field>
      <div className="grid gap-3 md:grid-cols-4">
        {(["requests", "limits"] as const).map((group) => (["cpu", "memory"] as const).map((res) => (
          <Field key={`${group}-${res}`} label={`${res.toUpperCase()} ${group === "requests" ? "request" : "limit"}`}>
            <Input aria-label={`${res.toUpperCase()} ${group === "requests" ? "request" : "limit"}`} value={c[group][res]} onChange={(e) => set({ [group]: { ...c[group], [res]: e.target.value } } as Partial<ContainerInput>)} placeholder={res === "cpu" ? "250m" : "256Mi"} className={cn(mono, !QTY.test(c[group][res]) && "border-red-500/60")} />
          </Field>
        )))}
      </div>
      <div className="space-y-2">
        <ProbeEditor label="Startup" value={c.startup} onChange={(startup) => set({ startup })} />
        <ProbeEditor label="Readiness" value={c.readiness} onChange={(readiness) => set({ readiness })} />
        <ProbeEditor label="Liveness" value={c.liveness} onChange={(liveness) => set({ liveness })} />
      </div>
      <Field label="Volume mounts">
        <RowList items={c.mounts} onChange={(mounts) => set({ mounts })} blank={blankMount} add="Add mount" label="mount" render={(m, setM) => <>
          <Choice label="Mounted volume" className="w-36" value={m.volume} onChange={(volume) => setM({ volume })} options={[["", "Select volume"], ...volumes.map((v) => [v, v] as [string, string])]} />
          <Input aria-label="Mount path" placeholder="/data" value={m.mountPath} onChange={(e) => setM({ mountPath: e.target.value })} className={cn(mono, "w-36")} />
          <Input aria-label="Sub-path" placeholder="sub-path (optional)" value={m.subPath} onChange={(e) => setM({ subPath: e.target.value })} className={cn(mono, "w-32")} />
          <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={m.readOnly} onChange={(e) => setM({ readOnly: e.target.checked })} /> read-only</label>
        </>} />
      </Field>
    </div>
  );
}

const blankVolume: VolumeRow = { name: "", type: "emptyDir", source: "", readOnly: false };
const blankToleration: TolerationRow = { key: "", operator: "Equal", value: "", effect: "NoSchedule", seconds: "" };
const blankClaim: ClaimTemplateRow = { name: "", storageClass: "", accessMode: "ReadWriteOnce", size: "1Gi" };
const ACCESS_MODES: [AccessMode, string][] = [["ReadWriteOnce", "ReadWriteOnce (one node)"], ["ReadWriteOncePod", "ReadWriteOncePod (one Pod)"], ["ReadOnlyMany", "ReadOnlyMany"], ["ReadWriteMany", "ReadWriteMany (needs shared storage)"]];
const SINGULAR: Record<WorkloadKind, string> = { Pod: "Pod", Deployment: "Deployment", ReplicaSet: "ReplicaSet", StatefulSet: "StatefulSet", DaemonSet: "DaemonSet", Job: "Job", CronJob: "CronJob" };
const ROUTE: Record<WorkloadKind, string> = { Pod: "pods", Deployment: "deployments", ReplicaSet: "replicasets", StatefulSet: "statefulsets", DaemonSet: "daemonsets", Job: "jobs", CronJob: "cronjobs" };

/** Job run settings, shared by Jobs and a CronJob's Job template. */
function JobSection({ f, set, cron }: { f: WorkloadInput; set: (patch: Partial<WorkloadInput>) => void; cron: boolean }) {
  const ttl = Number(f.ttlSecondsAfterFinished);
  return (
    <div className="space-y-3 rounded-md border border-border/60 p-3">
      <Label>{cron ? "Each run (Job template)" : "Run settings"}</Label>
      <div className="grid gap-4 md:grid-cols-3">
        <Field label="Completions"><Input aria-label="Completions" value={f.completions} onChange={(e) => set({ completions: e.target.value })} placeholder="1 (default)" className={mono} /></Field>
        <Field label="Parallelism"><Input aria-label="Parallelism" value={f.parallelism} onChange={(e) => set({ parallelism: e.target.value })} placeholder="1 (default)" className={mono} /></Field>
        <Field label="Completion mode"><Choice label="Completion mode" value={f.completionMode} onChange={(completionMode) => set({ completionMode })} options={[["NonIndexed", "Any Pods (non-indexed)"], ["Indexed", "Indexed (one per index)"]]} /></Field>
        <Field label="Retry limit (backoffLimit)"><Input aria-label="Retry limit" value={f.backoffLimit} onChange={(e) => set({ backoffLimit: e.target.value })} placeholder="6 (default)" className={mono} /></Field>
        <Field label="Active deadline (seconds)"><Input aria-label="Active deadline" value={f.activeDeadlineSeconds} onChange={(e) => set({ activeDeadlineSeconds: e.target.value })} placeholder="none" className={mono} /></Field>
        <Field label="Delete after finishing (TTL seconds)"><Input aria-label="TTL after finished" value={f.ttlSecondsAfterFinished} onChange={(e) => set({ ttlSecondsAfterFinished: e.target.value })} placeholder="keep" className={mono} /></Field>
      </div>
      <p className="text-xs text-muted-foreground">
        A run succeeds only when {f.completions || "1"} Pod completion(s) succeed; it fails after {f.backoffLimit || "6"} failed retries{f.activeDeadlineSeconds ? ` or ${f.activeDeadlineSeconds} s of running` : ""}. Applying it only submits it: the outcome appears on the detail view.
        {f.ttlSecondsAfterFinished !== "" && Number.isFinite(ttl) && ` The finished Job and its Pods, including their logs, are deleted ${ttl} s after it finishes.`}
      </p>
    </div>
  );
}

/** CronJob schedule, time zone (only when the cluster serves it) and history settings. */
function CronJobSection({ clusterId, f, set }: { clusterId: string; f: WorkloadInput; set: (patch: Partial<WorkloadInput>) => void }) {
  const cluster = useCluster(clusterId);
  const version = cluster.data?.kubernetes_version ?? null;
  const minor = kubernetesMinor(version);
  const zoneServed = minor === null ? null : minor >= TIME_ZONE_MIN_MINOR;
  const scheduleError = f.schedule ? cronScheduleError(f.schedule) : null;
  const deadline = Number(f.startingDeadlineSeconds);
  return (
    <div className="space-y-3 rounded-md border border-border/60 p-3">
      <Label>Schedule</Label>
      <div className="grid gap-4 md:grid-cols-3">
        <Field label="Schedule (cron)"><Input aria-label="Schedule" value={f.schedule} onChange={(e) => set({ schedule: e.target.value })} placeholder="0 3 * * *" className={cn(mono, scheduleError && "border-red-500/60")} /></Field>
        <Field label="Time zone">
          <Input aria-label="Time zone" value={f.timeZone} disabled={zoneServed === false && !f.timeZone} onChange={(e) => set({ timeZone: e.target.value })} placeholder={zoneServed === false ? "not served by this cluster" : "controller time zone (usually UTC)"} className={mono} />
        </Field>
        <Field label="Concurrency"><Choice label="Concurrency" value={f.concurrencyPolicy} onChange={(concurrencyPolicy) => set({ concurrencyPolicy })} options={[["Allow", "Allow overlapping runs"], ["Forbid", "Forbid (skip while one runs)"], ["Replace", "Replace the running Job"]]} /></Field>
        <Field label="Starting deadline (seconds)"><Input aria-label="Starting deadline" value={f.startingDeadlineSeconds} onChange={(e) => set({ startingDeadlineSeconds: e.target.value })} placeholder="none" className={mono} /></Field>
        <Field label="Successful runs kept"><Input aria-label="Successful runs kept" value={f.successfulJobsHistoryLimit} onChange={(e) => set({ successfulJobsHistoryLimit: e.target.value })} placeholder="3 (default)" className={mono} /></Field>
        <Field label="Failed runs kept"><Input aria-label="Failed runs kept" value={f.failedJobsHistoryLimit} onChange={(e) => set({ failedJobsHistoryLimit: e.target.value })} placeholder="1 (default)" className={mono} /></Field>
      </div>
      {scheduleError && <p className="text-xs text-amber-300">{scheduleError}</p>}
      <p className="text-xs text-muted-foreground">
        {zoneServed === true && `This cluster reports ${version}, which serves CronJob time zones. `}
        {zoneServed === false && `This cluster reports ${version}; CronJob time zones need Kubernetes 1.${TIME_ZONE_MIN_MINOR} or later, so schedules use the controller's time zone. `}
        {zoneServed === null && "The cluster's Kubernetes version is unknown here; a time zone is checked by the server dry run, which rejects it where it is not served. "}
        Without a time zone, the schedule follows the kube-controller-manager&apos;s time zone.
      </p>
      {f.startingDeadlineSeconds !== "" && Number.isFinite(deadline) && deadline < 10 && <p className="text-xs text-amber-300">A starting deadline under 10 seconds can cause runs to be skipped, because the controller checks schedules about every 10 seconds.</p>}
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={f.suspend} onChange={(e) => set({ suspend: e.target.checked })} /> Suspended (no runs start until resumed; running Jobs are not stopped)</label>
      <p className="text-xs text-muted-foreground">This is a Kubernetes CronJob, run by the cluster&apos;s controller. It is separate from platform workflow schedules under Operations → Workflows.</p>
    </div>
  );
}

/** StatefulSet identity, update behavior and per-Pod storage (reads installed StorageClasses). */
function StatefulSetSection({ clusterId, f, set, editing }: { clusterId: string; f: WorkloadInput; set: (patch: Partial<WorkloadInput>) => void; editing: boolean }) {
  const classes = useResources(clusterId, "storageclasses", "");
  const rows = classes.data?.items ?? [];
  const defaults = rows.filter((r) => r.default).map((r) => r.name);
  const missing = (name: string) => classes.data && !classes.data.truncated && name && !rows.some((r) => r.name === name);
  const replicas = Number.isInteger(f.replicas) ? f.replicas : 0;
  const partition = Number(f.partition || 0);
  return (
    <div className="space-y-4 rounded-md border border-border/60 p-3">
      <Label>Stable identity</Label>
      <div className="grid gap-4 md:grid-cols-3">
        <Field label={editing ? "Governing Service (immutable)" : "Governing Service name"}><Input aria-label="Governing Service" value={f.serviceName} disabled={editing} onChange={(e) => set({ serviceName: e.target.value })} placeholder="same as the name" className={mono} /></Field>
        {!editing && (
          <Field label="Headless Service">
            <Choice label="Headless Service" value={f.service === "Headless" ? "Headless" : "none"} onChange={(v) => set({ service: v })} options={[["Headless", "Create it (clusterIP: None)"], ["none", "Use an existing Service"]]} />
          </Field>
        )}
        <Field label={editing ? "Pod management (immutable)" : "Pod management"}><Choice label="Pod management" value={f.podManagementPolicy} disabled={editing} onChange={(podManagementPolicy) => set({ podManagementPolicy })} options={[["OrderedReady", "OrderedReady (one at a time)"], ["Parallel", "Parallel"]]} /></Field>
      </div>
      <p className="text-xs text-muted-foreground">
        Pods are named {f.name || "name"}-0 … {f.name || "name"}-{Math.max(replicas - 1, 0)} and keep those names when recreated.
        {f.serviceName.trim() ? ` Each gets the DNS name ${f.name || "name"}-0.${f.serviceName.trim()}.${f.namespace}.svc through the headless Service.` : " Without a governing headless Service, Pods have no stable per-Pod DNS names."}
        {!editing && f.service !== "Headless" && f.serviceName.trim() && " The existing Service must have clusterIP: None and select the Pod template labels; the detail view checks it after creation."}
      </p>
      <div className="grid gap-4 md:grid-cols-3">
        <Field label="Update strategy"><Choice label="Update strategy" value={f.strategy} onChange={(strategy) => set({ strategy })} options={[["RollingUpdate", "Rolling update (highest ordinal first)"], ["OnDelete", "OnDelete (update when you delete a Pod)"]]} /></Field>
        {f.strategy === "RollingUpdate" && <Field label="Partition"><Input aria-label="Partition" value={f.partition} onChange={(e) => set({ partition: e.target.value })} placeholder="0 (update all)" className={mono} /></Field>}
        <Field label="Minimum ready seconds"><Input aria-label="Minimum ready seconds" value={f.minReadySeconds} onChange={(e) => set({ minReadySeconds: e.target.value })} placeholder="0" className={mono} /></Field>
      </div>
      {f.strategy === "OnDelete" && <p className="text-xs text-amber-300/90">OnDelete: template changes are recorded but no Pod is replaced until you delete it. Restart does not replace Pods either.</p>}
      {f.strategy === "RollingUpdate" && partition > 0 && <p className="text-xs text-amber-300/90">Partition {partition}: only ordinals ≥ {partition} are updated{partition >= replicas ? ", which is no current Pod" : ""}; lower ordinals keep the previous template until the partition is lowered.</p>}

      <Label>Per-Pod storage (volume claim templates)</Label>
      {editing ? (
        <ul className="space-y-1 text-xs">
          {f.claimTemplates.map((c) => <li key={c.name} className={mono}>{c.name}: {c.advanced ? "advanced template, kept unchanged" : `${c.size} ${c.accessMode} · ${c.storageClass || "cluster default class"}`}</li>)}
          {!f.claimTemplates.length && <li className="text-muted-foreground">No volume claim templates.</li>}
          <li className="text-muted-foreground">Volume claim templates are immutable. Changing size, class or access mode needs a new StatefulSet and a data migration the platform does not perform.</li>
        </ul>
      ) : (
        <RowList items={f.claimTemplates} onChange={(claimTemplates) => set({ claimTemplates })} blank={blankClaim} add="Add volume claim template" label="claim template" render={(c, setC) => <>
          <Input aria-label="Claim template name" placeholder="data" value={c.name} onChange={(e) => setC({ name: e.target.value })} className={cn(mono, "w-28")} />
          <Input aria-label="Storage size" placeholder="1Gi" value={c.size} onChange={(e) => setC({ size: e.target.value })} className={cn(mono, "w-20")} />
          <Choice label="Access mode" className="w-56" value={c.accessMode} onChange={(accessMode) => setC({ accessMode })} options={ACCESS_MODES} />
          <Choice label="Storage class" className="w-56" value={c.storageClass} onChange={(storageClass) => setC({ storageClass })} options={[["", defaults.length ? `Cluster default (${defaults.join(", ")})` : "Cluster default"], ...rows.map((r) => [r.name, `${r.name} · ${String(r.provisioner ?? "")}`] as [string, string]), ...(c.storageClass && !rows.some((r) => r.name === c.storageClass) ? [[c.storageClass, `${c.storageClass} (not found)`] as [string, string]] : [])]} />
          {missing(c.storageClass) && <span className="text-xs text-amber-300">StorageClass not found; claims would stay Pending.</span>}
        </>} />
      )}
      {!editing && f.claimTemplates.length > 0 && classes.data && !rows.length && <p className="text-xs text-amber-300">No StorageClasses were returned. Claims stay Pending unless a matching PersistentVolume already exists.</p>}
      {!editing && f.claimTemplates.length > 0 && classes.data && rows.length > 0 && !defaults.length && f.claimTemplates.some((c) => !c.storageClass) && <p className="text-xs text-amber-300">No default StorageClass is marked; choose a class or claims may stay Pending.</p>}
      {classes.isError && <p className="text-xs text-muted-foreground">Installed StorageClasses could not be read with your access; class names are not checked here.</p>}
      <div className="grid gap-4 md:grid-cols-2">
        <Field label="When the StatefulSet is deleted, its PVCs are"><Choice label="PVC retention on delete" value={f.retainOnDelete} onChange={(retainOnDelete) => set({ retainOnDelete })} options={[["", "Cluster default (retained)"], ["Retain", "Retained"], ["Delete", "Deleted"]]} /></Field>
        <Field label="When scaled down, removed Pods' PVCs are"><Choice label="PVC retention on scale-down" value={f.retainOnScale} onChange={(retainOnScale) => set({ retainOnScale })} options={[["", "Cluster default (retained)"], ["Retain", "Retained"], ["Delete", "Deleted"]]} /></Field>
      </div>
      <p className="text-xs text-muted-foreground">
        Each Pod gets its own claim, named &lt;template&gt;-{f.name || "name"}-&lt;ordinal&gt;, that outlives Pod restarts and recreation. Retained claims also outlive scale-down and deletion of the StatefulSet, and are reused if it returns. Whether the volume itself is kept when a claim is deleted follows its StorageClass reclaim policy.
        Nothing here backs up or restores data, and behavior depends on the installed CSI driver.
      </p>
    </div>
  );
}

/** DaemonSet node targeting preview from node labels/taints; the controller's count stays authoritative. */
function DaemonSetPreview({ clusterId, f }: { clusterId: string; f: WorkloadInput }) {
  const nodes = useClusterNodes(clusterId);
  if (nodes.isError) return <p className="text-xs text-muted-foreground">Nodes could not be read with your access; eligibility is not previewed.</p>;
  if (!nodes.data) return null;
  const result = daemonSetEligibility(nodes.data, f.nodeSelector, f.tolerations);
  return (
    <div role="status" aria-label="Node eligibility" className="space-y-1 text-xs">
      <p className={result.eligible.length ? "text-muted-foreground" : "text-amber-300"}>
        Preview: {result.eligible.length} of {nodes.data.length} node(s) admit this DaemonSet{result.eligible.length ? ` (${result.eligible.join(", ")})` : ", so no Pods would run"}.
      </p>
      {result.labelMismatch.length > 0 && <p className="text-muted-foreground">Excluded by node selector: {result.labelMismatch.join(", ")}.</p>}
      {result.tainted.length > 0 && <p className="text-muted-foreground">Excluded by taints without a matching toleration: {result.tainted.join(", ")}.</p>}
      <p className="text-muted-foreground">Based on node labels and NoSchedule/NoExecute taints only; node affinity, resources and admission are not evaluated. The controller&apos;s desired count after apply is authoritative.</p>
    </div>
  );
}

export interface WorkloadEdit {
  /** Cleaned live object returned by the detail endpoint. */
  base: Record<string, unknown>;
  expectedTarget?: ExpectedTarget;
}

/**
 * Shared guided form for Pods, Deployments and ReplicaSets. New objects are generated from
 * the form; edits merge declared fields onto the live object and keep everything else.
 * Both paths end in the same server-bound YAML review used everywhere else.
 */
export function WorkloadForm({ clusterId, kind, edit, compact = false, onApplied }: { clusterId: string; kind: WorkloadKind; edit?: WorkloadEdit; compact?: boolean; onApplied?: (response: ApplyResponse) => void }) {
  const editing = Boolean(edit);
  const namespaces = useClusterNamespaces(editing ? null : clusterId);
  const parsed = useMemo(() => (edit ? parseWorkload(edit.base) : null), [edit]);
  const [f, setF] = useState<WorkloadInput>(() => parsed?.input ?? newWorkload(kind));
  const [active, setActive] = useState(0);
  const [review, setReview] = useState<string | null>(null);
  const [accepted, setAccepted] = useState<ApplyResponse | null>(null);
  const set = (patch: Partial<WorkloadInput>) => setF((prev) => ({ ...prev, ...patch }));
  const controller = kind !== "Pod";
  const replicas = hasReplicas(kind);
  const batch = isBatch(kind);
  const cluster = useCluster(clusterId);
  const manifest = useMemo(() => buildManifest(f, edit?.base), [f, edit]);
  const locked = useMemo(() => (edit ? immutableChanges(edit.base, buildWorkloadObject(f, edit.base)) : []), [f, edit]);
  const errors = [...validateWorkload(f, editing, { kubernetesVersion: cluster.data?.kubernetes_version ?? null }), ...locked.map((path) => `${path} cannot be changed on an existing ${SINGULAR[kind]}; ${kind === "Pod" ? "create a new Pod or edit its controller" : kind === "StatefulSet" ? "create a new StatefulSet (existing claims and data are not migrated)" : kind === "Job" ? "create a new Job (to change future scheduled runs, edit the CronJob)" : "create a new object"} instead (no hidden replacement)`)];
  const volumeNames = [...f.volumes.map((v) => v.name), ...(kind === "StatefulSet" ? f.claimTemplates.map((c) => c.name) : [])].filter(Boolean);
  const container = f.containers[Math.min(active, f.containers.length - 1)];

  const setName = (name: string) => setF((prev) => {
    const relabel = (rows: KV[]) => (rows.length === 0 ? [{ key: "app", value: name }] : rows.map((r) => (r.key === "app" && r.value === prev.name ? { ...r, value: name } : r)));
    const serviceName = kind === "StatefulSet" && (prev.serviceName === "" || prev.serviceName === prev.name) ? name : prev.serviceName;
    return { ...prev, name, serviceName, templateLabels: relabel(prev.templateLabels), selector: controller ? relabel(prev.selector) : prev.selector };
  });

  if (review !== null) {
    const objectHref = workloadHref(clusterId, kind, { namespace: f.namespace, name: f.name, tab: "overview" });
    return (
      <Section title="Review and apply" description="Edit the generated YAML if needed, run a dry run to validate against the cluster, then apply.">
        <Button variant="ghost" size="sm" className="-ml-2" onClick={() => { setReview(null); setAccepted(null); }}><ArrowLeft /> Back to the form</Button>
        {accepted?.ok && (
          <p role="status" className="rounded border border-emerald-500/30 bg-emerald-500/5 p-2 text-sm">
            {kind === "Job" ? "Kubernetes accepted the Job. That is not a successful run: its outcome (running, succeeded or failed) is observed separately"
              : kind === "CronJob" ? "Kubernetes accepted the CronJob. Nothing has run yet: Jobs start at the next scheduled time (or with Run now), and their outcomes are observed separately"
              : "Kubernetes accepted the desired state. That is not a completed rollout: readiness, replicas and events are observed separately"}{" "}
            {!editing && objectHref ? <Link className="underline" href={objectHref}>on the {SINGULAR[kind]}&apos;s detail view</Link> : "on the Overview, Pods and Events tabs"}.
          </p>
        )}
        <YamlApplyPanel clusterId={clusterId} initial={review} defaultNamespace={f.namespace} allowNamespace={false} expectedTarget={edit?.expectedTarget} onApplied={(response) => { setAccepted(response); onApplied?.(response); }} />
      </Section>
    );
  }

  return (
    <div className={cn("grid gap-6", !compact && "xl:grid-cols-[1fr_28rem]")}>
      <Card>
        <CardContent className="space-y-6">
          {parsed && parsed.preserved.length > 0 && (
            <div role="note" className="rounded border border-sky-500/30 bg-sky-500/5 p-2 text-xs">
              <p className="font-medium">Kept unchanged (not represented in this form; edit in YAML):</p>
              <ul className="mt-1 list-disc pl-4 text-muted-foreground">{parsed.preserved.map((p) => <li key={p}>{p}</li>)}</ul>
            </div>
          )}
          {editing && kind === "Pod" && <p className="text-xs text-amber-300/90">Most Pod fields are immutable. Image, label/annotation and added-toleration changes are allowed; anything else is refused rather than deleting and recreating the Pod.</p>}
          {editing && kind === "ReplicaSet" && <p className="text-xs text-muted-foreground">Pod template changes apply to Pods created later; existing Pods are not replaced by a ReplicaSet.</p>}
          {editing && kind === "StatefulSet" && <p className="text-xs text-muted-foreground">Template changes roll out by ordinal according to the update strategy. Service identity, Pod management and volume claim templates are fixed after creation.</p>}
          {editing && kind === "DaemonSet" && <p className="text-xs text-muted-foreground">Template changes roll out node by node according to the update strategy; scheduling fields not shown here are kept.</p>}
          {editing && kind === "Job" && <p className="text-xs text-amber-300/90">An existing Job&apos;s Pod template, completions and completion mode are fixed. Parallelism, active deadline, retry limit, TTL and labels can change; anything else is refused rather than recreating the Job.</p>}
          {editing && kind === "CronJob" && <p className="text-xs text-muted-foreground">Changes apply to Jobs created after this edit. Jobs that already exist, including running ones, keep the template they started with.</p>}
          <div className="grid gap-4 md:grid-cols-3">
            <Field label="Name"><Input aria-label="Name" value={f.name} disabled={editing} onChange={(e) => setName(e.target.value)} placeholder="web" /></Field>
            <Field label="Namespace">
              {editing ? <Input aria-label="Namespace" value={f.namespace} disabled /> : (
                <Select value={f.namespace} onValueChange={(v) => set({ namespace: v })}>
                  <SelectTrigger className="w-full" aria-label="Namespace"><SelectValue /></SelectTrigger>
                  <SelectContent>{(namespaces.data ?? [{ name: "default" }]).map((n) => <SelectItem key={n.name} value={n.name}>{n.name}</SelectItem>)}</SelectContent>
                </Select>
              )}
            </Field>
            {replicas
              ? <Field label="Replicas"><Input aria-label="Replicas" type="number" min={0} value={f.replicas} onChange={(e) => set({ replicas: Number(e.target.value) })} /></Field>
              : kind === "DaemonSet" ? <Field label="Pods"><p className="pt-2 text-xs text-muted-foreground">One per eligible node; there is no replica count.</p></Field>
              : <Field label="Restart policy"><Choice label="Restart policy" value={f.restartPolicy} disabled={editing && kind !== "CronJob"} onChange={(restartPolicy) => set({ restartPolicy })} options={batch ? [["Never", "Never (retry with a new Pod)"], ["OnFailure", "OnFailure (restart in place)"]] : [["Always", "Always"], ["OnFailure", "OnFailure"], ["Never", "Never"]]} /></Field>}
          </div>
          {kind === "Deployment" && (
            <div className="grid gap-4 md:grid-cols-3">
              <Field label="Update strategy"><Choice label="Update strategy" value={f.strategy} onChange={(strategy) => set({ strategy })} options={[["RollingUpdate", "Rolling update"], ["Recreate", "Recreate (downtime)"]]} /></Field>
              {f.strategy === "RollingUpdate" && <>
                <Field label="Max surge"><Input aria-label="Max surge" value={f.maxSurge} onChange={(e) => set({ maxSurge: e.target.value })} placeholder="25% (default)" className={mono} /></Field>
                <Field label="Max unavailable"><Input aria-label="Max unavailable" value={f.maxUnavailable} onChange={(e) => set({ maxUnavailable: e.target.value })} placeholder="25% (default)" className={mono} /></Field>
              </>}
            </div>
          )}
          {kind === "StatefulSet" && <StatefulSetSection clusterId={clusterId} f={f} set={set} editing={editing} />}
          {kind === "CronJob" && <CronJobSection clusterId={clusterId} f={f} set={set} />}
          {batch && <JobSection f={f} set={set} cron={kind === "CronJob"} />}
          {kind === "DaemonSet" && (
            <div className="grid gap-4 md:grid-cols-4">
              <Field label="Update strategy"><Choice label="Update strategy" value={f.strategy} onChange={(strategy) => set({ strategy })} options={[["RollingUpdate", "Rolling update"], ["OnDelete", "OnDelete (update when you delete a Pod)"]]} /></Field>
              {f.strategy === "RollingUpdate" && <>
                <Field label="Max unavailable"><Input aria-label="Max unavailable" value={f.maxUnavailable} onChange={(e) => set({ maxUnavailable: e.target.value })} placeholder="1 (default)" className={mono} /></Field>
                <Field label="Max surge"><Input aria-label="Max surge" value={f.maxSurge} onChange={(e) => set({ maxSurge: e.target.value })} placeholder="0 (default)" className={mono} /></Field>
              </>}
              <Field label="Minimum ready seconds"><Input aria-label="Minimum ready seconds" value={f.minReadySeconds} onChange={(e) => set({ minReadySeconds: e.target.value })} placeholder="0" className={mono} /></Field>
              {f.strategy === "OnDelete" && <p className="text-xs text-amber-300/90 md:col-span-4">OnDelete: template changes are recorded but no Pod is replaced until you delete it. Restart does not replace Pods either.</p>}
            </div>
          )}
          <div className="grid gap-4 md:grid-cols-2">
            {hasSelector(kind) && <Field label={editing ? "Selector (immutable)" : "Selector labels"}><KVEditor items={f.selector} disabled={editing} onChange={(selector) => set({ selector })} placeholder={["label", "value"]} add="Add selector label" /></Field>}
            <Field label={controller ? "Pod template labels" : "Labels"}><KVEditor items={f.templateLabels} onChange={(templateLabels) => set({ templateLabels })} placeholder={["label", "value"]} add="Add label" /></Field>
            {controller && <Field label={`${SINGULAR[kind]} labels`}><KVEditor items={f.labels} onChange={(labels) => set({ labels })} placeholder={["label", "value"]} add="Add label" /></Field>}
            {controller && <Field label={`${SINGULAR[kind]} annotations`}><KVEditor items={f.annotations} onChange={(annotations) => set({ annotations })} placeholder={["annotation", "value"]} add="Add annotation" /></Field>}
            <Field label={controller ? "Pod template annotations" : "Annotations"}><KVEditor items={f.templateAnnotations} onChange={(templateAnnotations) => set({ templateAnnotations })} placeholder={["annotation", "value"]} add="Add annotation" /></Field>
          </div>

          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2" role="tablist" aria-label="Containers">
              <Label>Containers</Label>
              {f.containers.map((c, i) => (
                <Button key={i} role="tab" aria-selected={i === active} size="xs" variant={i === active ? "default" : "outline"} onClick={() => setActive(i)}>{c.name || `container ${i + 1}`}</Button>
              ))}
              <Button size="xs" variant="ghost" onClick={() => { set({ containers: [...f.containers, emptyContainer(`container-${f.containers.length + 1}`)] }); setActive(f.containers.length); }}><Plus /> Add container</Button>
            </div>
            {container && (
              <div className="space-y-3 rounded-md border border-border p-3">
                <div className="flex flex-wrap gap-2">
                  <Button size="xs" variant="ghost" disabled={active === 0} onClick={() => { set({ containers: move(f.containers, active, -1) }); setActive(active - 1); }}><ArrowUp /> Move earlier</Button>
                  <Button size="xs" variant="ghost" disabled={active >= f.containers.length - 1} onClick={() => { set({ containers: move(f.containers, active, 1) }); setActive(active + 1); }}><ArrowDown /> Move later</Button>
                  <Button size="xs" variant="ghost" className="ml-auto" disabled={f.containers.length < 2} onClick={() => { set({ containers: f.containers.filter((_, j) => j !== active) }); setActive(Math.max(0, active - 1)); }}><X /> Remove container</Button>
                </div>
                <ContainerEditor c={container} volumes={volumeNames} editingPod={editing && kind === "Pod"} set={(patch) => set({ containers: update(f.containers, Math.min(active, f.containers.length - 1), patch) })} />
              </div>
            )}
          </div>

          <Field label="Volumes">
            <RowList items={f.volumes} onChange={(volumes) => set({ volumes })} blank={blankVolume} add="Add volume" label="volume" render={(v, setV) => v.type === "advanced" ? <Advanced text={`${v.name} (volume source)`} /> : <>
              <Input aria-label="Volume name" placeholder="name" value={v.name} onChange={(e) => setV({ name: e.target.value })} className={cn(mono, "w-32")} />
              <Choice label="Volume type" className="w-44" value={v.type} onChange={(type) => setV({ type })} options={[["emptyDir", "emptyDir (scratch)"], ["configMap", "ConfigMap"], ["secret", "Secret"], ["persistentVolumeClaim", "Existing PVC"]]} />
              {v.type !== "emptyDir" && <Input aria-label="Volume source" placeholder="object name" value={v.source} onChange={(e) => setV({ source: e.target.value })} className={cn(mono, "w-40")} />}
              {v.type === "persistentVolumeClaim" && <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={v.readOnly} onChange={(e) => setV({ readOnly: e.target.checked })} /> read-only</label>}
            </>} />
            <p className="text-xs text-muted-foreground">emptyDir is deleted with its Pod. Referencing a PVC does not create or back up storage.</p>
          </Field>

          <div className="grid gap-4 md:grid-cols-2">
            <Field label="Image pull secrets"><Input aria-label="Image pull secrets" value={f.pullSecrets} onChange={(e) => set({ pullSecrets: e.target.value })} placeholder="regcred, other-secret" className={mono} /></Field>
            <Field label="Service account"><Input aria-label="Service account" value={f.serviceAccountName} onChange={(e) => set({ serviceAccountName: e.target.value })} placeholder="default" className={mono} /></Field>
            {kind === "Deployment" && !editing && (
              <Field label="Expose with a Service">
                <Choice label="Expose with a Service" value={f.service} onChange={(service) => set({ service })} options={[["none", "No Service"], ["ClusterIP", "ClusterIP (in-cluster)"], ["NodePort", "NodePort"], ["LoadBalancer", "LoadBalancer"]]} />
              </Field>
            )}
          </div>
          <div className="space-y-2">
            <Label>Scheduling</Label>
            {kind !== "DaemonSet" && !batch && <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={f.spreadAcrossNodes} onChange={(e) => set({ spreadAcrossNodes: e.target.checked })} /> Spread {controller ? "replicas" : "matching Pods"} across nodes (soft constraint)</label>}
            <KVEditor items={f.nodeSelector} onChange={(nodeSelector) => set({ nodeSelector })} placeholder={["node label key", "value"]} add="Require node label" />
            <RowList items={f.tolerations} onChange={(tolerations) => set({ tolerations })} blank={blankToleration} add="Add toleration" label="toleration" render={(t, setT) => <>
              <Input aria-label="Toleration key" placeholder="taint key" value={t.key} onChange={(e) => setT({ key: e.target.value })} className={cn(mono, "w-40")} />
              <Choice label="Toleration operator" className="w-24" value={t.operator} onChange={(operator) => setT({ operator })} options={[["Equal", "Equal"], ["Exists", "Exists"]]} />
              {t.operator === "Equal" && <Input aria-label="Toleration value" placeholder="value" value={t.value} onChange={(e) => setT({ value: e.target.value })} className={cn(mono, "w-28")} />}
              <Choice label="Toleration effect" className="w-40" value={t.effect} onChange={(effect) => setT({ effect })} options={[["", "Any effect"], ["NoSchedule", "NoSchedule"], ["PreferNoSchedule", "PreferNoSchedule"], ["NoExecute", "NoExecute"]]} />
              {t.effect === "NoExecute" && <Input aria-label="Toleration seconds" placeholder="seconds" value={t.seconds} onChange={(e) => setT({ seconds: e.target.value })} className="w-24 text-xs" />}
            </>} />
            {kind === "DaemonSet" && <DaemonSetPreview clusterId={clusterId} f={f} />}
          </div>
          {errors.length > 0 && <ul role="alert" className="space-y-1 text-sm text-amber-300/90">{errors.map((e) => <li key={e}>• {e}</li>)}</ul>}
          <div className="flex items-center justify-end gap-3 border-t border-border/60 pt-4">
            {compact && <span className="text-xs text-muted-foreground">The generated YAML is shown for review before anything is applied.</span>}
            <Button disabled={errors.length > 0} onClick={() => setReview(manifest)}>Review YAML</Button>
          </div>
        </CardContent>
      </Card>
      {!compact && (
        <div className="space-y-2">
          <p className="text-sm font-medium">Generated manifest</p>
          <YamlEditor value={manifest} readOnly height="720px" />
        </div>
      )}
    </div>
  );
}

const DESCRIPTION: Record<WorkloadKind, string> = {
  Job: "Run Pods to completion. Applying a Job submits it; whether it succeeds or fails is observed on its detail view.",
  CronJob: "Create Jobs on a schedule with the cluster's CronJob controller. Edits affect future runs only. Platform workflow schedules are separate.",
  StatefulSet: "Create a StatefulSet: Pods with stable names, ordered updates and their own persistent claims. Storage depends on the installed StorageClasses; nothing here backs up data.",
  DaemonSet: "Run one Pod on every eligible node, chosen by node selector and tolerations. There is no replica count.",
  Deployment: "Describe the application; the platform generates the Kubernetes manifests, validates them with a server dry run and applies them.",
  ReplicaSet: "Create a standalone ReplicaSet. Most applications should use a Deployment, which manages ReplicaSets and rollouts for you.",
  Pod: "Create a single unmanaged Pod. Nothing recreates it if it fails or its node is lost; use a controller for long-running services.",
};

function NewWorkloadPage({ kind }: { kind: WorkloadKind }) {
  const title: Record<WorkloadKind, string> = { Pod: "New pod", Deployment: "New deployment", ReplicaSet: "New ReplicaSet", StatefulSet: "New StatefulSet", DaemonSet: "New DaemonSet", Job: "New Job", CronJob: "New CronJob" };
  return (
    <div className="space-y-6">
      <Button asChild variant="ghost" size="sm" className="-ml-2"><Link href={`/workloads/${ROUTE[kind]}`}><ArrowLeft /> {`${SINGULAR[kind]}s`}</Link></Button>
      <PageHeader eyebrow="Workloads" title={title[kind]} description={DESCRIPTION[kind]} />
      <ClusterScope>{(id) => <WorkloadForm key={id} clusterId={id} kind={kind} />}</ClusterScope>
    </div>
  );
}

export function NewDeploymentPage() { return <NewWorkloadPage kind="Deployment" />; }
export function NewPodPage() { return <NewWorkloadPage kind="Pod" />; }
export function NewReplicaSetPage() { return <NewWorkloadPage kind="ReplicaSet" />; }
export function NewStatefulSetPage() { return <NewWorkloadPage kind="StatefulSet" />; }
export function NewDaemonSetPage() { return <NewWorkloadPage kind="DaemonSet" />; }
export function NewJobPage() { return <NewWorkloadPage kind="Job" />; }
export function NewCronJobPage() { return <NewWorkloadPage kind="CronJob" />; }

"use client";

import { REPLACED_RESOURCE, sameResource } from "@/lib/api/resource-search";

import { Eye, Pause, Play, RotateCcw, RotateCw, Scaling, Trash2, Zap } from "lucide-react";
import { useState } from "react";
import Link from "next/link";
import { workloadHref, type ResourceTarget } from "./workspace-state";
import { InventoryNotice } from "@/features/kubernetes/inventory-controls";
import { toast } from "sonner";

import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { StatusPill } from "@/components/common/status";
import { useCan } from "@/components/providers/auth";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { SecurityResourceOverview } from "@/features/security/resource-overview";
import { LiveError, PodStatusBadge } from "@/features/kubernetes/shared";
import {
  objectIdentity,
  resourceIdentity,
  useCronJobSuspend,
  useCronJobTrigger,
  useDeleteScalingPolicy,
  useDeleteResource,
  useResource,
  useRestart,
  useRevealSecret,
  useRollback,
  useScale,
  useSetScalingPolicy,
  type ResourceDetail,
  type ResourceKind,
  type JobOutcome,
  type ServiceExposure,
  type StatefulPrerequisites,
  type TriggerResult,
} from "@/lib/api/workloads";
import { formatAge, formatDateTime } from "@/lib/format";
import { JobOutcomeBadge, KIND_CONFIG, RolloutBadge } from "./kinds";
import { PodLogs, PodTerminal } from "./pod-io";
import { actionProgress, containerRows, errorText, newRunToken, type ActionRecord } from "./operations";
import { YamlApplyPanel } from "./yaml-apply";
import { WorkloadForm } from "./deployment-form";
import { ConfigMapForm, SecretForm } from "./config-form";
import { base64Size } from "./config-manifest";
import { ServiceForm } from "./service-form";
import { controllerOwner, editBase, type WorkloadKind } from "./deployment-manifest";

const FORM_KIND: Partial<Record<ResourceKind, WorkloadKind>> = { pods: "Pod", deployments: "Deployment", replicasets: "ReplicaSet", statefulsets: "StatefulSet", daemonsets: "DaemonSet", jobs: "Job", cronjobs: "CronJob" };

/** Events of this object's current UID (read with the object itself, so never another incarnation's). */
function Events({ detail }: { detail: ResourceDetail }) {
  const source = detail.coverage?.sources.events;
  if (source?.state === "unavailable") {
    return <p role="status" className={source.reason === "denied" ? "text-sm text-red-300" : "text-sm text-amber-300"}>{source.reason === "denied" ? "Kubernetes denied reading this object's events. The details on the other tabs are still current." : "Events could not be read right now. The details on the other tabs are still current; refresh to try again."}</p>;
  }
  return (
    <div className="space-y-2">
      {source?.truncated && <p className="text-xs text-amber-300">More events exist than were read; showing the {detail.events.length} most recent.</p>}
      {!detail.events.length ? <p className="text-sm text-muted-foreground">Kubernetes returned no events for this object. Events expire after about an hour, so older activity is not shown.</p> : (
        <ul className="space-y-2 text-sm" aria-label="Events">
          {detail.events.map((e, i) => (
            <li key={i} className="flex flex-wrap gap-2">
              {e.type && <StatusPill tone={e.type === "Warning" ? "warning" : "neutral"}>{e.type}</StatusPill>}
              {e.reason && <span className="font-medium">{e.reason}</span>}
              <span className="min-w-[12rem] flex-1 text-muted-foreground">{e.message}</span>
              <span className="shrink-0 text-xs text-muted-foreground">
                {e.last_seen ? <time dateTime={e.last_seen} title={formatDateTime(e.last_seen)}>{formatAge(e.last_seen)}</time> : null}
                {e.count && e.count > 1 ? ` · ${e.count} times${e.first_seen ? ` since ${formatAge(e.first_seen)}` : ""}` : ""}
                {e.source ? ` · ${e.source}` : ""}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Autoscalers that own this workload's replica count; direct scaling would be overridden. */
function AutoscalerNotice({ detail }: { detail: ResourceDetail }) {
  const source = detail.coverage?.sources.scaling_policy;
  if (source?.state === "unavailable") return <p role="status" className="text-sm text-amber-300">Autoscalers could not be read, so Scale is unavailable: the platform will not change replicas it cannot confirm are unmanaged.</p>;
  const scalers = detail.autoscalers ?? [];
  if (!scalers.length) return null;
  return (
    <section aria-label="Autoscalers" className="space-y-1 rounded-md border border-amber-500/30 bg-amber-500/5 p-2 text-sm">
      {scalers.map((a) => (
        <p key={a.uid ?? a.name}>
          HorizontalPodAutoscaler <span className="font-mono text-xs">{a.name}</span>{a.managed_by_platform ? " (this platform's scaling policy)" : " (managed outside this platform)"} sets replicas between {a.minimum} and {a.maximum ?? "?"}
          {a.current_replicas != null ? `; now ${a.current_replicas}` : ""}{a.desired_replicas != null ? `, wants ${a.desired_replicas}` : ""}{a.scaling_limited ? ` (limited: ${a.limited_reason ?? "at a bound"})` : ""}.
        </p>
      ))}
      <p className="text-xs text-muted-foreground">Direct scaling is refused while an autoscaler manages replicas{scalers.length > 1 ? ". Several autoscalers target this workload and conflict with each other; keep only one" : ""}.</p>
    </section>
  );
}

/** An accepted action, kept apart from what the controller has observed since. */
function ActionNotice({ record, detail, onDismiss }: { record: ActionRecord; detail: ResourceDetail; onDismiss: () => void }) {
  const progress = actionProgress(record, detail.object);
  return (
    <div role="status" className="flex items-start gap-2 rounded border border-sky-500/30 bg-sky-500/5 p-2 text-sm">
      <p className="flex-1">
        {record.label}: Kubernetes accepted the request{typeof record.generation === "number" ? ` (generation ${record.generation})` : ""}.{" "}
        {progress === "observed" ? <>The controller has observed it{detail.rollout ? <>; rollout: <RolloutBadge rollout={detail.rollout} /> {detail.rollout.message}</> : "."}</>
          : progress === "replaced" ? "The object was replaced since; this result no longer applies."
          : "Waiting for the controller to observe it; acceptance is not a completed rollout."}
      </p>
      <Button size="xs" variant="ghost" onClick={onDismiss}>Dismiss</Button>
    </div>
  );
}

function PodsTable({ detail, clusterId }: { detail: ResourceDetail; clusterId: string }) {
  const pods = detail.pods ?? [];
  if (!pods.length) return <p className="text-sm text-muted-foreground">No pods.</p>;
  return (
    <Table>
      <TableHeader><TableRow><TableHead>Pod</TableHead><TableHead>Status</TableHead><TableHead>Ready</TableHead><TableHead>Restarts</TableHead><TableHead>Node</TableHead></TableRow></TableHeader>
      <TableBody>
        {pods.map((p) => (
          <TableRow key={p.name}>
            <TableCell className="font-mono text-xs"><Link className="underline" href={workloadHref(clusterId, "Pod", { namespace: p.namespace, name: p.name, uid: p.uid })!}>{p.name}</Link></TableCell>
            <TableCell><PodStatusBadge status={p.status} problem={p.problem} phase={p.phase} /></TableCell>
            <TableCell>{p.ready}</TableCell>
            <TableCell>{p.restarts}</TableCell>
            <TableCell className="text-sm">{p.node ?? "—"}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function History({ clusterId, detail, onAccepted }: { clusterId: string; detail: ResourceDetail; onAccepted: (record: ActionRecord) => void }) {
  const canWrite = useCan("clusters.write");
  const rollback = useRollback(clusterId, resourceIdentity(detail));
  const [target, setTarget] = useState<number | null>(null);
  const namespace = detail.summary.namespace ?? "default";
  const { name } = detail.summary;
  return (
    <>
      <Table>
        <TableHeader><TableRow><TableHead>Revision</TableHead><TableHead>Images</TableHead><TableHead>Change cause</TableHead><TableHead>Created</TableHead><TableHead /></TableRow></TableHeader>
        <TableBody>
          {(detail.history ?? []).map((h) => (
            <TableRow key={h.replicaset}>
              <TableCell>{h.revision} {h.current && <StatusPill tone="success">current</StatusPill>}</TableCell>
              <TableCell className="font-mono text-xs">{h.images.join(", ")}</TableCell>
              <TableCell className="text-xs text-muted-foreground">{h.change_cause ?? "—"}</TableCell>
              <TableCell className="text-sm text-muted-foreground">{formatDateTime(h.created)}</TableCell>
              <TableCell className="text-right">
                {canWrite && !h.current && h.revision && (
                  <Button size="xs" variant="outline" onClick={() => setTarget(h.revision)}><RotateCcw /> Roll back</Button>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <ConfirmDialog
        open={target !== null}
        onOpenChange={(open) => !open && setTarget(null)}
        destructive={false}
        title={`Roll back ${name} to revision ${target}?`}
        description={<p>The pod template of revision {target} becomes current and a new rollout starts. The request is refused if the Deployment changed since you opened it.</p>}
        confirmLabel="Roll back"
        pending={rollback.isPending}
        onConfirm={() =>
          target &&
          rollback.mutate(
            { namespace, name, revision: target },
            { onSuccess: (r) => { onAccepted({ label: `Rollback to revision ${target}`, generation: r.generation }); setTarget(null); }, onError: (e) => toast.error("Rollback failed", { description: errorText(e) }) },
          )
        }
      />
    </>
  );
}

function DataView({ clusterId, detail }: { clusterId: string; detail: ResourceDetail }) {
  const canReveal = useCan("secrets.reveal");
  const reveal = useRevealSecret(clusterId);
  const isSecret = detail.kind === "Secret";
  const data = (detail.object.data ?? {}) as Record<string, string>;
  const binary = (isSecret ? {} : detail.object.binaryData ?? {}) as Record<string, string>;
  const revealed = canReveal ? reveal.data?.values : undefined;
  return (
    <div className="space-y-3">
      {canReveal && isSecret && !revealed && (
        <Button size="sm" variant="outline" disabled={reveal.isPending} onClick={() => reveal.mutate({ namespace: detail.summary.namespace ?? "default", name: detail.summary.name })}>
          <Eye /> Reveal values (audited)
        </Button>
      )}
      <dl className="space-y-2">
        {Object.keys(data).sort().map((key) => (
          <div key={key} className="rounded-md border border-border p-2">
            <dt className="font-mono text-xs text-muted-foreground">{key}</dt>
            <dd className="font-mono text-xs whitespace-pre-wrap break-all">
              {isSecret ? (revealed ? (revealed[key]?.binary ? `(binary, base64) ${revealed[key].text}` : revealed[key]?.text) : "••••••••") : data[key]}
            </dd>
          </div>
        ))}
      </dl>
      {Object.keys(binary).length > 0 && (
        <dl className="space-y-2" aria-label="Binary data">
          {Object.keys(binary).sort().map((key) => (
            <div key={key} className="rounded-md border border-border p-2">
              <dt className="font-mono text-xs text-muted-foreground">{key}</dt>
              <dd className="text-xs text-muted-foreground">binary, {base64Size(binary[key]).toLocaleString()} bytes (binaryData)</dd>
            </div>
          ))}
        </dl>
      )}
      {!Object.keys(data).length && !Object.keys(binary).length && <p className="text-sm text-muted-foreground">No data.</p>}
    </div>
  );
}

const SERVICE_STATE: Record<StatefulPrerequisites["service"]["state"], [string, boolean]> = {
  headless: ["is headless and selects this StatefulSet's Pods, so each Pod has a stable DNS name.", false],
  not_headless: ["has a cluster IP. Per-Pod DNS names need a headless Service (clusterIP: None); clusterIP cannot be changed in place, so create a separate headless Service.", true],
  selector_mismatch: ["is headless but does not select the Pod template labels, so Pods get no per-Pod DNS records. Align the Service selector with the template labels.", true],
  missing: ["was not found in this namespace. Pods run, but have no stable DNS names until a headless Service with that name selects them.", true],
  unspecified: ["is not set. Pods have stable names but no per-Pod DNS records.", true],
  unavailable: ["could not be read with your access; see coverage above.", true],
};
const CLASS_STATE: Record<StatefulPrerequisites["templates"][number]["class_state"], string> = {
  present: "StorageClass installed",
  missing: "StorageClass not found: new claims stay Pending until it exists or a matching PersistentVolume is available",
  default: "uses the default StorageClass",
  no_default: "no StorageClass named and no default class marked: new claims may stay Pending",
  unknown: "StorageClasses could not be fully read; class not checked",
};

/** StatefulSet identity, storage prerequisites and data-retention behavior (observed, read-only). */
function StatefulPanel({ clusterId, detail }: { clusterId: string; detail: ResourceDetail }) {
  const s = detail.stateful;
  if (!s) return null;
  const namespace = detail.summary.namespace ?? "default";
  const [text, warn] = SERVICE_STATE[s.service.state];
  const whenDeleted = s.retention?.whenDeleted ?? "Retain";
  const whenScaled = s.retention?.whenScaled ?? "Retain";
  const pending = s.claims.filter((c) => c.phase !== "Bound");
  return (
    <section aria-label="Identity and storage" className="space-y-3 rounded-md border border-border/60 p-3">
      <p className="font-medium">Identity and storage</p>
      <p className={warn ? "text-amber-300" : "text-muted-foreground"}>
        Governing Service {s.service.name ? (s.service.state === "missing" || s.service.state === "unavailable" ? <span className="font-mono text-xs">{s.service.name}</span> : <Link className="font-mono text-xs underline" href={workloadHref(clusterId, "Service", { namespace, name: s.service.name })!}>{s.service.name}</Link>) : null} {text}
      </p>
      <p className="text-muted-foreground">Pod management {s.pod_management}; update strategy {s.update_strategy}{s.update_strategy === "OnDelete" ? ": template changes replace a Pod only when you delete it, and Restart does not replace Pods" : ""}.</p>
      {s.templates.length ? (
        <>
          <ul className="space-y-1">
            {s.templates.map((t) => (
              <li key={t.name} className={t.class_state === "missing" || t.class_state === "no_default" ? "text-amber-300" : ""}>
                <span className="font-mono text-xs">{t.name}</span>: {t.request ?? "?"} {t.access_modes.join(", ")} · {t.storage_class ?? (t.default_classes.length ? `default (${t.default_classes.join(", ")})` : "no class named")} · {CLASS_STATE[t.class_state]}
              </li>
            ))}
          </ul>
          {detail.coverage?.sources.claims?.state === "unavailable" ? <p className="text-amber-300">Claims could not be read; see coverage above.</p> : (
            <Table>
              <TableHeader><TableRow><TableHead>Claim</TableHead><TableHead>Ordinal</TableHead><TableHead>Phase</TableHead><TableHead>Capacity</TableHead><TableHead>Class</TableHead></TableRow></TableHeader>
              <TableBody>
                {s.claims.map((c) => (
                  <TableRow key={c.name}>
                    <TableCell className="font-mono text-xs">{c.name}</TableCell>
                    <TableCell>{c.ordinal}{c.beyond_replicas ? " (no current Pod)" : ""}</TableCell>
                    <TableCell><StatusPill tone={c.phase === "Bound" ? "success" : "warning"}>{c.phase ?? "unknown"}</StatusPill></TableCell>
                    <TableCell className="text-xs">{c.capacity ?? "—"}</TableCell>
                    <TableCell className="text-xs">{c.storage_class ?? "—"}</TableCell>
                  </TableRow>
                ))}
                {!s.claims.length && <TableRow><TableCell colSpan={5} className="text-muted-foreground">No claims created yet. They appear when each Pod is first scheduled.</TableCell></TableRow>}
              </TableBody>
            </Table>
          )}
          {pending.length > 0 && <p className="text-amber-300">{pending.length} claim(s) are not Bound. Pods using them stay Pending: check the StorageClass, its provisioner and its binding mode (WaitForFirstConsumer binds only once a Pod is scheduled).</p>}
          <p className="text-muted-foreground">
            Data: each claim stays attached to its ordinal across Pod restarts and recreation. On scale-down, removed ordinals&apos; claims are {whenScaled === "Delete" ? "deleted" : "retained and reused if the ordinal returns"}; when the StatefulSet is deleted, claims are {whenDeleted === "Delete" ? "deleted" : "retained"}{s.retention ? "" : " (no retention policy reported; Kubernetes retains them)"}.
            A deleted claim&apos;s volume follows its StorageClass reclaim policy. Restarting or recreating Pods does not back up or restore data.
          </p>
        </>
      ) : <p className="text-muted-foreground">No volume claim templates: this StatefulSet has no per-Pod persistent storage of its own.</p>}
    </section>
  );
}

const seconds = (from?: string, to?: string) => (from && to ? Math.max(0, Math.round((Date.parse(to) - Date.parse(from)) / 1000)) : null);

/** Observed Job outcome and run settings; API acceptance is never presented as success. */
function JobPanel({ detail }: { detail: ResourceDetail }) {
  const outcome = detail.outcome;
  if (!outcome) return null;
  const spec = (detail.object.spec ?? {}) as { completions?: number; parallelism?: number; backoffLimit?: number; activeDeadlineSeconds?: number; ttlSecondsAfterFinished?: number; completionMode?: string };
  const status = (detail.object.status ?? {}) as { active?: number; succeeded?: number; failed?: number; startTime?: string; completionTime?: string };
  const duration = seconds(status.startTime, status.completionTime);
  return (
    <section aria-label="Job outcome" className="space-y-2 rounded-md border border-border/60 p-3">
      <p className="flex items-center gap-2 font-medium">Outcome <JobOutcomeBadge outcome={outcome} /></p>
      <p className={outcome.state === "failed" ? "text-red-300" : "text-muted-foreground"}>{outcome.message}</p>
      <dl className="grid grid-cols-[12rem_1fr] gap-x-3 gap-y-1 text-xs">
        <dt className="text-muted-foreground">Pods active / succeeded / failed</dt><dd>{status.active ?? 0} / {status.succeeded ?? 0} / {status.failed ?? 0}</dd>
        <dt className="text-muted-foreground">Completions needed</dt><dd>{spec.completions ?? 1}{spec.completionMode === "Indexed" ? " (indexed)" : ""}, parallelism {spec.parallelism ?? 1}</dd>
        <dt className="text-muted-foreground">Retries used</dt><dd>{status.failed ?? 0} of {spec.backoffLimit ?? 6}</dd>
        <dt className="text-muted-foreground">Active deadline</dt><dd>{spec.activeDeadlineSeconds ? `${spec.activeDeadlineSeconds} s` : "none"}</dd>
        <dt className="text-muted-foreground">Started / finished</dt><dd>{status.startTime ? formatDateTime(status.startTime) : "not started"} / {status.completionTime ? `${formatDateTime(status.completionTime)}${duration !== null ? ` (${duration} s)` : ""}` : "—"}</dd>
        <dt className="text-muted-foreground">Automatic cleanup</dt><dd>{spec.ttlSecondsAfterFinished !== undefined ? `Deleted with its Pods and logs ${spec.ttlSecondsAfterFinished} s after finishing` : "Kept until deleted (or pruned by its CronJob's history limit)"}</dd>
      </dl>
      {outcome.state === "pending" && <p className="text-xs text-muted-foreground">The Job controller has not recorded a start yet. This is normal for a few seconds; if it persists, check Events for quota, admission or scheduling problems.</p>}
    </section>
  );
}

/** CronJob schedule state; suspension never stops Jobs that are already running. */
function CronJobPanel({ detail }: { detail: ResourceDetail }) {
  const spec = (detail.object.spec ?? {}) as { schedule?: string; timeZone?: string; suspend?: boolean; concurrencyPolicy?: string; startingDeadlineSeconds?: number; successfulJobsHistoryLimit?: number; failedJobsHistoryLimit?: number };
  const status = (detail.object.status ?? {}) as { active?: { name?: string }[]; lastScheduleTime?: string; lastSuccessfulTime?: string };
  const active = (status.active ?? []).map((a) => a.name).filter(Boolean);
  return (
    <section aria-label="Schedule" className="space-y-2 rounded-md border border-border/60 p-3">
      <p className="font-medium">Schedule {spec.suspend && <StatusPill tone="warning">suspended</StatusPill>}</p>
      <dl className="grid grid-cols-[12rem_1fr] gap-x-3 gap-y-1 text-xs">
        <dt className="text-muted-foreground">Schedule</dt><dd className="font-mono">{spec.schedule} {spec.timeZone ? `(${spec.timeZone})` : "(controller time zone)"}</dd>
        <dt className="text-muted-foreground">Concurrency</dt><dd>{spec.concurrencyPolicy ?? "Allow"}{spec.startingDeadlineSeconds !== undefined ? `; runs missed by more than ${spec.startingDeadlineSeconds} s are skipped` : ""}</dd>
        <dt className="text-muted-foreground">Last scheduled / last success</dt><dd>{status.lastScheduleTime ? formatDateTime(status.lastScheduleTime) : "never"} / {status.lastSuccessfulTime ? formatDateTime(status.lastSuccessfulTime) : "never"}</dd>
        <dt className="text-muted-foreground">Running now</dt><dd>{active.length ? active.join(", ") : "none"}</dd>
        <dt className="text-muted-foreground">History kept</dt><dd>{spec.successfulJobsHistoryLimit ?? 3} successful, {spec.failedJobsHistoryLimit ?? 1} failed run(s); older Jobs and their Pods are deleted</dd>
      </dl>
      <p className="text-xs text-muted-foreground">{spec.suspend ? "Suspended: no new runs start until resumed." : "Runs start on schedule."} Suspending never stops a Job that is already running. Edits change future runs only. This is a Kubernetes CronJob, not a platform workflow schedule.</p>
    </section>
  );
}

const SELECTION_TONE: Record<ServiceExposure["selection"]["state"], string> = { ready: "", not_ready: "text-amber-300", none: "text-amber-300", manual: "text-muted-foreground", unknown: "text-muted-foreground", not_applicable: "text-muted-foreground" };
const ADDRESS_TONE: Record<ServiceExposure["address"]["state"], "success" | "warning" | "danger" | "neutral" | "info"> = { assigned: "success", pending: "info", failed: "danger", no_controller: "warning", headless: "neutral", external_name: "neutral" };
const ENDPOINT_TONE: Record<ServiceExposure["endpoints"]["state"], "success" | "warning" | "danger" | "neutral"> = { ready: "success", not_ready: "warning", none: "danger", unknown: "neutral", not_applicable: "neutral" };

/** Observed Service reachability: selected Pods, endpoints and addresses, never inferred from apply. */
function ServicePanel({ clusterId, detail, exposure: e }: { clusterId: string; detail: ResourceDetail; exposure: ServiceExposure }) {
  const namespace = detail.summary.namespace ?? "default";
  const missing = e.selection.missing_target_ports ?? [];
  return (
    <section aria-label="Endpoints and addresses" className="space-y-3 rounded-md border border-border/60 p-3">
      <p className="font-medium">Endpoints and addresses</p>
      <p className="flex flex-wrap items-center gap-2"><span className="text-muted-foreground">Address</span> <StatusPill tone={ADDRESS_TONE[e.address.state]}>{e.address.state.replace("_", " ")}</StatusPill> <span className={e.address.state === "no_controller" || e.address.state === "failed" ? "text-amber-300" : ""}>{e.address.message}</span></p>
      {e.address.load_balancer_class && <p className="text-xs text-muted-foreground">Load balancer class {e.address.load_balancer_class}: only the controller for that class assigns an address.</p>}
      <p className="flex flex-wrap items-center gap-2"><span className="text-muted-foreground">Endpoints</span> <StatusPill tone={ENDPOINT_TONE[e.endpoints.state]}>{e.endpoints.state.replace("_", " ")}</StatusPill> {e.endpoints.message}{e.endpoints.addresses?.length ? <span className="font-mono text-xs">({e.endpoints.addresses.join(", ")})</span> : null}</p>
      {(e.endpoints.not_ready || e.endpoints.terminating) ? <p className="text-xs text-muted-foreground">{e.endpoints.not_ready ?? 0} not ready, {e.endpoints.terminating ?? 0} terminating.</p> : null}
      <div>
        <p className={SELECTION_TONE[e.selection.state]}>Selected Pods: {e.selection.message}</p>
        {e.selection.pods && e.selection.pods.length > 0 && (
          <ul className="mt-1 flex flex-wrap gap-2 text-xs">
            {e.selection.pods.map((p) => <li key={p.name}><Link className="font-mono underline" href={workloadHref(clusterId, "Pod", { namespace, name: p.name, uid: p.uid })!}>{p.name}</Link> <StatusPill tone={p.ready ? "success" : "warning"}>{p.ready ? "ready" : p.phase ?? "not ready"}</StatusPill></li>)}
          </ul>
        )}
      </div>
      {missing.length > 0 && <p className="text-amber-300">Target port name(s) {missing.join(", ")} are not declared by any selected Pod&apos;s containers, so those ports get no endpoints. Use a number or a declared port name.</p>}
      <p className="text-xs text-muted-foreground">Observed from the Service, its EndpointSlices and its events. DNS resolution, network policies and routing from outside the cluster are not tested here.</p>
    </section>
  );
}

/** Services selecting a workload's Pods, with a prefilled create link when there are none. */
function WorkloadServices({ clusterId, detail, canWrite }: { clusterId: string; detail: ResourceDetail; canWrite: boolean }) {
  const namespace = detail.summary.namespace ?? "default";
  const spec = (detail.object.spec ?? {}) as { selector?: { matchLabels?: Record<string, string> }; template?: { spec?: { containers?: { ports?: { name?: string; containerPort?: number; protocol?: string }[] }[] } } };
  const selector = Object.entries(spec.selector?.matchLabels ?? {}).map(([k, v]) => `${k}=${v}`).join(",");
  const ports = (spec.template?.spec?.containers ?? []).flatMap((c) => c.ports ?? []).filter((p) => p.containerPort && p.protocol !== "SCTP")
    .map((p) => `${p.name || `p${p.containerPort}`}:${p.containerPort}:${p.name || p.containerPort}/${p.protocol || "TCP"}`).join(";");
  const href = `/networking/services/new?${new URLSearchParams({ cluster: clusterId, namespace, name: detail.summary.name ?? "", selector, ports, from: `${detail.kind}/${detail.summary.name}` })}`;
  if (detail.coverage?.sources.services?.state === "unavailable") return <p className="text-sm text-muted-foreground">Services could not be read; see coverage above.</p>;
  return (
    <section aria-label="Services" className="space-y-1 text-sm">
      <p className="font-medium">Services selecting these Pods</p>
      {detail.services!.length ? (
        <ul className="flex flex-wrap gap-3">
          {detail.services!.map((s) => <li key={s.name}><Link className="font-mono text-xs underline" href={workloadHref(clusterId, "Service", { namespace, name: s.name, uid: s.uid })!}>{s.name}</Link> <span className="text-xs text-muted-foreground">{s.headless ? "headless" : s.type}</span></li>)}
        </ul>
      ) : <p className="text-muted-foreground">No Service in {namespace} selects these Pods, so they have no stable in-cluster name or address.</p>}
      {canWrite && selector && <Button asChild size="sm" variant="outline"><Link href={href}>Create a Service for these Pods</Link></Button>}
    </section>
  );
}

function Overview({ detail }: { detail: ResourceDetail }) {
  const skip = new Set(["name", "namespace", "labels", "rollout", "problem", "owners"]);
  const entries = Object.entries(detail.summary).filter(([k, v]) => !skip.has(k) && v !== null && v !== undefined && !(typeof v === "object" && !Array.isArray(v)));
  return (
    <div className="space-y-4 text-sm">
      {detail.rollout && (
        <p className="flex items-center gap-2"><RolloutBadge rollout={detail.rollout} /> {detail.rollout.message}</p>
      )}
      <dl className="grid grid-cols-[10rem_1fr] gap-x-3 gap-y-1">
        {entries.map(([k, v]) => (
          <div key={k} className="contents">
            <dt className="text-muted-foreground">{k.replaceAll("_", " ")}</dt>
            <dd className="font-mono text-xs leading-5">{k === "created" ? formatDateTime(String(v)) : Array.isArray(v) ? v.join(", ") || "—" : String(v)}</dd>
          </div>
        ))}
      </dl>
      <div className="flex flex-wrap gap-1">
        {Object.entries(detail.summary.labels as Record<string, string>).map(([k, v]) => <span key={k} className="rounded bg-muted px-1.5 font-mono text-[11px]">{k}={v}</span>)}
      </div>
    </div>
  );
}

function ScaleDialog({ open, onOpenChange, clusterId, kind, detail, onAccepted }: { open: boolean; onOpenChange: (o: boolean) => void; clusterId: string; kind: ResourceKind; detail: ResourceDetail; onAccepted: (record: ActionRecord) => void }) {
  const scale = useScale(clusterId, kind, resourceIdentity(detail));
  const current = Number((detail.summary.replicas ?? detail.summary.desired ?? 1) as number);
  const [value, setValue] = useState(String(current));
  const n = Number(value);
  const valid = Number.isInteger(n) && n >= 0 && n <= 1000;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-sm">
        <DialogHeader>
          <DialogTitle>Scale {detail.summary.name}</DialogTitle>
          <DialogDescription>Currently {current} replica(s).{kind === "statefulsets" ? " Scaling down removes the highest ordinals first; their claims follow the StatefulSet's scale-down retention policy (retained by default)." : ""}</DialogDescription>
        </DialogHeader>
        <Input type="number" min={0} max={1000} value={value} onChange={(e) => setValue(e.target.value)} aria-label="Replicas" />
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button
            disabled={!valid || n === current || scale.isPending}
            onClick={() => scale.mutate({ namespace: detail.summary.namespace ?? "default", name: detail.summary.name, replicas: n }, {
              onSuccess: (r) => { onAccepted({ label: `Scale to ${n}`, generation: r.generation }); onOpenChange(false); },
              onError: (e) => toast.error("Scale failed", { description: errorText(e) }),
            })}
          >
            Scale to {valid ? n : "…"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function ScalingPolicyDialog({ open, onOpenChange, clusterId, detail }: { open: boolean; onOpenChange: (o: boolean) => void; clusterId: string; detail: ResourceDetail }) {
  const policy = detail.scaling_policy as { spec?: { minReplicas?: number; maxReplicas?: number; metrics?: { resource?: { name?: string; target?: { averageUtilization?: number } } }[]; behavior?: { scaleDown?: { stabilizationWindowSeconds?: number } } } } | null | undefined;
  const [minimum, setMinimum] = useState(String(policy?.spec?.minReplicas ?? 1));
  const [maximum, setMaximum] = useState(String(policy?.spec?.maxReplicas ?? 5));
  const [target, setTarget] = useState(String(policy?.spec?.metrics?.[0]?.resource?.target?.averageUtilization ?? 70));
  const [metric, setMetric] = useState<"cpu" | "memory">(policy?.spec?.metrics?.[0]?.resource?.name === "memory" ? "memory" : "cpu");
  const [stabilization, setStabilization] = useState(String(policy?.spec?.behavior?.scaleDown?.stabilizationWindowSeconds ?? 300));
  const set = useSetScalingPolicy(clusterId, resourceIdentity(detail), objectIdentity(detail.scaling_policy));
  const remove = useDeleteScalingPolicy(clusterId, resourceIdentity(detail), objectIdentity(detail.scaling_policy));
  const [confirmRemoval, setConfirmRemoval] = useState(false);
  const nMin = Number(minimum), nMax = Number(maximum), nTarget = Number(target), nStabilization = Number(stabilization);
  const valid = Number.isInteger(nMin) && Number.isInteger(nMax) && Number.isInteger(nTarget) && Number.isInteger(nStabilization) && nMin >= 1 && nMax >= nMin && nMax <= 1000 && nTarget >= 1 && nTarget <= 100 && nStabilization >= 0 && nStabilization <= 3600;
  const identity = { namespace: detail.summary.namespace ?? "default", name: detail.summary.name };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader><DialogTitle>{policy ? "Update scaling policy" : "Add scaling policy"}</DialogTitle><DialogDescription>Automatically scale this Deployment from CPU or memory utilization. Resource requests must be set on its containers.</DialogDescription></DialogHeader>
        <div className="grid grid-cols-2 gap-3">
          <label className="space-y-1 text-sm">Minimum replicas<Input type="number" min={1} max={1000} value={minimum} onChange={(e) => setMinimum(e.target.value)} /></label>
          <label className="space-y-1 text-sm">Maximum replicas<Input type="number" min={1} max={1000} value={maximum} onChange={(e) => setMaximum(e.target.value)} /></label>
          <label className="space-y-1 text-sm">Metric<Select value={metric} onValueChange={(v) => setMetric(v as "cpu" | "memory")}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="cpu">CPU</SelectItem><SelectItem value="memory">Memory</SelectItem></SelectContent></Select></label>
          <label className="space-y-1 text-sm">Target utilization (%)<Input type="number" min={1} max={100} value={target} onChange={(e) => setTarget(e.target.value)} /></label>
          <label className="col-span-2 space-y-1 text-sm">Scale-down stabilization (seconds)<Input type="number" min={0} max={3600} value={stabilization} onChange={(e) => setStabilization(e.target.value)} /></label>
        </div>
        <DialogFooter className="sm:justify-between">
          {policy ? <Button variant="destructive" disabled={remove.isPending} onClick={() => setConfirmRemoval(true)}>Remove policy</Button> : <span />}
          <div className="flex gap-2"><Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button><Button disabled={!valid || set.isPending} onClick={() => set.mutate({ ...identity, minimum: nMin, maximum: nMax, metric, target_utilization: nTarget, scale_down_stabilization_seconds: nStabilization }, { onSuccess: () => { toast.success("Scaling policy saved"); onOpenChange(false); }, onError: (e) => toast.error("Could not save policy", { description: e.message }) })}>Save policy</Button></div>
        </DialogFooter>
        <ConfirmDialog open={confirmRemoval} onOpenChange={setConfirmRemoval} title={`Remove scaling policy for ${identity.name}?`} description={<p>Delete the observed autoscaling policy. The Deployment keeps its current replicas until another actor changes them.</p>} confirmText={identity.name} confirmLabel="Remove policy" pending={remove.isPending} onConfirm={() => remove.mutate(identity, { onSuccess: () => { setConfirmRemoval(false); toast.success("Scaling policy removed"); onOpenChange(false); }, onError: (e) => toast.error("Could not remove policy", { description: e.message }) })} />
      </DialogContent>
    </Dialog>
  );
}

interface DetailProps {
  clusterId: string;
  kind: ResourceKind;
  target: ResourceTarget | null;
  onClose: () => void;
  onTabChange?: (tab: string) => void;
}

export function ResourceDetailDialog(props: DetailProps) {
  return <ResourceDetailBody key={`${props.clusterId}:${props.kind}:${props.target?.namespace}:${props.target?.name}:${props.target?.uid ?? ""}`} {...props} />;
}

function ResourceDetailBody({ clusterId, kind, target, onClose, onTabChange }: DetailProps) {
  const canWrite = useCan("clusters.write");
  const canExec = useCan("terminal.exec");
  const config = KIND_CONFIG[kind];
  const detail = useResource(clusterId, kind, target?.namespace ?? null, target?.name ?? null);
  const [scaling, setScaling] = useState(false);
  const [policyDialog, setPolicyDialog] = useState(false);
  const [restarting, setRestarting] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [pinnedUid, setPinnedUid] = useState(target?.uid);
  const [localTab, setLocalTab] = useState(kind === "pods" ? "logs" : "overview");
  const [ownerAck, setOwnerAck] = useState(false);
  const [formNotice, setFormNotice] = useState<string | null>(null);
  const [runNotice, setRunNotice] = useState<TriggerResult | null>(null);
  const [runToken, setRunToken] = useState<string | null>(null);
  const [suspending, setSuspending] = useState(false);
  const [action, setAction] = useState<ActionRecord | null>(null);
  const actualUid = (detail.data?.object.metadata as { uid?: unknown } | undefined)?.uid;
  if (!pinnedUid && detail.isFetchedAfterMount && !detail.isError && typeof actualUid === "string") setPinnedUid(actualUid);
  const replaced = Boolean(detail.data && (typeof actualUid !== "string" || !sameResource(pinnedUid, actualUid)));
  // Cached reads are useful for lists, but must be verified before opening controls.
  const d = detail.isError || replaced || !detail.isFetchedAfterMount ? undefined : detail.data;
  const expected = resourceIdentity(d);
  const restart = useRestart(clusterId, kind, expected);
  const remove = useDeleteResource(clusterId, kind, expected);
  const trigger = useCronJobTrigger(clusterId, expected);
  const suspend = useCronJobSuspend(clusterId, expected);
  const isPod = kind === "pods";
  const onDelete = (d?.object.spec as { updateStrategy?: { type?: string } } | undefined)?.updateStrategy?.type === "OnDelete";
  const containers = containerRows(d?.container_states, [...(d?.containers ?? []), ...(d?.init_containers ?? [])]);
  const autoscaled = Boolean(d?.autoscalers?.length) || d?.coverage?.sources.scaling_policy?.state === "unavailable";
  const foreignScaler = Boolean(d?.autoscalers?.some((a) => !a.managed_by_platform));
  // Controller-owned Pods/ReplicaSets: direct mutations need an explicit acknowledgement
  // (a browser intent prompt; the server's identity/RBAC/admission checks still apply).
  const owner = d && (kind === "pods" || kind === "replicasets") ? controllerOwner(d.object) : null;
  const ownerGate = Boolean(canWrite && owner && !ownerAck);
  const scaleBlock = ownerGate ? "Acknowledge the owner notice first" : autoscaled ? "An autoscaler manages replicas (or autoscalers could not be read)" : undefined;
  const formKind = canWrite && !config.inspectOnly ? FORM_KIND[kind] : undefined;
  const serviceForm = canWrite && !config.inspectOnly && kind === "services";
  const configForm = canWrite && !config.inspectOnly && (kind === "configmaps" || kind === "secrets");
  const base = d && (formKind || serviceForm || configForm) ? editBase(d.yaml) : null;
  const gateNotice = owner && <p role="status" className="text-sm text-amber-300">Acknowledge the {owner.kind}/{owner.name} ownership notice above before changing this object directly.</p>;
  const availableTabs = ["overview", "yaml", ...(!config.inspectOnly ? ["events"] : []),
    ...(isPod ? ["logs", ...(canExec ? ["terminal"] : [])] : []),
    ...(d?.pods ? ["pods"] : []), ...(d?.history ? ["history"] : []), ...(d?.jobs ? ["jobs"] : []),
    ...(["configmaps", "secrets"].includes(kind) ? ["data"] : []), ...(formKind || serviceForm || configForm ? ["form"] : [])];
  const requestedTab = target?.tab ?? localTab;
  const tab = availableTabs.includes(requestedTab) ? requestedTab : "overview";

  return (
    <Dialog open={target !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-5xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">{config.singular} <span className="font-mono">{target?.name}</span></DialogTitle>
          <DialogDescription>{config.scope === "cluster" ? "Cluster-scoped object · periodically refreshed API reads" : `Namespace ${target?.namespace} · periodically refreshed API reads`}</DialogDescription>
        </DialogHeader>
        {!detail.isFetchedAfterMount && !detail.isError && <Skeleton className="h-80" />}
        {replaced && !detail.isError && <div role="alert"><p>{REPLACED_RESOURCE}</p><Button variant="outline" size="sm" onClick={onClose}>Close obsolete target</Button></div>}
        {detail.isError && <LiveError error={detail.error} clusterId={clusterId} onRetry={() => detail.refetch()} />}
        {d && target && (
          <>
            <InventoryNotice coverage={d.coverage} label="resource details" refreshing={detail.isFetching} onRefresh={() => detail.refetch()} />
            {!!d.summary.owners?.length && <div className="text-sm">Owners: {d.summary.owners.map((owner) => {
              const href = workloadHref(clusterId, owner.kind, { namespace: target.namespace, name: owner.name, uid: owner.uid });
              return <span className="mr-3" key={`${owner.kind}/${owner.uid ?? owner.name}`}>{href ? <Link className="underline" href={href}>{owner.kind}/{owner.name}</Link> : `${owner.kind}/${owner.name} (no dedicated view)`}</span>;
            })}<p className="text-xs text-muted-foreground">Controller-managed changes may be reconciled by the owner.</p>
              {canWrite && owner && <label className="mt-1 flex items-start gap-2 text-xs"><input type="checkbox" checked={ownerAck} onChange={(e) => setOwnerAck(e.target.checked)} /> <span>I understand {owner.kind}/{owner.name} manages this {config.singular.toLowerCase()}: ordinary changes belong on the owner, and direct scale, edit or delete can be reverted, replaced or superseded by it.</span></label>}
            </div>}
            <div className="flex flex-wrap gap-2">
              {canWrite && d.capabilities.scale && <Button size="sm" variant="outline" disabled={Boolean(scaleBlock)} title={scaleBlock} onClick={() => setScaling(true)}><Scaling /> Scale</Button>}
              {canWrite && kind === "deployments" && (!d.coverage?.sources.scaling_policy || d.coverage.sources.scaling_policy.state === "complete") && <Button size="sm" variant="outline" disabled={foreignScaler} title={foreignScaler ? "Another autoscaler already targets this Deployment" : undefined} onClick={() => setPolicyDialog(true)}><Scaling /> {d.scaling_policy ? "Scaling policy" : "Autoscale"}</Button>}
              {canWrite && d.capabilities.restart && <Button size="sm" variant="outline" onClick={() => setRestarting(true)}><RotateCw /> Restart</Button>}
              {canWrite && kind === "cronjobs" && (
                <>
                  <Button size="sm" variant="outline" disabled={trigger.isPending} onClick={() => setRunToken((t) => t ?? newRunToken())}><Zap /> Run now</Button>
                  <Button size="sm" variant="outline" disabled={suspend.isPending} onClick={() => setSuspending(true)}>
                    {d.summary.suspend ? <><Play /> Resume</> : <><Pause /> Suspend</>}
                  </Button>
                </>
              )}
              {canWrite && d.capabilities.delete && <Button size="sm" variant="outline" className="ml-auto" disabled={ownerGate} title={ownerGate ? "Acknowledge the owner notice first" : undefined} onClick={() => setDeleting(true)}><Trash2 className="text-red-400" /> Delete</Button>}
            </div>
            {action && <ActionNotice record={action} detail={d} onDismiss={() => setAction(null)} />}
            {d.capabilities.scale && <AutoscalerNotice detail={d} />}
            {runNotice && kind === "cronjobs" && (
              <p role="status" className="rounded border border-emerald-500/30 bg-emerald-500/5 p-2 text-sm">
                Created Job{" "}
                <Link className="font-mono underline" href={workloadHref(clusterId, "Job", { namespace: runNotice.namespace ?? target.namespace, name: runNotice.job, uid: runNotice.uid ?? undefined })!}>{runNotice.job}</Link>
                {runNotice.owner ? `, owned by ${runNotice.owner.kind}/${runNotice.owner.name}` : ""}{runNotice.repeated ? " (this retry found the Job the first request already created; no second run was started)" : ""}. That is not a successful run: follow its outcome there or in the Jobs tab.
              </p>
            )}
            <Tabs value={tab} onValueChange={(tab) => { setLocalTab(tab); onTabChange?.(tab); }}>
              <TabsList className="flex-wrap">
                <TabsTrigger value="overview">Overview</TabsTrigger>
                {isPod && <TabsTrigger value="logs">Logs</TabsTrigger>}
                {canExec && isPod && <TabsTrigger value="terminal">Terminal</TabsTrigger>}
                {d.pods && <TabsTrigger value="pods">Pods ({d.pods.length})</TabsTrigger>}
                {d.history && <TabsTrigger value="history">History</TabsTrigger>}
                {d.jobs && <TabsTrigger value="jobs">Jobs ({d.jobs.length})</TabsTrigger>}
                {(kind === "configmaps" || kind === "secrets") && <TabsTrigger value="data">Data</TabsTrigger>}
                {(formKind || serviceForm || configForm) && <TabsTrigger value="form">Edit form</TabsTrigger>}
                <TabsTrigger value="yaml">YAML</TabsTrigger>
                {!config.inspectOnly && <TabsTrigger value="events">Events ({d.events.length})</TabsTrigger>}
              </TabsList>
              <TabsContent value="overview" className="space-y-5 pt-4">
                {config.inspectOnly && <SecurityResourceOverview detail={d} />}
                <Overview detail={d} />
                {kind === "statefulsets" && <StatefulPanel clusterId={clusterId} detail={d} />}
                {kind === "jobs" && <JobPanel detail={d} />}
                {kind === "cronjobs" && <CronJobPanel detail={d} />}
                {kind === "services" && d.exposure && <ServicePanel clusterId={clusterId} detail={d} exposure={d.exposure} />}
                {d.services && <WorkloadServices clusterId={clusterId} detail={d} canWrite={canWrite} />}
              </TabsContent>
              {isPod && <TabsContent value="logs" className="pt-4"><PodLogs clusterId={clusterId} namespace={target.namespace} pod={target.name} uid={expected?.uid} containers={containers} /></TabsContent>}
              {canExec && isPod && <TabsContent value="terminal" className="pt-4"><PodTerminal clusterId={clusterId} namespace={target.namespace} pod={target.name} uid={expected?.uid} containers={containers} /></TabsContent>}
              {d.pods && <TabsContent value="pods" className="pt-4">{d.coverage?.sources.pods?.state === "unavailable" ? <p>Related Pods could not be read; see coverage above.</p> : <PodsTable detail={d} clusterId={clusterId} />}</TabsContent>}
              {d.history && <TabsContent value="history" className="pt-4">{d.coverage?.sources.history?.state === "unavailable" ? <p>History could not be read; see coverage above.</p> : <History clusterId={clusterId} detail={d} onAccepted={setAction} />}</TabsContent>}
              {d.jobs && (
                <TabsContent value="jobs" className="pt-4">
                  <ul className="space-y-1 text-sm">
                    {d.jobs.map((j) => <li key={j.name} className="flex gap-2"><Link className="font-mono text-xs underline" href={workloadHref(clusterId, "Job", { namespace: j.namespace ?? target.namespace, name: j.name, uid: j.uid })!}>{j.name}</Link>{j.outcome ? <><JobOutcomeBadge outcome={j.outcome as JobOutcome} /><span className="text-xs text-muted-foreground">{(j.outcome as JobOutcome).message}</span></> : <StatusPill tone={j.status === "Complete" ? "success" : j.status === "Failed" ? "danger" : "info"}>{String(j.status)}</StatusPill>}<span className="text-muted-foreground">{formatAge(j.created)}</span></li>)}
                    {!d.jobs.length && <li className="text-muted-foreground">{d.coverage?.sources.jobs?.state === "unavailable" ? "Jobs could not be read; see coverage above." : "No Jobs returned."}</li>}
                  </ul>
                </TabsContent>
              )}
              {(kind === "configmaps" || kind === "secrets") && <TabsContent value="data" className="pt-4"><DataView clusterId={clusterId} detail={d} /></TabsContent>}
              <TabsContent value="yaml" className="pt-4">
                {config.inspectOnly || ownerGate ? (
                  <>{ownerGate && gateNotice}
                  <pre className="max-h-[420px] overflow-auto rounded-lg border bg-muted/40 p-3 text-xs" tabIndex={0} aria-label="Resource YAML">{d.yaml}</pre></>
                ) : (
                  <YamlApplyPanel key={`${target.namespace}/${target.name}`} clusterId={clusterId} initial={d.yaml} defaultNamespace={config.scope === "cluster" ? "default" : target.namespace} allowNamespace={false} allowFiles={false} expectedTarget={resourceIdentity(d)} height="420px" />
                )}
              </TabsContent>
              {formKind && (
                <TabsContent value="form" className="space-y-3 pt-4">
                  {formNotice && <p role="status" className="rounded border border-emerald-500/30 bg-emerald-500/5 p-2 text-sm">{formNotice}</p>}
                  {ownerGate ? gateNotice : base ? (
                    <WorkloadForm key={`${expected?.uid}:${expected?.resource_version}`} clusterId={clusterId} kind={formKind} compact edit={{ base, expectedTarget: expected }}
                      onApplied={(response) => response.ok && setFormNotice("Kubernetes accepted the reviewed change; the form reloads from the new object version. Rollout and readiness are observed on the Overview, Pods and Events tabs.")} />
                  ) : <p role="alert" className="text-sm text-red-300">The current object could not be read into the form; use the YAML tab.</p>}
                </TabsContent>
              )}
              {serviceForm && (
                <TabsContent value="form" className="space-y-3 pt-4">
                  {formNotice && <p role="status" className="rounded border border-emerald-500/30 bg-emerald-500/5 p-2 text-sm">{formNotice}</p>}
                  {base ? (
                    <ServiceForm key={`${expected?.uid}:${expected?.resource_version}`} clusterId={clusterId} compact edit={{ base, expectedTarget: expected }}
                      onApplied={(response) => response.ok && setFormNotice("Kubernetes accepted the reviewed change; the form reloads from the new object version. Selected Pods, endpoints and addresses are observed on the Overview tab.")} />
                  ) : <p role="alert" className="text-sm text-red-300">The current object could not be read into the form; use the YAML tab.</p>}
                </TabsContent>
              )}
              {configForm && (
                <TabsContent value="form" className="space-y-3 pt-4">
                  {formNotice && <p role="status" className="rounded border border-emerald-500/30 bg-emerald-500/5 p-2 text-sm">{formNotice}</p>}
                  {base ? (kind === "secrets"
                    ? <SecretForm key={`${expected?.uid}:${expected?.resource_version}`} clusterId={clusterId} compact edit={{ base, expectedTarget: expected }}
                        onApplied={(response) => response.ok && setFormNotice("Kubernetes accepted the reviewed Secret; the form reloads from the new object version. Pods that read it as environment variables see new values only after they restart.")} />
                    : <ConfigMapForm key={`${expected?.uid}:${expected?.resource_version}`} clusterId={clusterId} compact edit={{ base, expectedTarget: expected }}
                        onApplied={(response) => response.ok && setFormNotice("Kubernetes accepted the reviewed ConfigMap; the form reloads from the new object version. Pods that read it as environment variables see new values only after they restart.")} />
                  ) : <p role="alert" className="text-sm text-red-300">The current object could not be read into the form; use the YAML tab.</p>}
                </TabsContent>
              )}
              {!config.inspectOnly && <TabsContent value="events" className="pt-4"><Events detail={d} /></TabsContent>}
            </Tabs>
            {canWrite && d.capabilities.scale && scaling && <ScaleDialog open={scaling} onOpenChange={setScaling} clusterId={clusterId} kind={kind} detail={d} onAccepted={setAction} />}
            {canWrite && kind === "deployments" && policyDialog && <ScalingPolicyDialog open={policyDialog} onOpenChange={setPolicyDialog} clusterId={clusterId} detail={d} />}
            <ConfirmDialog
              open={canWrite && restarting}
              onOpenChange={setRestarting}
              destructive={false}
              title={`Restart ${target.name}?`}
              description={<p>{onDelete
                ? "This records a restart in the Pod template, but the update strategy is OnDelete: no Pod is replaced until you delete it."
                : `Pods are replaced gradually according to the update strategy (like kubectl rollout restart)${kind === "statefulsets" ? ", one ordinal at a time; each Pod keeps its claims and data" : ""}.`}
                {kind === "statefulsets" && " Restarting does not back up or restore data."}</p>}
              confirmLabel="Restart"
              pending={restart.isPending}
              onConfirm={() => restart.mutate(target, { onSuccess: (r) => { setAction({ label: "Restart", generation: r.generation }); setRestarting(false); }, onError: (e) => { setRestarting(false); toast.error("Restart failed", { description: errorText(e) }); } })}
            />
            {kind === "cronjobs" && (
              <>
                <ConfirmDialog
                  open={canWrite && runToken !== null}
                  onOpenChange={(open) => !open && setRunToken(null)}
                  destructive={false}
                  title={`Run ${target.name} now?`}
                  description={<p>Creates one Job from the CronJob&apos;s current template, outside its schedule; it counts as a running Job for the schedule&apos;s concurrency policy. If the result is uncertain, confirming again reuses this run and never starts a second Job.</p>}
                  confirmLabel={trigger.isError ? "Retry this run" : "Run now"}
                  pending={trigger.isPending}
                  onConfirm={() => runToken && trigger.mutate({ ...target, runToken }, {
                    onSuccess: (r) => { setRunNotice(r); setRunToken(null); toast.success(r.repeated ? `Job ${r.job} already existed for this run` : `Created Job ${r.job}`, { description: "Its outcome is observed separately in the Jobs tab." }); },
                    onError: (e) => toast.error("Could not start the run", { description: errorText(e) }),
                  })}
                />
                <ConfirmDialog
                  open={canWrite && suspending}
                  onOpenChange={setSuspending}
                  destructive={false}
                  title={d.summary.suspend ? `Resume ${target.name}?` : `Suspend ${target.name}?`}
                  description={<p>{d.summary.suspend ? "Future runs follow the schedule again. Missed runs start only if they are within the starting deadline." : "No new runs start until you resume it. Jobs that are already running continue; suspending never stops them."}</p>}
                  confirmLabel={d.summary.suspend ? "Resume" : "Suspend"}
                  pending={suspend.isPending}
                  onConfirm={() => suspend.mutate({ ...target, suspend: !d.summary.suspend }, {
                    onSuccess: (r) => {
                      setSuspending(false);
                      if (r.suspend) toast.success("Suspended: no new runs will start", { description: r.active_jobs?.length ? `${r.active_jobs.length} running Job(s) continue: ${r.active_jobs.join(", ")}` : "No Job is running now." });
                      else toast.success("Resumed: future runs follow the schedule");
                    },
                    onError: (e) => toast.error(d.summary.suspend ? "Could not resume" : "Could not suspend", { description: errorText(e) }),
                  })}
                />
              </>
            )}
            <ConfirmDialog
              open={canWrite && deleting}
              onOpenChange={setDeleting}
              title={`Delete ${config.singular.toLowerCase()} ${target.name}?`}
              description={<p>
                {config.scope === "cluster" ? "This cluster-scoped object will be deleted." : `The object is deleted from namespace ${target.namespace}.`}{" "}
                {kind === "statefulsets" ? `Its Pods are deleted. Claims from volume claim templates are ${d.stateful?.retention?.whenDeleted === "Delete" ? "deleted with it, and their volumes follow the StorageClass reclaim policy" : "retained with their data and reused if a StatefulSet with the same name returns"}. Deleting is not a backup.`
                  : kind === "daemonsets" ? "Its Pods on every node are deleted."
                  : kind === "jobs" ? `Its Pods and their logs are deleted${controllerOwner(d.object) ? `; ${controllerOwner(d.object)!.kind}/${controllerOwner(d.object)!.name} and its other runs are not affected` : ""}. Other Jobs are untouched. Deleting a running Job stops its work.`
                  : kind === "cronjobs" ? "Jobs it created and their Pods are garbage-collected, including any running now. Jobs it does not own are untouched."
                  : kind === "pods" ? (owner ? `${owner.kind}/${owner.name} will normally create a replacement Pod.` : "This Pod has no controller; nothing recreates it.") : kind === "replicasets" && owner ? `${owner.kind}/${owner.name} may recreate or replace it; its Pods are garbage-collected.` : kind === "persistentvolumeclaims" ? "The backing volume may be deleted depending on its reclaim policy; verify the PersistentVolume and StorageClass first." : kind === "persistentvolumes" ? "The backing storage behavior follows its reclaim policy; verify it before deleting." : "Dependent objects are garbage-collected."}
              </p>}
              confirmText={target.name}
              confirmLabel="Delete"
              pending={remove.isPending}
              onConfirm={() => remove.mutate(target, { onSuccess: () => { toast.success(`Deleted ${target.name}`); setDeleting(false); onClose(); }, onError: (e) => toast.error("Delete failed", { description: errorText(e) }) })}
            />
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

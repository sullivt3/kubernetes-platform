"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { useCan } from "@/components/providers/auth";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api/client";
import { formatBytes, formatDateTime } from "@/lib/format";

import { BackupSchedules } from "./backup-schedules";

type Backup = { id: string; cluster_name: string; namespace: string; data_at: string; bytes: number; components: Record<string, { files: number; bytes: number }> };
type GrafanaSettings = { cpu_request_millicores: number; cpu_limit_millicores: number; memory_request_mib: number; memory_limit_mib: number; readiness_timeout_seconds: number };
type Diagnostic = { sampled_at: string; components: Record<string, { ready: boolean; restarts: number; states: string[] }>; probe_failures: Record<string, number>; metrics_available: boolean; grafana_metrics?: { working_set_bytes: number | null; pressure_full_avg60_percent: Record<string, number | null> } };
const recommendedGrafana: GrafanaSettings = { cpu_request_millicores: 500, cpu_limit_millicores: 2000, memory_request_mib: 512, memory_limit_mib: 1024, readiness_timeout_seconds: 5 };
type Form = { grafana_settings: GrafanaSettings | null; action: "backup" | "restore" | "retention" | "resume" | "verify"; namespace: string; prometheus: string; loki: string; grafana: string; alloy: string; backup_id: string | null; restore_review_id: string | null; node: string; storage_class: string; off_host_confirmed: boolean; allow_stale_backup: boolean; offline_grafana: boolean; rpo_hours: number; rto_minutes: number; retention_days: number };
type Review = { id: string; name: string; notice: string; [key: string]: unknown };
const initial: Form = { grafana_settings: null, action: "backup", namespace: "kplatform-monitoring", prometheus: "prometheus", loki: "loki", grafana: "grafana", alloy: "alloy", backup_id: null, restore_review_id: null, node: "", storage_class: "", off_host_confirmed: false, allow_stale_backup: false, offline_grafana: true, rpo_hours: 24, rto_minutes: 30, retention_days: 30 };

function Controls({ clusterId }: { clusterId: string }) {
  const base = `/clusters/${clusterId}/observability-recovery`;
  const catalog = useQuery({ queryKey: ["observability-recovery", clusterId], queryFn: () => api.get<{ backups: Backup[]; retained_restores: { id: string; namespace: string; backup_id: string; operation_id: string; status: string; phase: string | null; diagnostics: Diagnostic | null; verification: { operation_id: string; rpo_target_met: boolean; rto_target_met: boolean } | null }[]; interrupted: { id: string; namespace: string }[]; restore_configured: boolean; recipient: string }>(base), refetchInterval: 15000, retry: false });
  const [form, setForm] = useState<Form | null>(null);
  const [review, setReview] = useState<Review | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [operation, setOperation] = useState<string | null>(null);
  const change = (patch: Partial<Form>) => { setForm((old) => old ? { ...old, ...patch } : null); setReview(null); setConfirm(false); };
  const perform = async (fn: () => Promise<void>) => { setBusy(true); try { await fn(); } catch (error) { toast.error(error instanceof Error ? error.message : "Recovery request failed"); } finally { setBusy(false); } };
  return <section className="space-y-4 rounded-lg border p-4">
    <h2 className="font-semibold">Observability recovery</h2>
    <p className="text-sm text-muted-foreground">Encrypted cold backups of Prometheus, Loki, Grafana and Alloy, including all four persistent volumes and configuration. Backups pause collection. Restore uses a new namespace and fresh volumes on a replacement node. Current monitoring connections stay in place.</p>
    <BackupSchedules clusterId={clusterId} />
    {catalog.isError && <p role="alert" className="text-sm">{catalog.error instanceof Error ? catalog.error.message : "Recovery catalog unavailable."}</p>}
    {catalog.data && <>
      <div className="flex flex-wrap gap-2"><Button variant="outline" onClick={() => { setForm({ ...initial }); setReview(null); }}>Back up monitoring</Button><Button variant="outline" onClick={() => { setForm({ ...initial, action: "retention" }); setReview(null); }}>Review retention</Button></div>
      <p className="text-sm text-muted-foreground">Archives use the configured off-host filesystem repository. Store the recovery identity separately. Retention is explicit and protects the two newest recovery points per source namespace.</p>
      {catalog.data.interrupted.map((item) => <p key={item.id}>Interrupted backup in {item.namespace}. <Button variant="outline" onClick={() => { setForm({ ...initial, action: "resume", namespace: item.namespace, backup_id: item.id }); setReview(null); }}>Review source resume</Button></p>)}
      {catalog.data.retained_restores.map((item) => <article key={item.id} className="rounded border p-3"><p>Restore: {item.namespace} · Operation: {item.status}{item.phase && ` · ${item.phase.replaceAll("_", " ")}`}</p><Link className="text-sm underline" href={`/operations/${item.operation_id}`}>View operation</Link>{item.diagnostics && <RecoveryDiagnostics value={item.diagnostics} />}{item.verification && <p className="text-sm">Data verified · RPO {item.verification.rpo_target_met ? "met" : "missed"} · RTO {item.verification.rto_target_met ? "met" : "missed"} · <Link className="underline" href={`/operations/${item.verification.operation_id}`}>Verification results</Link></p>}<Button variant="outline" onClick={() => { setForm({ ...initial, action: "verify", namespace: item.namespace, backup_id: item.backup_id, restore_review_id: item.id }); setReview(null); }}>Verify retained restore</Button></article>)}
      {catalog.data.backups.map((backup) => <article key={backup.id} className="flex flex-wrap items-center justify-between gap-2 rounded border p-3"><div><p>{backup.cluster_name} / {backup.namespace}</p><p className="text-sm text-muted-foreground">{formatDateTime(backup.data_at)} · {formatBytes(backup.bytes)} encrypted · {Object.keys(backup.components).join(", ")}</p></div><Button variant="outline" disabled={!catalog.data.restore_configured} onClick={() => { setForm({ ...initial, action: "restore", namespace: "monitoring-recovered", backup_id: backup.id }); setReview(null); }}>Restore to this cluster</Button></article>)}
    </>}
    {form && <form className="space-y-3 rounded border p-3" onSubmit={(event) => { event.preventDefault(); void perform(async () => { setReview(await api.post<Review>(base + "/review", form)); }); }}>
      <h3 className="font-medium">Review {form.action}</h3>
      <div className="grid gap-3 md:grid-cols-2">
        {form.action !== "retention" && <label>Namespace<Input required value={form.namespace} onChange={(e) => change({ namespace: e.target.value })} /></label>}
        {form.action === "backup" && (["prometheus", "loki", "grafana", "alloy"] as const).map((key) => <label key={key}>{key} Deployment<Input required value={form[key]} onChange={(e) => change({ [key]: e.target.value })} /></label>)}
        {form.action === "restore" && <><label>Replacement node name<Input required value={form.node} onChange={(e) => change({ node: e.target.value })} /></label><label>StorageClass<Input required value={form.storage_class} onChange={(e) => change({ storage_class: e.target.value })} /></label></>}
        <label>RPO target (hours)<Input type="number" min={1} max={720} value={form.rpo_hours} onChange={(e) => change({ rpo_hours: +e.target.value })} /></label>
        <label>RTO target (minutes)<Input type="number" min={1} max={1440} value={form.rto_minutes} onChange={(e) => change({ rto_minutes: +e.target.value })} /></label>
        <label>Retention age (days)<Input type="number" min={1} max={3650} value={form.retention_days} onChange={(e) => change({ retention_days: +e.target.value })} /></label>
      </div>
      {form.action === "backup" && <label className="block"><input type="checkbox" required checked={form.off_host_confirmed} onChange={(e) => change({ off_host_confirmed: e.target.checked })} /> I verified the management worker and repository are outside the source host and storage failure domain.</label>}
      {form.action === "restore" && <label className="block"><input type="checkbox" checked={form.offline_grafana} onChange={(e) => change({ offline_grafana: e.target.checked })} /> Offline Grafana restore: use recovered plugins and bundled signing keys; disable plugin downloads and update checks.</label>}
      {form.action === "restore" && <fieldset className="space-y-3 rounded border p-3">
        <legend>Grafana recovery settings</legend>
        <label className="block"><input type="checkbox" checked={!!form.grafana_settings} onChange={(e) => change({ grafana_settings: e.target.checked ? { ...recommendedGrafana } : null })} /> Override archived Grafana sizing and readiness timeout</label>
        <p className="text-sm text-muted-foreground">Off preserves archived settings. The suggested values passed the local recovery drill; verify replacement capacity for your workload. The review shows archived and effective values before approval. SQLite mode and image stay unchanged.</p>
        {form.grafana_settings && <div className="grid gap-3 md:grid-cols-2">{([
          ["cpu_request_millicores", "CPU request (millicores)", 100, 16000],
          ["cpu_limit_millicores", "CPU limit (millicores)", 100, 32000],
          ["memory_request_mib", "Memory request (MiB)", 128, 32768],
          ["memory_limit_mib", "Memory limit (MiB)", 512, 65536],
          ["readiness_timeout_seconds", "Readiness timeout (seconds)", 1, 15],
        ] as const).map(([key, label, min, max]) => <label key={key}>{label}<Input type="number" required min={min} max={max} step={1} value={form.grafana_settings![key]} onChange={(e) => change({ grafana_settings: { ...form.grafana_settings!, [key]: +e.target.value } })} /></label>)}</div>}
      </fieldset>}
      {form.action === "restore" && <label className="block"><input type="checkbox" checked={form.allow_stale_backup} onChange={(e) => change({ allow_stale_backup: e.target.checked })} /> Allow recovery from a point older than the RPO target.</label>}
      <div className="flex gap-2"><Button disabled={busy}>Prepare recovery review</Button><Button type="button" variant="outline" onClick={() => { setForm(null); setReview(null); }}>Cancel</Button></div>
      {review && <div className="space-y-2"><p>{review.notice}</p><pre className="max-h-80 overflow-auto whitespace-pre-wrap text-xs">{JSON.stringify(Object.fromEntries(Object.entries(review).filter(([key]) => !["id", "notice"].includes(key))), null, 2)}</pre><Button type="button" onClick={() => setConfirm(true)}>Approve {form.action}</Button></div>}
    </form>}
    {operation && <p><Link className="underline" href={`/operations/${operation}`}>View recovery operation</Link>. Confirm historical metrics, logs and dashboards before changing connections.</p>}
    <ConfirmDialog key={review?.id} open={confirm && !!review} onOpenChange={setConfirm} title="Approve observability recovery" description={review?.notice || "Confirm the reviewed recovery operation."} confirmText={review?.name} confirmLabel="Start reviewed operation" pending={busy} onConfirm={() => { if (review) void perform(async () => { const result = await api.post<{ id: string }>(base + `/reviews/${review.id}/approve`, { confirm: review.name }); setOperation(result.id); setForm(null); setReview(null); setConfirm(false); }); }} />
  </section>;
}

export function RecoveryControls({ clusterId }: { clusterId: string }) {
  return useCan("organization.manage") ? <Controls key={clusterId} clusterId={clusterId} /> : null;
}

function RecoveryDiagnostics({ value }: { value: Diagnostic }) {
  return <details className="my-2 rounded border p-2 text-sm"><summary>Recovery diagnostics</summary>
    <p className="text-muted-foreground">Sampled {formatDateTime(value.sampled_at)}</p>
    <ul>{Object.entries(value.components).map(([name, item]) => <li key={name}>{name}: {item.ready ? "Ready" : "Not ready"} · {item.restarts} restarts · {item.states.join(", ") || "No container state yet"}</li>)}</ul>
    {Object.keys(value.probe_failures).length > 0 && <p>Probe failures: {Object.entries(value.probe_failures).map(([kind, count]) => `${kind.replaceAll("_", " ")}: ${count}`).join(" · ")}</p>}
    {value.metrics_available && value.grafana_metrics ? <><p>Grafana working memory: {value.grafana_metrics.working_set_bytes == null ? "Unavailable" : formatBytes(value.grafana_metrics.working_set_bytes)}</p><p>Resource stall averages (60s): {Object.entries(value.grafana_metrics.pressure_full_avg60_percent).map(([kind, amount]) => `${kind}: ${amount == null ? "unavailable" : `${amount.toFixed(2)}%`}`).join(" · ")}</p></> : <p>Resource metrics unavailable with this cluster’s current access; readiness checks continue.</p>}
  </details>;
}

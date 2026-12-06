"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api/client";
import { formatDateTime } from "@/lib/format";

type Rule = { timezone: string; time: string; weekdays: number[] };
type Schedule = { id: string; namespace: string; revision: number; enabled: boolean; rule: Rule; next_run_at: string | null; last_operation_id: string | null; last_operation_status: string | null; last_completed_operation_id: string | null; last_completed_status: string | null; observation: { status?: string }; latest_backup_at: string | null; age_seconds: number | null; rpo_hours: number; freshness: "Fresh" | "Stale" | "Missing" };
type Review = { id: string; name: string; expires_at: string; notice: string; [key: string]: unknown };
type Form = { namespace: string; prometheus: string; loki: string; grafana: string; alloy: string; rpo_hours: number; rule: Rule; offHost: boolean; recurring: boolean };
const defaults: Form = { namespace: "kplatform-monitoring", prometheus: "prometheus", loki: "loki", grafana: "grafana", alloy: "alloy", rpo_hours: 24, rule: { timezone: "UTC", time: "03:00", weekdays: [1, 2, 3, 4, 5, 6, 7] }, offHost: false, recurring: false };

export function BackupSchedules({ clusterId }: { clusterId: string }) {
  const base = `/clusters/${clusterId}/observability-recovery`;
  const schedules = useQuery({ queryKey: ["observability-schedules", clusterId], queryFn: () => api.get<Schedule[]>(base + "/schedules"), refetchInterval: 15000, retry: false });
  const [form, setForm] = useState<Form | null>(null);
  const [review, setReview] = useState<{ value: Review; revision: number } | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const generation = useRef(0);
  const change = (patch: Partial<Form>) => { generation.current++; setForm((f) => f ? { ...f, ...patch } : null); setReview(null); setConfirm(false); };
  const perform = async (fn: () => Promise<void>) => { setBusy(true); try { await fn(); } catch (error) { toast.error(error instanceof Error ? error.message : "Backup schedule request failed"); } finally { setBusy(false); } };
  return <section className="space-y-3 rounded border p-3" aria-label="Scheduled monitoring backups">
    <h3 className="font-medium">Scheduled monitoring backups</h3>
    <p className="text-sm text-muted-foreground">Daily or selected weekdays in an explicit timezone. Every run pauses monitoring and exports the reviewed data and Secrets to the configured encrypted repository. Missed/busy occurrences are skipped. Failures pause future runs for review. Retention remains manual.</p>
    {schedules.isError && <p role="alert">{schedules.error instanceof Error ? schedules.error.message : "Backup schedules unavailable"}</p>}
    {schedules.data?.map((row) => <article key={row.id} className="space-y-1 rounded border p-3">
      <p className="font-medium">{row.namespace} · {row.enabled ? "Enabled" : "Paused"} · {row.observation.status}</p>
      <p className="text-sm">{row.rule.time} {row.rule.timezone} · weekdays {row.rule.weekdays.join(", ")} (1 = Monday) · next: {row.next_run_at ? formatDateTime(row.next_run_at) : "Not scheduled"}</p>
      <p className="text-sm" role={row.freshness === "Fresh" ? undefined : "status"}>Backup {row.freshness.toLowerCase()} · {row.age_seconds == null ? "No completed recovery point" : `${(row.age_seconds / 3600).toFixed(1)} hours old`} · RPO {row.rpo_hours}h{row.latest_backup_at && ` · ${formatDateTime(row.latest_backup_at)}`}</p>
      {row.last_operation_id && <p className="text-sm"><Link className="underline" href={`/operations/${row.last_operation_id}`}>Last run: {row.last_operation_status}</Link></p>}
      {row.last_completed_operation_id && row.last_completed_operation_id !== row.last_operation_id && <p className="text-sm"><Link className="underline" href={`/operations/${row.last_completed_operation_id}`}>Last completed run: {row.last_completed_status}</Link></p>}
      <div className="flex gap-2"><Button variant="outline" disabled={busy} onClick={() => { generation.current++; setForm({ ...defaults, namespace: row.namespace, rpo_hours: row.rpo_hours, rule: row.rule }); setReview(null); }}>Review / reapprove schedule</Button>
        {row.enabled && <Button variant="outline" disabled={busy} onClick={() => void perform(async () => { await api.post(base + `/schedules/${row.id}/pause`, { revision: row.revision }); await schedules.refetch(); })}>Pause schedule</Button>}</div>
    </article>)}
    <p className="text-sm text-muted-foreground">Failure, missing-backup and stale-backup alerts use enabled external notification destinations that include the backups source (or all sources). Configure the destination separately on Alerts; a paused destination does not send automatically.</p>
    <Button variant="outline" disabled={busy || !schedules.data} onClick={() => { generation.current++; setForm({ ...defaults }); setReview(null); }}>Create backup schedule</Button>
    {form && <form className="space-y-3 rounded border p-3" onSubmit={(event) => { event.preventDefault(); const requestGeneration = generation.current; const snapshot = form; const revision = schedules.data?.find((s) => s.namespace === snapshot.namespace)?.revision ?? 0; void perform(async () => { const value = await api.post<Review>(base + "/review", { action: "backup", namespace: snapshot.namespace, prometheus: snapshot.prometheus, loki: snapshot.loki, grafana: snapshot.grafana, alloy: snapshot.alloy, rpo_hours: snapshot.rpo_hours, off_host_confirmed: snapshot.offHost }); if (requestGeneration === generation.current) setReview({ value, revision }); }); }}>
      <h4 className="font-medium">Review recurring cold backup</h4>
      <div className="grid gap-3 md:grid-cols-2">
        <label>Backup namespace<Input required value={form.namespace} onChange={(e) => change({ namespace: e.target.value })} /></label>
        {(["prometheus", "loki", "grafana", "alloy"] as const).map((key) => <label key={key}>Scheduled {key} Deployment<Input required value={form[key]} onChange={(e) => change({ [key]: e.target.value })} /></label>)}
        <label>Backup timezone<Input required value={form.rule.timezone} placeholder="America/New_York" onChange={(e) => change({ rule: { ...form.rule, timezone: e.target.value } })} /></label>
        <label>Local backup time<Input type="time" required value={form.rule.time} onChange={(e) => change({ rule: { ...form.rule, time: e.target.value } })} /></label>
        <label>Scheduled RPO (hours)<Input type="number" required min={1} max={720} value={form.rpo_hours} onChange={(e) => change({ rpo_hours: +e.target.value })} /></label>
      </div>
      <fieldset className="flex flex-wrap gap-3"><legend>Backup weekdays</legend>{["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"].map((day, i) => <label key={day}><input type="checkbox" checked={form.rule.weekdays.includes(i + 1)} onChange={(e) => change({ rule: { ...form.rule, weekdays: e.target.checked ? [...form.rule.weekdays, i + 1].sort() : form.rule.weekdays.filter((n) => n !== i + 1) } })} /> {day}</label>)}</fieldset>
      <label className="block"><input type="checkbox" required checked={form.offHost} onChange={(e) => change({ offHost: e.target.checked })} /> The worker and encrypted repository are outside the source host/storage failure domain.</label>
      <label className="block"><input type="checkbox" required checked={form.recurring} onChange={(e) => change({ recurring: e.target.checked })} /> I authorize recurring monitoring pauses and export of metrics, logs, Grafana database/admin Secret, Alloy state and reviewed configuration/RBAC to the configured repository.</label>
      <p className="text-sm text-muted-foreground">Spring clock gaps are skipped; the first occurrence is used when clocks repeat. Allow enough RPO margin for backup duration, missed runs and DST. Pausing stops queued/future runs; an already started cold backup finishes source resumption. Resume requires a fresh review.</p>
      <div className="flex gap-2"><Button disabled={busy || !form.offHost || !form.recurring || !form.rule.weekdays.length}>Prepare schedule review</Button><Button type="button" variant="outline" onClick={() => { generation.current++; setForm(null); setReview(null); }}>Cancel schedule</Button></div>
      {review && <div className="space-y-2"><p>Recurring schedule: {form.rule.time} {form.rule.timezone}, weekdays {form.rule.weekdays.join(", ")}.</p><p>{review.value.notice}</p><pre className="max-h-64 overflow-auto whitespace-pre-wrap text-xs">{JSON.stringify(review.value, null, 2)}</pre><Button type="button" disabled={busy} onClick={() => setConfirm(true)}>Approve recurring backups</Button></div>}
    </form>}
    <ConfirmDialog key={review?.value.id} open={confirm && !!review} onOpenChange={setConfirm} title="Approve recurring monitoring backups" description="Authorize repeated cold backups and sensitive data export to the reviewed encrypted repository. Type the namespace to confirm." confirmText={review?.value.name} confirmLabel="Enable reviewed schedule" pending={busy} onConfirm={() => { if (review && form) void perform(async () => { await api.post(base + "/schedules", { review_id: review.value.id, revision: review.revision, rule: form.rule, confirm: review.value.name, acknowledge_recurring_backups: form.recurring }); generation.current++; setForm(null); setReview(null); setConfirm(false); await schedules.refetch(); }); }} />
  </section>;
}

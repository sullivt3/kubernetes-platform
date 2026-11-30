"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { ErrorState } from "@/components/common/page";
import { SearchableChoice } from "@/components/common/searchable-choice";
import { useCan } from "@/components/providers/auth";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api/client";

type Rule = { timezone: string; time: string; weekdays: number[] };
type Schedule = { id: string; revision: number; enabled: boolean; generation: number; rule: Rule; next_run_at: string | null; last_operation_id: string | null; last_operation_status: string | null; observation: { status?: string; reason?: string } };
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const ZONES = ["UTC", ...Intl.supportedValuesOf("timeZone")].map((value) => ({ value, label: value }));

function ScheduleForm({ path, name, schedule, reviewId, consumed }: { path: string; name: string; schedule: Schedule | null; reviewId: string | null; consumed: () => void }) {
  const [rule, setRule] = useState<Rule>(schedule?.rule ?? { timezone: "UTC", time: "09:00", weekdays: [1, 2, 3, 4, 5, 6, 7] });
  const [acknowledged, setAcknowledged] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const epoch = useRef(0); useEffect(() => () => { epoch.current += 1; }, []);
  const save = async () => {
    const current = epoch.current; setBusy(true); setError(null);
    try {
      await api.post(path, { review_id: reviewId, revision: schedule?.revision ?? 0, rule, confirm: name, acknowledge_recurring_mutations: acknowledged });
      if (epoch.current === current) { setConfirm(false); consumed(); }
    } catch (e) { if (epoch.current === current) setError(e); }
    finally { if (epoch.current === current) setBusy(false); }
  };
  const change = (next: Rule) => { setRule(next); setAcknowledged(false); setConfirm(false); };
  return <div className="space-y-3">
    <div className="grid gap-3 sm:grid-cols-2"><div className="space-y-1"><label htmlFor="workflow-schedule-time" className="text-sm">Local run time</label><Input id="workflow-schedule-time" type="time" value={rule.time} disabled={busy} onChange={(e) => change({ ...rule, time: e.target.value })} /></div><SearchableChoice label="Schedule timezone" value={rule.timezone} options={ZONES} change={(timezone) => { if (!busy) change({ ...rule, timezone }); }} /></div>
    <fieldset disabled={busy} className="space-y-2"><legend className="text-sm">Run on these days</legend><div className="flex flex-wrap gap-3">{DAYS.map((day, index) => <label key={day} className="flex items-center gap-1 text-sm"><input type="checkbox" checked={rule.weekdays.includes(index + 1)} onChange={(e) => change({ ...rule, weekdays: e.target.checked ? [...rule.weekdays, index + 1].sort() : rule.weekdays.filter((d) => d !== index + 1) })} />{day}</label>)}</div></fieldset>
    <p className="text-sm text-muted-foreground">Daily or weekly in the selected timezone. Missing spring clock times are skipped; repeated autumn times run once. Missed occurrences beyond two minutes and busy-cluster slots are skipped. Runs never overlap on this cluster.</p>
    <label className="flex items-start gap-2 text-sm"><input type="checkbox" checked={acknowledged} disabled={busy || !reviewId} onChange={(e) => setAcknowledged(e.target.checked)} />I authorize recurring actions for this reviewed workflow generation, frozen inputs and target identities. Each run may change current target content within these actions after a fresh dry run. Authority continues until paused, replaced or invalidated.</label>
    {!reviewId && <p className="text-sm">Review the workflow run with the desired inputs above before approving or resuming a schedule.</p>}
    <Button disabled={busy || !reviewId || !acknowledged || !rule.time || !rule.weekdays.length} onClick={() => setConfirm(true)}>{schedule?.enabled ? "Review schedule replacement" : "Review recurring schedule"}</Button>
    {error !== null && <ErrorState error={error} />}
    <ConfirmDialog key={`${reviewId}:${rule.time}:${rule.timezone}:${rule.weekdays.join()}`} open={confirm && !!reviewId} onOpenChange={setConfirm} title="Approve recurring workflow" confirmText={name} confirmLabel="Enable recurring schedule" pending={busy} onConfirm={() => void save()} description={<><p>Run at {rule.time} ({rule.timezone}) on {rule.weekdays.map((d) => DAYS[d - 1]).join(", ")}. This grants ongoing mutation authority for the reviewed inputs and target identities.</p><p>Current administrator permissions and the workflow generation are rechecked before actions. Pausing or replacing stops further scheduled actions; changes already accepted remain. Resuming requires a new review and approval.</p></>} />
  </div>;
}

export function WorkflowSchedule({ path, name, reviewId, consumed }: { path: string; name: string; reviewId: string | null; consumed: () => void }) {
  const manage = useCan("organization.manage"); const write = useCan("clusters.write");
  const state = useQuery({ queryKey: ["custom-workflow-schedule", path], queryFn: () => api.get<Schedule | null>(path), refetchInterval: 5000 });
  const [busy, setBusy] = useState(false); const [error, setError] = useState<unknown>(null);
  const epoch = useRef(0); useEffect(() => () => { epoch.current += 1; }, []);
  const pause = async () => { const current = epoch.current; setBusy(true); setError(null); try { await api.post(path + "/pause", { revision: state.data?.revision }); if (current === epoch.current) await state.refetch(); } catch (e) { if (current === epoch.current) setError(e); } finally { if (current === epoch.current) setBusy(false); } };
  const approved = () => { consumed(); void state.refetch(); };
  return <section aria-label="Workflow schedule" className="space-y-3 rounded border p-3"><h3 className="font-medium">Recurring schedule</h3>
    {state.isPending && <p className="text-sm">Loading schedule…</p>}{state.isError && <ErrorState error={state.error} onRetry={() => void state.refetch()} />}
    {state.isSuccess && <><p className="text-sm">{state.data ? `${state.data.enabled ? "Enabled" : "Paused"} · generation ${state.data.generation} · ${state.data.rule.time} ${state.data.rule.timezone} · ${state.data.rule.weekdays.map((d) => DAYS[d - 1]).join(", ")}` : "No recurring schedule."}</p>{state.data?.next_run_at && <p className="text-sm">Next run: {new Date(state.data.next_run_at).toLocaleString()} (your local time)</p>}{state.data?.observation.status && <p className="text-sm">{state.data.observation.status}{state.data.observation.reason ? ` · ${state.data.observation.reason}` : ""}</p>}{state.data?.last_operation_id && <p className="text-sm"><Link className="underline" href={`/operations/${state.data.last_operation_id}`}>Last scheduled operation</Link> · {state.data.last_operation_status}</p>}{manage && state.data?.enabled && <Button variant="outline" disabled={busy} onClick={() => void pause()}>Pause schedule</Button>}{manage && write && <ScheduleForm key={state.data?.revision ?? 0} path={path} name={name} schedule={state.data} reviewId={reviewId} consumed={approved} />}</>}
    {error !== null && <ErrorState error={error} />}
  </section>;
}

"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ErrorState } from "@/components/common/page";
import { SearchableChoice } from "@/components/common/searchable-choice";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api/client";
import { useClusterNamespaces } from "@/lib/api/kube";
import type { DraftInputs } from "./inputs";

type Source = { schedule_suspended: boolean; concurrency_policy: string; successful_history_limit: number; failed_history_limit: number; parallelism: number; completions: number | null; backoff_limit: number; active_deadline_seconds: number | null; ttl_seconds_after_finished: number | null };

export const JOB_TEMPLATE = `variables:
  namespace:
    type: string
    default: default
    max_length: 63
  target:
    type: string
    label: CronJob name
    required: true
    min_length: 1
  timeout:
    type: integer
    label: Job completion timeout
    default: 120
    minimum: 1
    maximum: 600
steps:
  - id: smoke
    action: resource.run_job
    kind: CronJob
    namespace: "\${{ inputs.namespace }}"
    name: "\${{ inputs.target }}"
    timeout_seconds: "\${{ inputs.timeout }}"
`;

export function JobRunSource({ base, draft, disabled, change }: { base: string; draft: DraftInputs; disabled: boolean; change: (draft: DraftInputs) => void }) {
  const namespace = draft.namespace ?? ""; const name = draft.target ?? "";
  return <section aria-label="CronJob execution source" className="space-y-3 rounded border p-3"><h3 className="font-medium">Choose an existing CronJob template</h3><SourceLookup key={`${namespace}/${name}`} base={base} namespace={namespace} name={name} disabled={disabled} draft={draft} change={(values) => { if (!disabled) change(values); }} /></section>;
}

function SourceLookup({ base, namespace, name, disabled, draft, change }: { base: string; namespace: string; name: string; disabled: boolean; draft: DraftInputs; change: (draft: DraftInputs) => void }) {
  const cluster = base.split("/")[2]; const namespaces = useClusterNamespaces(cluster);
  const sources = useQuery({ queryKey: ["workflow-cronjobs", base, namespace], queryFn: () => api.get<{ items: { name: string }[]; truncated: boolean }>(`/clusters/${cluster}/resources/cronjobs`, { namespace }), enabled: !!namespace });
  const [data, setData] = useState<Source | null>(null); const [busy, setBusy] = useState(false); const [error, setError] = useState<unknown>(null);
  const epoch = useRef(0); useEffect(() => () => { epoch.current += 1; }, []);
  const load = async () => { const current = epoch.current; setBusy(true); setData(null); setError(null); try { const result = await api.post<Source>(base + "/cronjob-template", { namespace, name }); if (current === epoch.current) setData(result); } catch (e) { if (current === epoch.current) setError(e); } finally { if (current === epoch.current) setBusy(false); } };
  return <><div className="grid gap-3 sm:grid-cols-2"><SearchableChoice label="Job namespace" value={namespace} options={namespaces.data?.map((n) => ({ value: n.name, label: n.name })) ?? []} change={(value) => change({ ...draft, namespace: value, target: "" })} /><SearchableChoice label="Source CronJob" value={name} options={sources.data?.items.map((s) => ({ value: s.name, label: s.name })) ?? []} change={(value) => change({ ...draft, target: value })} /></div>
    {(namespaces.isError || sources.isError) && <ErrorState error={namespaces.error ?? sources.error} />}{sources.data?.truncated && <p className="text-sm">The CronJob list is truncated. Enter its name in Run inputs if needed.</p>}
    <Button variant="outline" disabled={disabled || busy || !namespace || !name} onClick={() => void load()}>Load CronJob template summary</Button>
    {data && <div className="space-y-1 text-sm"><p>Schedule {data.schedule_suspended ? "suspended" : "enabled"} · concurrency policy {data.concurrency_policy}. This manual run does not change the schedule.</p><p>Parallelism: {data.parallelism} · completions: {data.completions ?? "controller default / work queue"} · Job retry limit: {data.backoff_limit}</p><p>Active deadline: {data.active_deadline_seconds === null ? "not set" : `${data.active_deadline_seconds}s`} · finished-Job TTL: {data.ttl_seconds_after_finished === null ? "not set" : `${data.ttl_seconds_after_finished}s`}</p><p>Finished-Job history limits: {data.successful_history_limit} successful · {data.failed_history_limit} failed. History or TTL cleanup can remove a Job before its result is observed.</p></div>}
    <p className="text-sm text-muted-foreground">Review the selected template in <Link className="underline" href="/workloads/cronjobs" target="_blank" rel="noopener noreferrer">CronJobs</Link> before approval. This action runs its existing commands using its service account, resources, pull settings and Job retry policy. Commands and environment values are withheld here.</p>
    <p className="text-sm text-muted-foreground">Review reserves one Job name per step. Retry resumes that Job; an absent Job after an attempted create requires a fresh review. Completion is reported from the Job controller. Cancellation stops monitoring and leaves accepted Jobs running. Job/Pod retries can repeat application side effects. Forbid/Replace refuse existing active Jobs; this action never replaces them. Coordinate with the independent CronJob scheduler.</p>
    {error !== null && <ErrorState error={error} />}
  </>;
}

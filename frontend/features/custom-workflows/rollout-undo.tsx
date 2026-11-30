"use client";

import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ErrorState } from "@/components/common/page";
import { SearchableChoice } from "@/components/common/searchable-choice";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api/client";
import { useClusterNamespaces } from "@/lib/api/kube";
import type { DraftInputs } from "./inputs";

type History = { current_revision: number | null; paused: boolean; revisions: { revision: number; replicaset: string; rollback_available: boolean }[] };

export const UNDO_TEMPLATE = `variables:
  namespace:
    type: string
    default: default
    max_length: 63
  target:
    type: string
    label: Deployment name
    required: true
    min_length: 1
  revision:
    type: integer
    label: Revision to restore
    required: true
    minimum: 1
    maximum: 1000000000
  timeout:
    type: integer
    label: Rollback readiness timeout
    default: 120
    minimum: 1
    maximum: 600
steps:
  - id: undo
    action: resource.rollout_undo
    kind: Deployment
    namespace: "\${{ inputs.namespace }}"
    name: "\${{ inputs.target }}"
    revision: "\${{ inputs.revision }}"
    timeout_seconds: "\${{ inputs.timeout }}"
`;

export function RolloutUndoHistory({ base, draft, disabled, change }: { base: string; draft: DraftInputs; disabled: boolean; change: (draft: DraftInputs) => void }) {
  const cluster = base.split("/")[2];
  const namespace = draft.namespace ?? ""; const name = draft.target ?? "";
  return <section className="space-y-3 rounded border p-3" aria-label="Deployment rollback history"><h3 className="font-medium">Choose a retained Deployment revision</h3><HistoryLookup key={`${namespace}/${name}`} base={base} cluster={cluster} namespace={namespace} name={name} draft={draft} disabled={disabled} change={(values) => { if (!disabled) change(values); }} /></section>;
}

function HistoryLookup({ base, cluster, namespace, name, draft, disabled, change }: { base: string; cluster: string; namespace: string; name: string; draft: DraftInputs; disabled: boolean; change: (draft: DraftInputs) => void }) {
  const namespaces = useClusterNamespaces(cluster);
  const deployments = useQuery({ queryKey: ["workflow-undo-deployments", base, namespace], queryFn: () => api.get<{ items: { name: string }[]; truncated: boolean }>(`/clusters/${cluster}/resources/deployments`, { namespace }), enabled: !!namespace });
  const [history, setHistory] = useState<History | null>(null); const [error, setError] = useState<unknown>(null); const [busy, setBusy] = useState(false);
  const epoch = useRef(0); useEffect(() => () => { epoch.current += 1; }, []);
  const load = async () => { const current = epoch.current; setBusy(true); setError(null); setHistory(null); try { const result = await api.post<History>(base + "/deployment-history", { namespace, name }); if (current === epoch.current) setHistory(result); } catch (e) { if (current === epoch.current) setError(e); } finally { if (current === epoch.current) setBusy(false); } };
  const choices = history?.revisions.filter((r) => r.rollback_available) ?? [];
  return <><div className="grid gap-3 sm:grid-cols-2"><SearchableChoice label="Rollback namespace" value={namespace} options={namespaces.data?.map((n) => ({ value: n.name, label: n.name })) ?? []} change={(value) => change({ ...draft, namespace: value, target: "", revision: "" })} /><SearchableChoice label="Rollback Deployment" value={name} options={deployments.data?.items.map((d) => ({ value: d.name, label: d.name })) ?? []} change={(value) => change({ ...draft, target: value, revision: "" })} /></div>
    {(namespaces.isError || deployments.isError) && <ErrorState error={namespaces.error ?? deployments.error} />}{deployments.data?.truncated && <p className="text-sm">The Deployment list is truncated. You can enter the target name in Run inputs.</p>}
    <Button variant="outline" disabled={disabled || busy || !namespace || !name} onClick={() => void load()}>Load Deployment revisions</Button>
    {history && <><p className="text-sm">Current revision: {history.current_revision ?? "not yet recorded"}{history.paused ? " · Deployment is paused; resume it before rollback." : ""}</p><SearchableChoice label="Revision to restore" value={draft.revision ?? ""} options={choices.map((r) => ({ value: String(r.revision), label: `Revision ${r.revision} · ${r.replicaset}` }))} change={(value) => change({ ...draft, revision: value })} />{choices.length === 0 && <p className="text-sm">No distinct retained older revision is currently eligible.</p>}</>}
    <p className="text-sm text-muted-foreground">Rollback restores the selected pod template while preserving replica count and other Deployment settings. It requires a fresh dry run and typed confirmation, then verifies rollout readiness. A rollback creates a new revision; it does not rewind history. Pod templates and their values are withheld from this history lookup.</p>
    {error !== null && <ErrorState error={error} />}
  </>;
}

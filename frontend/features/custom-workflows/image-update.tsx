"use client";

import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ErrorState } from "@/components/common/page";
import { SearchableChoice } from "@/components/common/searchable-choice";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api/client";
import { useClusterNamespaces } from "@/lib/api/kube";
import type { DraftInputs } from "./inputs";

type Containers = { paused: boolean; containers: { name: string; current_image: string | null }[] };

export const IMAGE_TEMPLATE = `variables:
  namespace:
    type: string
    default: default
    max_length: 63
  target:
    type: string
    label: Deployment name
    required: true
    min_length: 1
  container:
    type: string
    label: Container name
    required: true
    min_length: 1
    max_length: 63
  image:
    type: string
    label: New container image
    required: true
    min_length: 1
    max_length: 253
  timeout:
    type: integer
    label: Image rollout timeout
    default: 120
    minimum: 1
    maximum: 600
steps:
  - id: update
    action: resource.set_image
    kind: Deployment
    namespace: "\${{ inputs.namespace }}"
    name: "\${{ inputs.target }}"
    container: "\${{ inputs.container }}"
    image: "\${{ inputs.image }}"
    timeout_seconds: "\${{ inputs.timeout }}"
`;

export function ImageUpdateTarget({ base, draft, disabled, change }: { base: string; draft: DraftInputs; disabled: boolean; change: (draft: DraftInputs) => void }) {
  const namespace = draft.namespace ?? ""; const name = draft.target ?? "";
  return <section aria-label="Deployment image target" className="space-y-3 rounded border p-3"><h3 className="font-medium">Choose the Deployment container</h3><ContainerLookup key={`${namespace}/${name}`} base={base} namespace={namespace} name={name} draft={draft} disabled={disabled} change={(values) => { if (!disabled) change(values); }} /></section>;
}

function ContainerLookup({ base, namespace, name, draft, disabled, change }: { base: string; namespace: string; name: string; draft: DraftInputs; disabled: boolean; change: (draft: DraftInputs) => void }) {
  const cluster = base.split("/")[2]; const namespaces = useClusterNamespaces(cluster);
  const deployments = useQuery({ queryKey: ["workflow-image-deployments", base, namespace], queryFn: () => api.get<{ items: { name: string }[]; truncated: boolean }>(`/clusters/${cluster}/resources/deployments`, { namespace }), enabled: !!namespace });
  const [data, setData] = useState<Containers | null>(null); const [busy, setBusy] = useState(false); const [error, setError] = useState<unknown>(null);
  const epoch = useRef(0); useEffect(() => () => { epoch.current += 1; }, []);
  const load = async () => { const current = epoch.current; setBusy(true); setData(null); setError(null); try { const result = await api.post<Containers>(base + "/deployment-containers", { namespace, name }); if (current === epoch.current) setData(result); } catch (e) { if (current === epoch.current) setError(e); } finally { if (current === epoch.current) setBusy(false); } };
  const selected = data?.containers.find((c) => c.name === draft.container);
  return <><div className="grid gap-3 sm:grid-cols-2"><SearchableChoice label="Image update namespace" value={namespace} options={namespaces.data?.map((n) => ({ value: n.name, label: n.name })) ?? []} change={(value) => change({ ...draft, namespace: value, target: "", container: "", image: "" })} /><SearchableChoice label="Image update Deployment" value={name} options={deployments.data?.items.map((d) => ({ value: d.name, label: d.name })) ?? []} change={(value) => change({ ...draft, target: value, container: "", image: "" })} /></div>
    {(namespaces.isError || deployments.isError) && <ErrorState error={namespaces.error ?? deployments.error} />}{deployments.data?.truncated && <p className="text-sm">The Deployment list is truncated. Enter its name in Run inputs if needed.</p>}
    <Button variant="outline" disabled={disabled || busy || !namespace || !name} onClick={() => void load()}>Load Deployment containers</Button>
    {data && <>{data.paused && <p className="text-sm">Deployment is paused. Resume it before reviewing an image update.</p>}<SearchableChoice label="Container to update" value={draft.container ?? ""} options={data.containers.map((c) => ({ value: c.name, label: c.name }))} change={(value) => change({ ...draft, container: value, image: "" })} />{selected && <p className="break-all text-sm">Current image: {selected.current_image ?? "reference unavailable"}</p>}</>}
    <p className="text-sm text-muted-foreground">Enter an explicit image tag or SHA-256 digest in New container image above. The review shows before and after references for this container. Other containers and Deployment settings are preserved. Existing pull policy and pull secrets are retained. Tags can move; use a digest for an immutable reference. Registry availability is checked by the workload rollout, after acceptance.</p>
    <p className="text-sm text-muted-foreground">The action verifies readiness and supports retry. If the image reference already matches, it verifies readiness without restarting pods. A failed rollout retains the accepted image; automatic rollback is not enabled.</p>
    {error !== null && <ErrorState error={error} />}
  </>;
}

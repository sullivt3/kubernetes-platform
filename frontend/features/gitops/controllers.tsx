"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { ErrorState } from "@/components/common/page";
import { useCan } from "@/components/providers/auth";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api/client";

type Controller = { id: string; engine: "argocd" | "flux"; namespace: string; name: string; target_namespace: string; suspended?: boolean; revision?: string; sync?: string; health?: string; phase?: string; unavailable?: boolean; error?: string; conditions?: { type: string; status: string; reason?: string }[]; source?: { name: string; revision?: string; conditions: { type: string; status: string }[] }; generation?: number; observed_generation?: number };
type Candidate = Pick<Controller, "engine" | "namespace" | "name" | "target_namespace">;
type Review = { id: string; action: string; revision: string | null; expires_at: string; name: string };

export function Controllers({ clusterId }: { clusterId: string }) {
  const base = `/clusters/${clusterId}/gitops/controllers`;
  const admin = useCan("organization.manage");
  const rows = useQuery({ queryKey: ["gitops-controllers", clusterId], queryFn: () => api.get<Controller[]>(base) });
  const [discover, setDiscover] = useState(false);
  const [selected, setSelected] = useState<Candidate | null>(null);
  const candidates = useQuery({ queryKey: ["gitops-controller-discovery", clusterId], queryFn: () => api.get<Candidate[]>(base + "/discovery"), enabled: discover });
  const register = useMutation({ mutationFn: () => api.post(base, { ...selected, confirm: selected?.name }), onSuccess: () => { setSelected(null); void rows.refetch(); } });
  return <section className="space-y-3 rounded-lg border p-4"><h2 className="font-semibold">External GitOps controllers</h2>
    <p className="text-sm text-muted-foreground">Connect existing Argo CD Applications or Flux Kustomizations on this cluster. Their controller performs delivery. The destination namespace is reserved against native GitOps. Install and configure the controller separately, including repository credentials.</p>
    <p className="text-xs text-muted-foreground">Argo requires a dedicated AppProject with one repository, one in-cluster namespace and explicit supported namespaced kinds. Flux requires a local GitRepository and a service account restricted to local workload Roles. Controller pruning must be disabled.</p>
    {admin && <Button variant="outline" onClick={() => { setDiscover(true); if (discover) void candidates.refetch(); }}>Discover Argo CD / Flux resources</Button>}
    {candidates.isFetching && <p className="text-sm">Discovering controller resources…</p>}{candidates.isError && <ErrorState error={candidates.error} />}
    {discover && candidates.data?.length === 0 && <p className="text-sm">No supported controller resources found. Argo CD and Flux are not installed automatically.</p>}
    {discover && candidates.data?.map((candidate) => <div key={`${candidate.engine}:${candidate.namespace}:${candidate.name}`} className="flex flex-wrap items-center gap-3 text-sm"><span>{candidate.engine} · {candidate.namespace}/{candidate.name} → {candidate.target_namespace || "No explicit destination"}</span><Button variant="outline" disabled={!candidate.target_namespace || rows.data?.some((r) => r.engine === candidate.engine && r.namespace === candidate.namespace && r.name === candidate.name)} onClick={() => setSelected(candidate)}>Register {candidate.name}</Button></div>)}
    {rows.isError && <ErrorState error={rows.error} />}{rows.data?.map((row) => <ControllerCard key={row.id} row={row} base={base} changed={() => { void rows.refetch(); }} />)}
    {register.isError && <ErrorState error={register.error} />}
    <ConfirmDialog key={selected?.name ?? "none"} open={selected !== null} onOpenChange={(open) => { if (!open) setSelected(null); }} title="Register external controller" description={`Reserve ${selected?.target_namespace} for this controller. Its existing installation and Git configuration remain authoritative. The platform verifies its scope before accepting registration.`} confirmLabel="Register controller" confirmText={selected?.name} pending={register.isPending} onConfirm={() => register.mutate()} />
  </section>;
}

function ControllerCard({ row, base, changed }: { row: Controller; base: string; changed: () => void }) {
  const admin = useCan("organization.manage");
  const path = `${base}/${row.id}`;
  const status = useQuery({ queryKey: ["gitops-controller-status", row.id], queryFn: () => api.get<Controller>(path), refetchInterval: 10000 });
  const [review, setReview] = useState<Review | null>(null);
  const [confirm, setConfirm] = useState<"action" | "release" | null>(null);
  const sequence = useRef(0);
  const preview = useMutation({ mutationFn: (action: string) => api.post<Review>(path + "/review", { action }), onMutate: () => { setReview(null); return ++sequence.current; }, onSuccess: (result, _action, stamp) => { if (stamp === sequence.current) setReview(result); } });
  const execute = useMutation({ mutationFn: () => api.post(path + "/execute", { review_id: review?.id, confirm: row.name }), onSuccess: () => { setConfirm(null); setReview(null); void status.refetch(); } });
  const release = useMutation({ mutationFn: () => api.post(path + "/release", { confirm: row.name }), onSuccess: () => { setConfirm(null); changed(); } });
  const live = status.data;
  return <div className="space-y-3 border-t pt-3"><h3 className="font-medium">{row.engine} · {row.namespace}/{row.name} → {row.target_namespace}</h3>
    {live && !live.unavailable && <div className="space-y-1 text-sm"><p>{live.suspended ? "Automatic delivery suspended" : "Automatic delivery enabled"} · {live.sync ?? live.health ?? "Observed"}{live.phase ? ` · ${live.phase}` : ""}</p><p className="break-all font-mono text-xs">{live.revision ?? "No applied revision reported"}</p>{live.conditions?.map((c, i) => <p key={i}>{c.type}: {c.status}</p>)}</div>}
    {live?.source && <div className="space-y-1 text-sm"><p>GitRepository: {live.source.name}</p><p className="break-all font-mono text-xs">{live.source.revision ?? "No source artifact"}</p>{live.source.conditions.map((c, i) => <p key={i}>Source {c.type}: {c.status}</p>)}</div>}
    {live?.error && <p role="alert" className="text-sm text-destructive">{live.error}</p>}{status.isError && <ErrorState error={status.error} />}
    <div className="flex flex-wrap gap-2"><Button variant="outline" onClick={() => { setReview(null); sequence.current += 1; void status.refetch(); }}>Refresh status {row.name}</Button>{admin && <>{["refresh", "sync", "suspend", "resume"].map((action) => <Button key={action} variant="outline" disabled={preview.isPending || live?.unavailable || !live} onClick={() => preview.mutate(action)}>Review {action === "sync" && row.engine === "flux" ? "reconcile" : action} {row.name}</Button>)}<Button variant="outline" onClick={() => setConfirm("release")}>Release registration {row.name}</Button></>}</div>
    {preview.isError && <ErrorState error={preview.error} />}
    {review && <div className="space-y-2 rounded border p-3 text-sm"><p>Reviewed {review.action} · Kubernetes server dry-run passed · Expires {new Date(review.expires_at).toLocaleTimeString()}</p>{review.revision && <p className="break-all font-mono text-xs">Commit: {review.revision}</p>}<p>The external controller performs the work. This review validates its control resource, not every resulting workload. Controller status reports delivery progress. Pruning stays disabled.</p><Button onClick={() => setConfirm("action")}>Confirm reviewed controller action</Button></div>}
    {execute.isSuccess && <p role="status" className="text-sm">Request accepted. Check controller status for completion.</p>}{execute.isError && <ErrorState error={execute.error} />}{release.isError && <ErrorState error={release.error} />}
    <ConfirmDialog key={`${confirm}:${review?.id}`} open={confirm !== null} onOpenChange={(open) => { if (!open) setConfirm(null); }} title={confirm === "release" ? "Release controller registration" : "Execute reviewed controller action"} description={confirm === "release" ? "Registration can be released only after the controller resource has been deleted through its owning installation. The platform never strips finalizers or deletes controller-owned workloads." : `${review?.action} may change ongoing delivery. Suspension stops future reconciliations; work already running may finish. Resume authorizes the controller's configured source and policies.`} confirmLabel={confirm === "release" ? "Release registration" : "Execute action"} confirmText={row.name} pending={execute.isPending || release.isPending} onConfirm={() => confirm === "release" ? release.mutate() : execute.mutate()} />
  </div>;
}

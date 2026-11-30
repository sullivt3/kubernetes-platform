"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { ErrorState } from "@/components/common/page";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api/client";
import { formatDateTime } from "@/lib/format";

type Proposal = {
  id: string; namespace: string; deployment_name: string; status: string; first_seen_at: string;
  last_seen_at: string; expires_at: string | null; approved_by: string | null; operation_id: string | null;
  replicas: number; healthy_replicas: number; failing_pods: number; attempts_last_day: number;
  confirmation: string; accepted: boolean; ready: boolean;
};
type Report = { requests: Proposal[]; observation: { status: string; checked_at: string; blocked_by_limits: number } | null };

export function DeploymentRestarts({ id, admin }: { id: string; admin: boolean }) {
  const client = useQueryClient();
  const [review, setReview] = useState<Proposal | null>(null);
  const base = `/clusters/${id}/monitoring/remediation/restarts`;
  const query = useQuery({ queryKey: ["remediation-restarts", id], queryFn: () => api.get<Report>(base), refetchInterval: 15000 });
  const refresh = () => { void client.invalidateQueries({ queryKey: ["remediation-restarts", id] }); };
  const approve = useMutation({ mutationFn: (p: Proposal) => api.post(`${base}/${p.id}/approve`, { confirm: p.confirmation }), onSuccess: () => { setReview(null); refresh(); } });
  const dismiss = useMutation({ mutationFn: (p: Proposal) => api.post(`${base}/${p.id}/dismiss`, {}), onSuccess: refresh });
  return <div className="space-y-3 border-t pt-4">
    <h3 className="font-medium">Deployment restart proposals</h3>
    <p className="text-sm text-muted-foreground">Opt in separately. Requires at least two stateless replicas, a healthy sibling, no existing rollout, maxUnavailable 0 and positive maxSurge. Matching disruption budgets are refused because rolling updates bypass eviction protection. The cooldown is shared with pod replacement.</p>
    {query.isError && <ErrorState error={query.error} onRetry={() => query.refetch()} />}
    {query.data?.observation && <p className="text-xs text-muted-foreground">Last restart scan {formatDateTime(query.data.observation.checked_at)} · {query.data.observation.status} · {query.data.observation.blocked_by_limits} candidate(s) blocked by cooldown or attempt limits</p>}
    {query.data && !query.data.requests.length && <p className="text-sm text-muted-foreground">No eligible Deployment restart observations yet.</p>}
    {query.data?.requests.map((p) => <article key={p.id} className="space-y-2 rounded border p-3">
      <p className="font-mono text-sm">{p.confirmation}</p>
      <p className="text-sm">{p.status} · {p.healthy_replicas}/{p.replicas} healthy at observation · {p.failing_pods} repeatedly failing · {p.attempts_last_day} approved attempt(s) in 24 hours</p>
      <p className="text-xs text-muted-foreground">First observed {formatDateTime(p.first_seen_at)} · last observed {formatDateTime(p.last_seen_at)}</p>
      {p.status === "pending" && p.expires_at && <p className="text-xs">Approval expires {formatDateTime(p.expires_at)}</p>}
      {p.approved_by && <p className="text-xs">Approved by {p.approved_by}</p>}
      {["failed", "cancelled"].includes(p.status) && <p className="text-sm">Investigate logs, events and rollout status manually. Accepted changes remain; no automatic repeat restart or rollback.</p>}
      {p.ready && <p className="text-sm">Deployment rollout recovered.</p>}
      {p.operation_id && <Link className="text-sm underline" href={`/operations/${p.operation_id}`}>View restart operation</Link>}
      {admin && p.status === "pending" && <div className="flex gap-2">
        <Button onClick={() => { approve.reset(); setReview(p); }}>Review Deployment restart</Button>
        <Button variant="outline" disabled={dismiss.isPending} onClick={() => dismiss.mutate(p)}>Dismiss</Button>
      </div>}
    </article>)}
    {dismiss.isError && <ErrorState error={dismiss.error} />}
    <ConfirmDialog open={Boolean(review)} onOpenChange={(open) => { if (!open) setReview(null); }} title="Approve Deployment rolling restart?"
      description={<><p>Restart all pods of {review?.confirmation} using its existing rolling strategy. Active requests may be interrupted. This does not fix configuration or images. Each approval reserves an attempt, including failed or cancelled operations. If recovery fails, investigate manually. Accepted changes remain after timeout or cancellation. Retry only resumes this approved rollout.</p>{approve.isError && <ErrorState error={approve.error} />}</>}
      confirmText={review?.confirmation} confirmLabel="Approve rolling restart" pending={approve.isPending} onConfirm={() => { if (review) approve.mutate(review); }} />
  </div>;
}

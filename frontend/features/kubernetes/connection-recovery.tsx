"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api/client";
import type { ClusterDetail } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";

type Review = {
  id: string; name: string; expires_at: string; cluster_uid: string;
  previous_server: string; server_override: string; tls_server_name: string | null;
  sessions: { id: string; namespace: string; profile: string }[];
};

export function ConnectionRecovery({ cluster, server, tlsName }: {
  cluster: ClusterDetail; server: string; tlsName: string;
}) {
  const client = useQueryClient();
  const [review, setReview] = useState<Review | null>(null);
  const base = `/clusters/${cluster.id}/connection/recovery`;
  const verify = useMutation({
    mutationFn: () => api.post<Review>(`${base}/review`, { server_override: server, tls_server_name: tlsName || null }),
    onSuccess: setReview,
    onError: (error) => toast.error("Recovery verification failed", { description: error.message }),
  });
  const apply = useMutation({
    mutationFn: () => api.post(`${base}/apply`, { review_id: review!.id, confirm: review!.name }),
    onSuccess: () => {
      setReview(null);
      void client.invalidateQueries({ queryKey: ["clusters"] });
      void client.invalidateQueries({ queryKey: ["command-sessions", cluster.id] });
      toast.success("Recovery connection saved", { description: "Cleanup requested. Check Command Center until each session is closed; unreachable resources or finalizers can keep cleanup pending." });
    },
    onError: (error) => toast.error("Connection recovery stopped", { description: error.message }),
  });
  return <div className="space-y-3 rounded-lg border border-amber-500/30 p-4">
    <h3 className="text-sm font-semibold">Recover pending Command Center cleanup</h3>
    <p className="text-sm text-muted-foreground">Use this if the API address changed while session cleanup was pending. End active sessions first, then enter the replacement address above. Verification uses the stored credentials, CA and recorded cluster and resource identities.</p>
    <div className="flex flex-wrap items-center gap-3">
      <Button size="sm" variant="outline" disabled={!server || !cluster.has_kubeconfig || verify.isPending || apply.isPending} onClick={() => verify.mutate()}>{verify.isPending ? "Verifying endpoint…" : "Verify recovery endpoint"}</Button>
      <Link className="text-sm text-primary underline underline-offset-4" href="/ops/command-center">View session cleanup</Link>
    </div>
    <ConfirmDialog open={!!review} onOpenChange={(open) => { if (!open && !apply.isPending) setReview(null); }} title="Recover cluster connection" confirmLabel="Save recovery connection" confirmText={review?.name} pending={apply.isPending} onConfirm={() => apply.mutate()}
      description={review ? <span className="block space-y-3">
        <span className="block">The candidate matched the recorded identities. Saving repeats verification, updates the connection and requests owned session cleanup. Cleanup may remain pending.</span>
        <span className="block break-all text-xs">Current: {review.previous_server}<br />Replacement: {review.server_override}<br />TLS name: {review.tls_server_name ?? "from kubeconfig / endpoint"}<br />Cluster identity: {review.cluster_uid}<br />Review expires: {formatDateTime(review.expires_at)}</span>
        <span className="block">{review.sessions.length} closing {review.sessions.length === 1 ? "session" : "sessions"}:</span>
        <span className="block space-y-1 break-all text-xs">{review.sessions.map((session) => <span key={session.id} className="block">{session.namespace} ({session.profile})</span>)}</span>
      </span> : ""} />
  </div>;
}

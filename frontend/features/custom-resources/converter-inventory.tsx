"use client";
import { useMutation, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { ErrorState } from "@/components/common/page";
import { useCan } from "@/components/providers/auth";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api/client";

type Item = { namespace: string; service_name: string; definition: string; definition_uid: string; definition_hash: string; orphaned: boolean; certificate_expires_at: string; ca_expires_at: string };
type Review = { id: string; name: string };
export function ConverterInventory({ id }: { id: string }) {
  const admin = useCan("organization.manage"); const base = `/clusters/${id}/custom-resources`;
  const [review, setReview] = useState<Review | null>(null); const [operation, setOperation] = useState<string | null>(null);
  const query = useQuery({ queryKey: ["generated-converters", id], queryFn: () => api.get<{ items: Item[] }>(base + "/conversion-services"), refetchInterval: 15000 });
  const prepare = useMutation({ mutationFn: (item: Item) => api.post<Review>(base + "/conversion-service-reviews", { name: item.definition, expected_uid: item.definition_uid, expected_hash: item.definition_hash, namespace: item.namespace, service_name: item.service_name, action: "remove", orphan_cleanup: true }), onSuccess: setReview });
  const execute = useMutation({ mutationFn: () => api.post<{ id: string }>(base + "/automation-run", { category: "conversion_service", review_id: review?.id, confirm: review?.name }), onSuccess: (result) => { setOperation(result.id); setReview(null); void query.refetch(); } });
  return <details className="space-y-3 rounded border p-4"><summary className="cursor-pointer font-medium">Installed generated converters</summary>
    <p className="text-sm">Certificates require reviewed renewal. Remove an orphaned service only after its original CRD is absent and no CRD references it.</p>
    {query.data?.items.map((item) => <div className="space-y-2 rounded border p-3" key={item.namespace + "/" + item.service_name}><p className="font-mono text-sm">{item.namespace}/{item.service_name}</p><p className="text-xs">{item.definition} · {item.orphaned ? "Original definition absent" : "Definition present"} · certificate expires {new Date(item.certificate_expires_at).toLocaleDateString()} · CA expires {new Date(item.ca_expires_at).toLocaleDateString()}</p>{admin && item.orphaned && <Button variant="outline" disabled={prepare.isPending} onClick={() => { execute.reset(); prepare.mutate(item); }}>Review orphaned converter removal</Button>}</div>)}
    {query.data && !query.data.items.length && <p className="text-sm text-muted-foreground">No generated converters found.</p>}
    {query.isError && <ErrorState error={query.error} onRetry={() => query.refetch()} />}{prepare.isError && <ErrorState error={prepare.error} />}
    {operation && <Link className="text-sm underline" href={`/operations/${operation}`}>View converter cleanup operation</Link>}
    <ConfirmDialog open={Boolean(review)} onOpenChange={(open) => { if (!open) setReview(null); }} title="Remove orphaned converter?" description={<><p>Remove the reviewed owned service, Deployment and retained assets. The worker rechecks original definition absence, all CRD references and resource identities before each deletion. No finalizers are removed.</p>{execute.isError && <ErrorState error={execute.error} />}</>} confirmText={review?.name} confirmLabel="Remove orphaned converter" pending={execute.isPending} onConfirm={() => execute.mutate()} />
  </details>;
}

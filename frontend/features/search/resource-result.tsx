"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect } from "react";
import { useSelectedCluster } from "@/components/layout/cluster-context";
import { PageHeader, ErrorState } from "@/components/common/page";
import { Skeleton } from "@/components/ui/skeleton";
import { useClusters } from "@/lib/api/hooks";
import { useClusterNamespaces } from "@/lib/api/kube";
import { resourceHref, sameResource, REPLACED_RESOURCE, type SearchHit } from "@/lib/api/resource-search";
import { NodeDialog } from "@/features/kubernetes/resources";
import { InventoryNotice } from "@/features/kubernetes/inventory-controls";
import { ResourceDetailDialog } from "@/features/workloads/resource-detail";

function NamespaceResult({ clusterId, name, uid }: { clusterId: string; name: string; uid: string | null }) {
  const query = useClusterNamespaces(clusterId);
  const ns = query.data?.find((row) => row.name === name);
  if (query.isLoading) return <Skeleton className="h-40" />;
  if (query.isError) return <ErrorState error={query.error} onRetry={() => query.refetch()} />;
  return <div className="space-y-3 rounded-xl border p-4">
    <h2 className="font-semibold">Namespace {name}</h2>
    <InventoryNotice coverage={query.coverage} label="namespace search target" refreshing={query.isFetching} onRefresh={() => query.refetch()} />
    {!ns ? <p role="alert">Namespace not returned. It may have been deleted or access changed; incomplete inventory can also omit it.</p> : !sameResource(uid, ns.uid) ? <p role="alert">{REPLACED_RESOURCE}</p> : <>
      <p>Status: {ns.status ?? "Unknown"} · {ns.pods.total} returned Pods · {ns.problem_pods} problem Pods.</p>
      <Link className="underline" href={`/kubernetes/clusters/${clusterId}?${new URLSearchParams({ tab: "pods", namespace: name })}`}>View Pods in {name}</Link>
    </>}
  </div>;
}

export function ResourceResult() {
  const params = useSearchParams();
  const router = useRouter();
  const clusters = useClusters();
  const { setClusterId } = useSelectedCluster();
  const clusterId = params.get("cluster");
  const kind = params.get("kind");
  const name = params.get("name");
  const namespace = params.get("namespace");
  const uid = params.get("uid");
  const valid = Boolean(kind && ["node", "pod", "deployment", "service", "namespace"].includes(kind) && name && (!uid || uid.length <= 128) && resourceHref({ kind, name, cluster_id: clusterId, namespace } as SearchHit));
  const cluster = valid && !clusters.isError ? clusters.data?.find((c) => c.id === clusterId) : undefined;
  useEffect(() => { if (cluster) setClusterId(cluster.id); }, [cluster, setClusterId]);
  if (!valid) return <ErrorState title="Invalid resource link" error={new Error("Search again to select a valid resource target.")} />;
  if (clusters.isLoading) return <Skeleton className="h-64" />;
  if (clusters.isError) return <ErrorState error={clusters.error} onRetry={() => clusters.refetch()} />;
  if (!cluster) return <ErrorState title="Cluster not found" error={new Error("This cluster is not available in the current access context.")} />;
  const close = () => router.push(`/kubernetes/clusters/${cluster.id}`);
  return <div className="space-y-5">
    <PageHeader title={`${kind} ${name}`} description={`Search target in ${cluster.name}${namespace ? ` / ${namespace}` : ""}. Live details verify this pinned resource identity.`} />
    <Link className="text-sm underline" href={`/kubernetes/clusters/${cluster.id}`}>Open cluster {cluster.name}</Link>
    {kind === "node" ? <NodeDialog key={`${cluster.id}:${name}:${uid}`} clusterId={cluster.id} name={name} expectedUid={uid} onClose={close} /> : kind === "namespace" ? <NamespaceResult clusterId={cluster.id} name={name!} uid={uid} /> : <ResourceDetailDialog key={`${cluster.id}:${kind}:${namespace}:${name}:${uid}`} clusterId={cluster.id} kind={kind === "pod" ? "pods" : kind === "deployment" ? "deployments" : "services"} target={{ namespace: namespace!, name: name!, uid }} onClose={close} />}
  </div>;
}

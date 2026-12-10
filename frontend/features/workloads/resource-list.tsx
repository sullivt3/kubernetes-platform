"use client";

import { FileCode, Plus } from "lucide-react";
import Link from "next/link";
import { startTransition, useEffect, useOptimistic, useRef } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useSelectedCluster } from "@/components/layout/cluster-context";
import { InventoryNotice } from "@/features/kubernetes/inventory-controls";
import { workspaceState, updateWorkspace, workloadHref } from "./workspace-state";

import { EmptyState, ErrorState, PageHeader, TableSkeleton } from "@/components/common/page";
import { useCan } from "@/components/providers/auth";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ClusterScope, LiveError } from "@/features/kubernetes/shared";
import { ApiError } from "@/lib/api/client";
import { useClusters } from "@/lib/api/hooks";
import { useClusterNamespaces } from "@/lib/api/kube";
import { useResources, type ResourceKind } from "@/lib/api/workloads";
import { cn } from "@/lib/utils";
import { KIND_CONFIG } from "./kinds";
import { ResourceDetailDialog } from "./resource-detail";

export function ResourceTable({ clusterId, kind }: { clusterId: string; kind: ResourceKind }) {
  const config = KIND_CONFIG[kind];
  const columns = config.columns.filter((column) => column.header !== "Owner");
  const clusterScoped = config.scope === "cluster";
  const router = useRouter();
  const pathname = usePathname();
  const search = useSearchParams();
  const { namespace, filter, target: open } = workspaceState(new URLSearchParams(search.toString()), clusterId, clusterScoped);
  const [draftFilter, setDraftFilter] = useOptimistic(filter);
  const update = (values: Record<string, string>, replace = false) => {
    const query = updateWorkspace(new URLSearchParams(search.toString()), clusterId, values);
    router[replace ? "replace" : "push"](`${pathname}?${query}`, { scroll: false });
  };
  const close = () => update({ resource: "", resourceNamespace: "", uid: "", detailTab: "" });
  const namespaces = useClusterNamespaces(clusterScoped ? null : clusterId);
  const resources = useResources(clusterId, kind, clusterScoped ? "" : namespace);
  const rows = (resources.data?.items ?? []).filter((r) => !draftFilter || r.name.toLowerCase().includes(draftFilter.trim().toLowerCase()));

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        {!clusterScoped && <Select value={namespace || "__all"} onValueChange={(v) => update({ namespace: v === "__all" ? "" : v, resource: "", resourceNamespace: "", uid: "", detailTab: "" })}>
          <SelectTrigger className="w-56" aria-label="Namespace"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="__all">All namespaces</SelectItem>
            {namespace && !namespaces.data?.some((n) => n.name === namespace) && <SelectItem value={namespace}>{namespace} (not returned)</SelectItem>}
            {namespaces.data?.map((n) => <SelectItem key={n.name} value={n.name}>{n.name}</SelectItem>)}
          </SelectContent>
        </Select>}
        <Input value={draftFilter} onChange={(e) => { const value = e.target.value; startTransition(() => { setDraftFilter(value); update({ filter: value }, true); }); }} aria-label="Filter by name" placeholder="Filter by name" className="h-8 w-56" />
        {resources.data && <span className="ml-auto text-sm text-muted-foreground">{rows.length} {config.title.toLowerCase()}{resources.data.truncated ? " (truncated)" : ""}</span>}
      </div>
      {resources.data && <InventoryNotice coverage={resources.data.coverage} label={config.title.toLowerCase()} refreshing={resources.isFetching} onRefresh={() => resources.refetch()} />}
      {resources.isError && resources.data && <p role="status" className="text-sm text-amber-300">Showing last-known objects from the last successful read. Refresh failed; these counts are not current.</p>}
      {!clusterScoped && namespaces.isError && <p role="status" className="text-sm text-amber-300">Namespace choices could not be read; the resource inventory is independent.</p>}
      {!clusterScoped && namespaces.coverage?.partial && <p role="status" className="text-sm text-amber-300">Namespace choices are incomplete; the selected namespace is retained.</p>}
      {resources.isLoading && <TableSkeleton rows={5} columns={columns.length + 2} />}
      {resources.isError && (
        config.unavailableMessage && resources.error instanceof ApiError && resources.error.code === "not_found_in_cluster"
          ? <EmptyState title="API unavailable" description={config.unavailableMessage}
              action={<Button size="sm" variant="outline" onClick={() => resources.refetch()}>Retry</Button>} />
          : <LiveError error={resources.error} clusterId={clusterId} onRetry={() => resources.refetch()} />
      )}
      {resources.data && rows.length === 0 && (
        <EmptyState title={`No ${config.title.toLowerCase()}`} description={draftFilter ? "No returned names match this filter." : resources.data.truncated ? "No matching objects returned from this incomplete inventory." : namespace ? `Nothing returned in namespace ${namespace}.` : "Nothing returned in this cluster."} />
      )}
      {rows.length > 0 && (
        <Card className="py-0">
          <CardContent className="px-0">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Owner</TableHead>
                  {columns.map((c) => <TableHead key={c.header} className={c.className}>{c.header}</TableHead>)}
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row) => (
                  <TableRow key={row.uid ?? `${row.namespace ?? "cluster"}/${row.name}`} className="cursor-pointer" onClick={() => update({ resourceNamespace: row.namespace ?? "cluster", resource: row.name, uid: row.uid ?? "", detailTab: "overview" })}>
                    <TableCell className="max-w-80">
                      <button type="button" className="max-w-full truncate text-left font-medium hover:underline" title={row.name}>{row.name}</button>
                      <p className="text-xs text-muted-foreground">{row.namespace ?? "Cluster-scoped"}</p>
                    </TableCell>
                    <TableCell className="text-xs">{row.owners?.length ? row.owners.map((owner) => {
                      const href = workloadHref(clusterId, owner.kind, { namespace: row.namespace ?? "cluster", name: owner.name, uid: owner.uid });
                      return <div key={`${owner.kind}/${owner.uid ?? owner.name}`}>{href ? <Link className="underline" href={href} onClick={(e) => e.stopPropagation()}>{owner.kind}/{owner.name}</Link> : `${owner.kind}/${owner.name}`}</div>;
                    }) : "—"}</TableCell>
                    {columns.map((c) => <TableCell key={c.header} className={cn("text-sm", c.className)}>{c.cell(row)}</TableCell>)}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      )}
      <ResourceDetailDialog clusterId={clusterId} kind={kind} target={open} onClose={close} onTabChange={(tab) => update({ detailTab: tab })} />
    </div>
  );
}

const NEW_FORMS: Partial<Record<ResourceKind, { href: string; label: string }>> = {
  deployments: { href: "/workloads/deployments/new", label: "New deployment" },
  replicasets: { href: "/workloads/replicasets/new", label: "New ReplicaSet" },
  pods: { href: "/workloads/pods/new", label: "New pod" },
  statefulsets: { href: "/workloads/statefulsets/new", label: "New StatefulSet" },
  daemonsets: { href: "/workloads/daemonsets/new", label: "New DaemonSet" },
  jobs: { href: "/workloads/jobs/new", label: "New Job" },
  cronjobs: { href: "/workloads/cronjobs/new", label: "New CronJob" },
  services: { href: "/networking/services/new", label: "New Service" },
  configmaps: { href: "/configuration/configmaps/new", label: "New ConfigMap" },
  secrets: { href: "/configuration/secrets/new", label: "New Secret" },
};

function ScopedTitle({ clusterId, kind }: { clusterId: string; kind: ResourceKind }) {
  const config = KIND_CONFIG[kind];
  const canWrite = useCan("clusters.write");
  const name = useClusters().data?.find((c) => c.id === clusterId)?.name;
  return (
    <PageHeader
      eyebrow={config.eyebrow}
      title={name ? `${config.title} · ${name}` : config.title}
      description={config.description}
      actions={canWrite && !config.inspectOnly && (
        <>
          <Button asChild size="sm" variant="outline"><Link href="/kubernetes/apply"><FileCode /> Apply YAML</Link></Button>
          {NEW_FORMS[kind] && <Button asChild size="sm"><Link href={NEW_FORMS[kind].href}><Plus /> {NEW_FORMS[kind].label}</Link></Button>}
        </>
      )}
    />
  );
}

export function ResourcePage({ kind }: { kind: ResourceKind }) {
  const search = useSearchParams();
  const requested = search.get("cluster");
  const clusters = useClusters();
  const { clusterId: selected, setClusterId } = useSelectedCluster();
  const router = useRouter();
  const pathname = usePathname();
  const previous = useRef<{ requested: string | null; selected: string | null; allowed: boolean } | null>(null);
  const allowed = Boolean(clusters.data?.some((c) => c.id === requested && c.connected));
  useEffect(() => {
    const last = previous.current;
    previous.current = { requested, selected, allowed };
    if ((!last || last.requested !== requested || !last.selected || !last.allowed) && requested && allowed) {
      setClusterId(requested);
    } else if (last && last.selected !== selected && selected && selected !== requested) {
      router.replace(`${pathname}?${new URLSearchParams({ cluster: selected })}`, { scroll: false });
    }
  }, [requested, selected, allowed, setClusterId, router, pathname]);
  if (requested && !clusters.isLoading && !clusters.isError && !allowed) return <ErrorState title="Cluster not available" error={new Error("The linked cluster is not connected or is outside this access context.")} />;
  return (
    <div className="space-y-6">
      <ClusterScope>
        {(clusterId) => (
          <>
            <ScopedTitle clusterId={clusterId} kind={kind} />
            <ResourceTable clusterId={clusterId} kind={kind} />
          </>
        )}
      </ClusterScope>
    </div>
  );
}

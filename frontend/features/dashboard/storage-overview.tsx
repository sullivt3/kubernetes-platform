"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { Section, ErrorState } from "@/components/common/page";
import { useSelectedCluster } from "@/components/layout/cluster-context";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { apiRequest } from "@/lib/api/client";
import { useClusters } from "@/lib/api/hooks";
import { formatRelative } from "@/lib/format";
import { useHealthClock } from "@/features/clusters/health-clock";
import { storageSample } from "./presentation";

type Report = { end: number; panels: { node_disk?: { status: string; series: { labels: Record<string, string>; samples: [number, number | null][] }[] } } };

export function StorageOverview() {
  const { clusterId } = useSelectedCluster();
  const clusters = useClusters();
  const selected = clusters.data?.find((c) => c.id === clusterId);
  const now = useHealthClock();
  const query = useQuery({ queryKey: ["clusters", clusterId, "dashboard-storage"], enabled: Boolean(selected), retry: false, refetchInterval: 60000,
    queryFn: ({ signal }) => apiRequest<Report>(`/clusters/${clusterId}/monitoring`, { signal, query: { window: "1h", metric: "node_disk" } }) });
  const panel = query.data?.panels.node_disk;
  return <Section title="Storage utilization" description={selected ? `Selected cluster: ${selected.name}. Existing Prometheus filesystem measurements.` : "Choose a cluster in the top bar to read its configured Prometheus source."}>
    <Card><CardContent className="space-y-3">
      {clusters.isLoading ? <Skeleton className="h-24" /> : clusters.isError ? <ErrorState error={clusters.error} onRetry={() => clusters.refetch()} /> : !selected ? <p className="text-sm text-muted-foreground">Storage usage unavailable until an authorized cluster is selected.</p> : <>
        {query.isLoading && <Skeleton className="h-24" />}
        {query.isError && <><p className="text-sm text-amber-300">Measured storage usage unavailable.</p><ErrorState error={query.error} onRetry={() => query.refetch()} /></>}
        {panel && !query.isError && <>{panel.status !== "ok" || !panel.series.length ? <p className="text-sm text-amber-300">No usable filesystem measurements: {panel.status}. Storage usage is unavailable.</p> : <ul className="space-y-2">{panel.series.map((series, index) => { const sample = storageSample(series.samples, now, query.data?.end); return <li key={index} className="text-sm"><span className="font-medium">{series.labels.node ?? series.labels.instance ?? "Unlabelled node"} · {series.labels.device ?? "reported filesystem"}</span>: {!sample ? "Unavailable" : `${sample.stale ? "Last known, stale: " : "Measured: "}${sample.value.toFixed(1)}% · evaluated ${formatRelative(new Date(sample.at).toISOString())}`}</li>; })}</ul>}</>}
        <div className="flex flex-wrap gap-2"><Button variant="outline" size="sm" disabled={query.isFetching} onClick={() => query.refetch()}>Refresh storage</Button><Button asChild variant="ghost" size="sm"><Link href="/ops/monitoring">Open monitoring</Link></Button></div>
      </>}
      <p className="text-xs text-muted-foreground">Up to eight reported node/device series from the root cAdvisor filesystem query. Evaluation points require source samples no older than 180 seconds; a gap at the latest evaluation is stale. This is measured filesystem utilization, not PVC requests/capacity, every mounted filesystem, or physical-disk inventory. No cluster-wide storage percentage is inferred.</p>
    </CardContent></Card>
  </Section>;
}

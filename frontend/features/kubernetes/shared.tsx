"use client";

import { Boxes, CloudOff, Plus, Upload } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Fragment, useEffect, useRef, type ReactNode } from "react";

import { EmptyState, ErrorState } from "@/components/common/page";
import { StatusPill } from "@/components/common/status";
import { useSelectedCluster } from "@/components/layout/cluster-context";
import { useCan } from "@/components/providers/auth";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { HealthObservationNotice } from "@/features/clusters/health-observation";
import { ClusterHealthBadge } from "@/features/clusters/cluster-state";
import { ApiError } from "@/lib/api/client";
import { useClusters } from "@/lib/api/hooks";
import { isUnreachable, type ResourceUsage } from "@/lib/api/kube";
import { formatBytes, formatCpu, formatRelative } from "@/lib/format";
import { useHealthClock } from "@/features/clusters/health-clock";
import { measuredUsage } from "@/features/dashboard/presentation";

/** Shows why live data is unavailable (unreachable / auth) or a generic error. */
export function LiveError({ error, clusterId, onRetry }: { error: unknown; clusterId: string; onRetry?: () => void }) {
  if (error instanceof ApiError && error.status === 404) return <ErrorState title="Resource not found" error={new Error("The selected object or namespace may have been deleted or may not be visible to this connection.")} onRetry={onRetry} />;
  if (isUnreachable(error)) {
    const apiError = error as ApiError;
    return (
      <div className="flex gap-3 rounded-lg border border-amber-500/30 bg-amber-500/5 p-4 text-sm" role="alert">
        <CloudOff className="mt-0.5 size-5 shrink-0 text-amber-400" />
        <div className="space-y-1">
          <p className="font-medium text-amber-200">
            {apiError.details.category === "permission" ? "Kubernetes permission denied" : apiError.details.category === "tls" ? "TLS verification failed" : apiError.code === "cluster_auth_failed" ? "The cluster rejected the platform's credentials" : "The cluster's API server is unreachable"}
          </p>
          <p className="text-muted-foreground">{apiError.message}</p>
          <p className="text-muted-foreground">
            The platform keeps working. Check the{" "}
            <Link href={`/kubernetes/clusters/${clusterId}?tab=settings`} className="text-foreground underline underline-offset-4">
              connection settings
            </Link>
            {onRetry && (
              <>
                {" "}or{" "}
                <button type="button" className="text-foreground underline underline-offset-4" onClick={onRetry}>
                  try again
                </button>
              </>
            )}
            .
          </p>
        </div>
      </div>
    );
  }
  return <ErrorState error={error} onRetry={onRetry} />;
}

export function UsageBar({ label, usage, kind }: { label: string; usage: ResourceUsage; kind: "cpu" | "memory" }) {
  const now = useHealthClock();
  const total = kind === "cpu" ? usage.allocatable_m : usage.allocatable_bytes;
  const capacity = kind === "cpu" ? usage.capacity_m : usage.capacity_bytes;
  const requested = kind === "cpu" ? usage.requested_m : usage.requested_bytes;
  const used = measuredUsage(usage, kind, now);
  const sampleStale = Number.isFinite(Date.parse(usage.measured_at ?? "")) && now - Date.parse(usage.measured_at!) > 180000;
  const fmt = kind === "cpu" ? formatCpu : formatBytes;
  const valid = (n: unknown): n is number => typeof n === "number" && Number.isFinite(n) && n >= 0;
  const pct = (n: number) => valid(total) && total > 0 ? n / total * 100 : 0;
  const shown = used ?? (valid(requested) ? requested : null);
  return <div className="space-y-1.5">
    <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm"><span className="font-medium">{label}</span><span className="tabular-nums text-muted-foreground">{shown === null ? "Unavailable" : `${used === null && usage.requests_complete === false ? "≥" : ""}${fmt(shown)} ${used === null ? "requested" : "measured"}`}{shown !== null && valid(total) && total > 0 && ` / ${fmt(total)} allocatable (${Math.round(pct(shown))}%)`}</span></div>
    {shown !== null && valid(total) && total > 0 && <div className="relative h-2 overflow-hidden rounded-full bg-muted" aria-hidden><div className="absolute inset-y-0 left-0 bg-sky-500/35" style={{ width: `${Math.min(100, pct(valid(requested) ? requested : 0))}%` }} />{used !== null && <div className="absolute inset-y-0 left-0 bg-sky-400" style={{ width: `${Math.min(100, pct(used))}%` }} />}</div>}
    <p className="text-[11px] text-muted-foreground">Capacity {valid(capacity) ? fmt(capacity) : "unavailable"} · allocatable {valid(total) ? fmt(total) : "unavailable"} · requests {valid(requested) ? `${usage.requests_complete === false ? "≥" : ""}${fmt(requested)}` : "unavailable"}</p>
    <p className="text-[11px] text-muted-foreground">{used === null ? sampleStale ? "Measured sample is stale; displaying requests when known." : "Measured usage unavailable or incomplete; displaying requests when known." : `Measured by metrics-server · sample ${formatRelative(usage.measured_at!)}`}{usage.requests_complete === false && " Requests cover returned Pods only."}</p>
  </div>;
}

export function NodeReadyBadge({ ready, status }: { ready: boolean; status: string }) {
  return <StatusPill tone={ready ? (status.includes("SchedulingDisabled") ? "warning" : "success") : "danger"}>{status}</StatusPill>;
}

export function PodStatusBadge({ status, problem, phase }: { status: string; problem: boolean; phase: string }) {
  const tone = problem || phase === "Failed" ? "danger" : status === "Running" || status === "Completed" || phase === "Succeeded" ? "success" : phase === "Pending" ? "warning" : "neutral";
  return <StatusPill tone={tone}>{status}</StatusPill>;
}

/**
 * Renders children for the cluster chosen in the top-bar selector, or a picker when
 * none is selected. Pages like Nodes and Pods operate on this cluster.
 */
/**
 * ClusterScope for linkable pages: a ?cluster= link is honoured only when it names an authorized,
 * connected cluster (a URL never grants access), and choosing another cluster in the top bar
 * resets the URL to that cluster alone.
 */
export function LinkedClusterScope({ children }: { children: (clusterId: string) => ReactNode }) {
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
  return <ClusterScope>{children}</ClusterScope>;
}

export function ClusterScope({ children }: { children: (clusterId: string) => ReactNode }) {
  const clusters = useClusters();
  const canWrite = useCan("clusters.write");
  const { clusterId, setClusterId } = useSelectedCluster();
  if (clusters.isLoading) return <Skeleton className="h-64" />;
  if (clusters.isError) return <ErrorState error={clusters.error} onRetry={() => clusters.refetch()} />;
  const connected = (clusters.data ?? []).filter((c) => c.connected);
  const selected = connected.find((c) => c.id === clusterId);
  if (selected) return <Fragment key={selected.id}>{children(selected.id)}</Fragment>;
  if (connected.length === 0) {
    return (
      <EmptyState
        icon={Boxes}
        title="No connected clusters"
        description="Import an existing cluster with a kubeconfig, or create one on registered machines."
        action={canWrite && (
          <div className="flex gap-2">
            <Button asChild variant="outline" size="sm"><Link href="/kubernetes/import"><Upload /> Import cluster</Link></Button>
            <Button asChild size="sm"><Link href="/kubernetes/create"><Plus /> Create cluster</Link></Button>
          </div>
        )}
      />
    );
  }
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">Choose a cluster (you can switch any time from the top bar):</p>
      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {connected.map((c) => (
          <button
            key={c.id}
            type="button"
            onClick={() => setClusterId(c.id)}
            className="flex flex-col gap-1 rounded-lg border border-border p-4 text-left hover:border-foreground/30"
          >
            <span className="flex items-center justify-between gap-2">
              <span className="font-medium">{c.name}</span>
              <ClusterHealthBadge cluster={c} />
            </span>
            <HealthObservationNotice observation={c.health_observation} observedAt={c.observed_at} hasData={Boolean(c.health)} error={c.health_error} />
            <span className="text-xs text-muted-foreground">
              {c.kubernetes_version ?? "unknown version"} · {c.health ? `${c.health.nodes.ready}/${c.health.nodes.total} nodes ready` : "not observed yet"}
              {c.observed_at && ` · ${formatRelative(c.observed_at)}`}
            </span>
          </button>
        ))}
      </div>
    </div>
  );
}

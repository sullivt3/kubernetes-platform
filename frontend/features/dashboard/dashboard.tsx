"use client";

import { Boxes, Cpu, Server, Workflow } from "lucide-react";
import Link from "next/link";

import { EmptyState, ErrorState, PageHeader, Section, TableSkeleton } from "@/components/common/page";
import { HealthBadge, HEALTH_TONE, StatusDot, StatusPill } from "@/components/common/status";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { useHealthClock } from "@/features/clusters/health-clock";
import { InfrastructureHealth, RecentActivity, WorkloadOverview } from "./overview-sections";
import { StorageOverview } from "./storage-overview";
import { ClusterHealthSection } from "@/features/dashboard/cluster-health";
import { OperationsTable } from "@/features/operations/operations-table";
import { SelfCheckButton } from "@/features/operations/self-check-button";
import {
  useClusters,
  useDistributions,
  useOperations,
  useProviders,
  useReadiness,
  useSystemInfo,
} from "@/lib/api/hooks";
import { formatRelative, humanize } from "@/lib/format";

const COMPONENT_LABELS: Record<string, string> = {
  database: "PostgreSQL",
  redis: "Redis",
  workers: "Orchestration workers",
  secret_store: "Credential encryption",
};

function PlatformHealthCard() {
  const readiness = useReadiness();
  const now = useHealthClock();
  const at = Date.parse(readiness.data?.checked_at ?? "");
  const fresh = !readiness.isError && Number.isFinite(at) && at <= now + 5000 && now - at <= 180000;
  return (
    <Card className="lg:col-span-2">
      <CardHeader>
        <div className="flex items-center justify-between gap-2">
          <div>
            <CardTitle>Platform health</CardTitle>
            <CardDescription>
              Management plane dependencies
              {readiness.data && ` · checked ${formatRelative(readiness.data.checked_at)}`}
            </CardDescription>
          </div>
          {readiness.data && (fresh ? <HealthBadge status={readiness.data.status} /> : <StatusPill tone="warning">{readiness.isError ? "Status unavailable" : "Status stale or unknown"}</StatusPill>)}
        </div>
      </CardHeader>
      <CardContent>
        {readiness.isLoading && <TableSkeleton rows={4} columns={2} />}
        {readiness.isError && (
          <ErrorState
            title="Platform API unreachable"
            error={readiness.error}
            onRetry={() => readiness.refetch()}
          />
        )}
        {readiness.data && (
          <ul className="divide-y divide-border/60">
            {!fresh && <li className="py-2 text-xs text-amber-300">Last known component results; current platform health is unavailable.</li>}
            {readiness.data.components.map((component) => (
              <li key={component.name} className="flex items-start justify-between gap-4 py-2.5">
                <div className="flex gap-3">
                  <span className="mt-1.5">
                    <StatusDot tone={fresh ? HEALTH_TONE[component.status] : "neutral"} />
                  </span>
                  <div>
                    <p className="text-sm font-medium">{COMPONENT_LABELS[component.name] ?? humanize(component.name)}</p>
                    <p className="text-xs text-muted-foreground">{component.message}</p>
                  </div>
                </div>
                {component.latency_ms !== null && (
                  <span className="shrink-0 font-mono text-xs text-muted-foreground">{component.latency_ms} ms</span>
                )}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

function StatCard({
  title,
  icon: Icon,
  value,
  detail,
  href,
  loading,
}: {
  title: string;
  icon: React.ComponentType<{ className?: string }>;
  value: React.ReactNode;
  detail: React.ReactNode;
  href: string;
  loading?: boolean;
}) {
  return (
    <Link href={href} className="group">
      <Card className="h-full transition-colors group-hover:border-foreground/20">
        <CardHeader>
          <CardDescription className="flex items-center gap-2">
            <Icon className="size-4" /> {title}
          </CardDescription>
          {loading ? <Skeleton className="h-8 w-16" /> : <CardTitle className="text-2xl tabular-nums">{value}</CardTitle>}
          <p className="text-xs text-muted-foreground">{detail}</p>
        </CardHeader>
      </Card>
    </Link>
  );
}

function SummaryCards() {
  const now = useHealthClock();
  const clusters = useClusters();
  const providers = useProviders();
  const distributions = useDistributions();
  const active = useOperations({ active: true, limit: 1 });
  const implemented = (items?: { implementation_status: string }[]) =>
    items?.filter((i) => i.implementation_status !== "planned").length ?? 0;

  return (
    <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
      <StatCard
        title="Clusters"
        icon={Boxes}
        href="/kubernetes/clusters"
        loading={clusters.isLoading}
        value={clusters.isError || now - clusters.dataUpdatedAt > 180000 ? "—" : clusters.data?.length ?? "—"}
        detail={clusters.isLoading ? "Loading registered clusters…" : clusters.isError || now - clusters.dataUpdatedAt > 180000 ? "Cluster inventory unavailable or stale" : `Registered · read ${formatRelative(new Date(clusters.dataUpdatedAt).toISOString())}`}
      />
      <StatCard
        title="Active operations"
        icon={Workflow}
        href="/operations"
        loading={active.isLoading}
        value={active.isError || now - active.dataUpdatedAt > 180000 ? "—" : active.data?.total ?? "—"}
        detail={active.isLoading ? "Loading operations…" : active.isError || now - active.dataUpdatedAt > 180000 ? "Operation inventory unavailable or stale" : `Queued/running · read ${formatRelative(new Date(active.dataUpdatedAt).toISOString())}`}
      />
      <StatCard
        title="Provider catalog"
        icon={Server}
        href="/infrastructure/providers"
        loading={providers.isLoading}
        value={!providers.isError && providers.data ? `${implemented(providers.data)} / ${providers.data.length}` : "—"}
        detail="Implemented / catalogued"
      />
      <StatCard
        title="Distribution catalog"
        icon={Cpu}
        href="/kubernetes/distributions"
        loading={distributions.isLoading}
        value={!distributions.isError && distributions.data ? `${implemented(distributions.data)} / ${distributions.data.length}` : "—"}
        detail="Implemented / catalogued"
      />
    </div>
  );
}

function SystemCard() {
  const info = useSystemInfo();
  const rows: [string, string | undefined][] = [
    ["Version", info.data?.version],
    ["Environment", info.data?.environment],
    ["Authentication", info.data?.auth_mode === "dev" ? "Development (local admin)" : info.data?.auth_mode],
    ["Execution backend", info.data?.orchestration_mode],
    ["Credential encryption", info.data && `${info.data.secret_backend} · key ${info.data.secret_primary_key_id}`],
  ];
  return (
    <Card>
      <CardHeader>
        <CardTitle>Management plane</CardTitle>
        <CardDescription>Runs independently of every managed cluster</CardDescription>
      </CardHeader>
      <CardContent>
        {info.isError ? (
          <ErrorState error={info.error} onRetry={() => info.refetch()} />
        ) : (
          <dl className="space-y-2 text-sm">
            {rows.map(([label, value]) => (
              <div key={label} className="flex justify-between gap-4">
                <dt className="text-muted-foreground">{label}</dt>
                <dd className="truncate text-right font-medium">{value ?? <Skeleton className="h-4 w-20" />}</dd>
              </div>
            ))}
          </dl>
        )}
      </CardContent>
    </Card>
  );
}

function RecentOperations({ active = false }: { active?: boolean }) {
  const operations = useOperations({ active: active || undefined, limit: active ? 5 : 8 });
  const now = useHealthClock();
  const fresh = operations.dataUpdatedAt > 0 && now - operations.dataUpdatedAt <= 180000;
  return (
    <Section
      title={active ? "Active operations" : "Recent operations"}
      description={active ? "Queued and running work in the current access context." : "Recent orchestration history in the current access context."}
      actions={
        <Button asChild variant="ghost" size="sm">
          <Link href="/operations">View all</Link>
        </Button>
      }
    >
      <Card className="py-0">
        <CardContent className="px-0">
          {operations.isLoading && (
            <div className="p-4">
              <TableSkeleton rows={3} columns={5} />
            </div>
          )}
          {operations.isError && (
            <div className="p-4">
              <ErrorState error={operations.error} onRetry={() => operations.refetch()} />
            </div>
          )}
          {operations.data?.items.length === 0 && !operations.isError && (
            <EmptyState
              className="m-4"
              icon={Workflow}
              title={active && !fresh ? "Active operation status unknown" : active ? "No active operations at last read" : "No operations returned"}
              description={active && !fresh ? "Refresh to check current work." : active ? "No queued or running work was returned." : "Run the platform self-check to verify the orchestration engine end to end."}
              action={!active && <SelfCheckButton variant="outline" />}
            />
          )}
          <Button variant="outline" size="sm" className="m-3" disabled={operations.isFetching} onClick={() => operations.refetch()}>Refresh {active ? "active operations" : "recent operations"}</Button>
          {operations.data && !operations.isError && <><p className="p-3 text-xs text-muted-foreground">{!fresh && "Last known results · "}Read {now > 0 && formatRelative(new Date(operations.dataUpdatedAt).toISOString())} · {operations.data.items.length} of {operations.data.total} operation(s).</p>{operations.data.items.length > 0 && <OperationsTable operations={operations.data.items} compact />}</>}
        </CardContent>
      </Card>
    </Section>
  );
}

export function Dashboard() {
  return (
    <div className="space-y-8">
      <PageHeader
        title="Overview"
        description="Health of the management platform, infrastructure and clusters."
        actions={<SelfCheckButton />}
      />
      <SummaryCards />
      <div className="grid gap-4 lg:grid-cols-3">
        <PlatformHealthCard />
        <SystemCard />
      </div>
      <InfrastructureHealth />
      <WorkloadOverview />
      <ClusterHealthSection />
      <StorageOverview />
      <RecentOperations active />
      <RecentActivity />
      <RecentOperations />
    </div>
  );
}

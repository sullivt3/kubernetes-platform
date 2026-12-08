"use client";

import Link from "next/link";
import { useCan } from "@/components/providers/auth";
import { ErrorState, EmptyState, Section } from "@/components/common/page";
import { StatusPill } from "@/components/common/status";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { useAuditEvents, useClusters, useMachines } from "@/lib/api/hooks";
import { formatRelative, humanize } from "@/lib/format";
import { useHealthClock } from "@/features/clusters/health-clock";
import { machineStatus, workloadSummary } from "./presentation";

export function InfrastructureHealth() {
  const query = useMachines();
  const now = useHealthClock();
  const rows = query.data ?? [];
  const groups = ["reachable", "unreachable", "unknown", "not_probed"] as const;
  return <Section title="Registered infrastructure health" description="Saved SSH liveness checks in the current access context. Power state and Kubernetes readiness are separate.">
    <Card><CardContent className="space-y-3">
      {query.isLoading && <Skeleton className="h-24" />}
      {query.isError && <ErrorState error={query.error} onRetry={() => query.refetch()} />}
      {query.data && !query.isError && <>
        <p className="text-xs text-muted-foreground">{now - query.dataUpdatedAt > 180000 ? "Last known inventory" : "Inventory"} read {now > 0 && formatRelative(new Date(query.dataUpdatedAt).toISOString())}.</p>
        {!rows.length ? <EmptyState title="No machines returned" description="The latest inventory read contains no registered machines. Register machines to see SSH observations." /> : <>
          <div className="flex flex-wrap gap-3">{groups.map((state) => <StatusPill key={state} tone={state === "reachable" ? "success" : state === "unreachable" ? "warning" : "neutral"}>{humanize(state)}: {rows.filter((m) => machineStatus(m, now) === state).length}</StatusPill>)}</div>
          <ul className="divide-y divide-border">{rows.slice(0, 8).map((m) => { const status = machineStatus(m, now); return <li key={m.id} className="flex flex-wrap justify-between gap-2 py-2 text-sm"><span>{m.name} · {m.cluster_name ?? "unassigned"}</span><span>{humanize(status)} · {m.connectivity_checked_at ? `last check ${formatRelative(m.connectivity_checked_at)}` : "never checked"}</span></li>; })}</ul>
          <p className="text-xs text-muted-foreground">Showing {Math.min(8, rows.length)} of {rows.length} registered machines. Unknown includes stale checks; unprobed lifecycle states are separate.</p>
        </>}
      </>}
      <div className="flex gap-2"><Button variant="outline" size="sm" onClick={() => query.refetch()} disabled={query.isFetching}>Refresh infrastructure</Button><Button asChild variant="ghost" size="sm"><Link href="/infrastructure/machines">Open machine inventory</Link></Button></div>
    </CardContent></Card>
  </Section>;
}

export function WorkloadOverview() {
  const query = useClusters();
  const summary = workloadSummary(query.data ?? [], useHealthClock());
  return <Section title="Workload overview" description="Pod observations across authorized registrations; repeated registrations can count the same underlying cluster more than once.">
    <Card><CardContent className="space-y-3">
      {query.isLoading && <Skeleton className="h-20" />}
      {query.isError && <ErrorState error={query.error} onRetry={() => query.refetch()} />}
      {query.data && !query.isError && <>
        {!summary.total ? <p>No registered clusters.</p> : <>
          <p className="text-lg">{summary.running === null ? "Unavailable" : `${summary.partial ? "≥" : ""}${summary.running} running Pods`} · {summary.problems === null ? "Problem count unavailable" : `${summary.partial ? "≥" : ""}${summary.problems} problem Pods`}</p>
          <p className="text-xs text-muted-foreground">Current observations: {summary.covered}/{summary.total} registrations. Stale, unknown and unavailable registrations are excluded.{summary.partial && " Partial Pod inventories give lower bounds."}</p>
          <ul className="flex flex-wrap gap-3 text-sm">{query.data.map((c) => <li key={c.id}><Link className="underline" href={`/kubernetes/clusters/${c.id}?tab=pods`}>{c.name} Pods</Link></li>)}</ul>
        </>}
      </>}
    </CardContent></Card>
  </Section>;
}

export function RecentActivity() {
  const allowed = useCan("audit.read");
  const events = useAuditEvents({ limit: 8, offset: 0 }, allowed);
  const now = useHealthClock();
  return <Section title="Recent activity" description="Latest audit events visible in the current access context."><Card><CardContent className="space-y-3">
    {!allowed ? <p className="text-sm text-muted-foreground">Audit activity requires audit-read permission. Recent operations remain available below.</p> : <>
      {events.isLoading && <Skeleton className="h-24" />}
      {events.isError && <ErrorState error={events.error} onRetry={() => events.refetch()} />}
      {events.data && !events.isError && <><p className="text-xs text-muted-foreground">Read {now > 0 && formatRelative(new Date(events.dataUpdatedAt).toISOString())} · showing {events.data.items.length} of {events.data.total} events.</p>{!events.data.items.length ? <p>No audit activity.</p> : <ul className="divide-y divide-border">{events.data.items.map((event) => <li className="py-2 text-sm" key={event.id}><span className="font-medium">{event.action}</span> · {event.resource_name ?? event.resource_type} · {event.outcome}<p className="text-xs text-muted-foreground">{formatRelative(event.occurred_at)}</p></li>)}</ul>}</>}
      <Button variant="outline" size="sm" onClick={() => events.refetch()} disabled={events.isFetching}>Refresh activity</Button><Button asChild variant="ghost" size="sm"><Link href="/administration/audit-log">Open audit history</Link></Button>
    </>}
  </CardContent></Card></Section>;
}

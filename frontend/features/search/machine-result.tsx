"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { ErrorState, PageHeader } from "@/components/common/page";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, apiRequest } from "@/lib/api/client";
import type { Machine } from "@/lib/api/types";
import { formatRelative } from "@/lib/format";
import {
  InspectionCell,
  LifecycleCell,
  LivenessCell,
  MachineDetails,
  NodeCell,
  PowerCell,
  useMachineActions,
  useNow,
} from "@/features/infrastructure/machines";
import { useProviders } from "@/lib/api/hooks";

export function MachineResult({ id }: { id: string }) {
  const query = useQuery({
    queryKey: ["machines", id],
    queryFn: ({ signal }) => apiRequest<Machine>(`/machines/${encodeURIComponent(id)}`, { signal }),
    retry: false,
    refetchInterval: 10000,
  });
  const providers = useProviders();
  const now = useNow();
  const router = useRouter();
  // Same actions and rules as the machine list; after removal there is nothing left to show here.
  const actions = useMachineActions({ onRemoved: () => router.push("/infrastructure/machines") });
  const machine = query.data;
  const status = query.error instanceof ApiError ? query.error.status : null;
  const controlsPower = Boolean(
    machine && providers.data?.find((p) => p.type === machine.provider_type)?.capabilities.includes("power"),
  );
  return (
    <div className="space-y-4">
      <Link className="text-sm underline" href={machine ? `/infrastructure/machines?machine=${machine.id}` : "/infrastructure/machines"}>
        Open in machine inventory
      </Link>
      {query.isLoading ? (
        <Skeleton className="h-64" />
      ) : !machine && status === 404 ? (
        <ErrorState
          title="Machine not found"
          error={new Error("This machine was removed or destroyed, or it is not in the current organization or project.")}
        />
      ) : !machine && status === 403 ? (
        <ErrorState title="Access denied" error={new Error("Your role here does not include reading infrastructure.")} />
      ) : !machine ? (
        <ErrorState title="Machine unavailable" error={query.error} onRetry={() => query.refetch()} />
      ) : (
        <>
          {query.isError && (
            <div role="status" className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-3 text-sm">
              <p className="font-medium text-amber-300">
                {status === 404 ? "This machine is no longer in the inventory" : `Showing the last copy loaded ${formatRelative(new Date(query.dataUpdatedAt).toISOString())}`}
              </p>
              <p className="text-muted-foreground">
                {status === 404 ? "It was removed or destroyed since this page loaded. The details below are the last known copy." : `Refreshing failed: ${query.error.message}.`}
              </p>
            </div>
          )}
          <PageHeader
            title={`Machine ${machine.name}`}
            description="Saved inventory record. Each state below has its own source and time."
            actions={status === 404 ? null : actions.menu(machine)}
          />
          <dl className="grid gap-4 rounded-lg border p-4 sm:grid-cols-2 lg:grid-cols-5">
            {([
              ["Lifecycle", <LifecycleCell key="l" machine={machine} />],
              ["Inspection", <InspectionCell key="i" machine={machine} />],
              ["SSH liveness", <LivenessCell key="s" machine={machine} now={now} />],
              ["Power", <PowerCell key="p" machine={machine} controlsPower={controlsPower} />],
              ["Kubernetes node", <NodeCell key="n" machine={machine} />],
            ] as const).map(([label, cell]) => (
              <div key={label}>
                <dt className="mb-1 text-xs font-medium tracking-wide text-muted-foreground uppercase">{label}</dt>
                <dd>{cell}</dd>
              </div>
            ))}
          </dl>
          <MachineDetails machine={machine} />
        </>
      )}
      {actions.dialogs}
    </div>
  );
}

"use client";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ErrorState, PageHeader } from "@/components/common/page";
import { Skeleton } from "@/components/ui/skeleton";
import { apiRequest } from "@/lib/api/client";
import type { Machine } from "@/lib/api/types";
import { MachineDetails } from "@/features/infrastructure/machines";
export function MachineResult({ id }: { id: string }) {
  const query = useQuery({ queryKey: ["machines", id], queryFn: ({ signal }) => apiRequest<Machine>(`/machines/${encodeURIComponent(id)}`, { signal }), retry: false, refetchInterval: 10000 });
  return <div className="space-y-4"><Link className="text-sm underline" href="/infrastructure/machines">Open machine inventory</Link>
    {query.isLoading ? <Skeleton className="h-64" /> : query.isError ? <ErrorState title="Machine unavailable" error={query.error} onRetry={() => query.refetch()} /> : query.data && <><PageHeader title={`Machine ${query.data.name}`} description={`Saved inventory read. Lifecycle: ${query.data.lifecycle_state}; SSH connectivity: ${query.data.connectivity_status}.`} /><MachineDetails machine={query.data} /></>}
  </div>;
}

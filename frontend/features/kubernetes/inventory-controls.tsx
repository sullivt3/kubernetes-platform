"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { InventoryCoverage } from "@/lib/api/kube";
import { formatRelative } from "@/lib/format";
import { inventoryFilters, updatedInventoryFilters } from "./inventory-state";
import { useHealthClock } from "@/features/clusters/health-clock";

export function useInventoryFilters(clusterId: string) {
  const pathname = usePathname();
  const router = useRouter();
  const search = useSearchParams();
  const pinned = pathname === `/kubernetes/clusters/${clusterId}`;
  const filters = inventoryFilters(new URLSearchParams(search.toString()), clusterId, pinned);
  const set = (values: Record<string, string | boolean>) => {
    const query = updatedInventoryFilters(new URLSearchParams(search.toString()), clusterId, pinned, values);
    router.replace(`${pathname}?${query}`, { scroll: false });
  };
  return { ...filters, set };
}

export function InventoryNotice({ coverage, label, refreshing, onRefresh }: { coverage?: InventoryCoverage; label: string; refreshing?: boolean; onRefresh: () => void }) {
  const now = useHealthClock();
  return <div className="mb-3 flex flex-wrap items-start justify-between gap-2 text-xs text-muted-foreground">
    <div role="status">
      <p>Latest {label} read{coverage?.observed_at && now > 0 && ` · ${formatRelative(coverage.observed_at)}`}. Counts use returned objects; separate views can reflect different read times.</p>
      {coverage?.partial && <div className="mt-1 text-amber-300"><p>Partial coverage: counts from truncated inventories are lower bounds.</p>{Object.entries(coverage.sources).filter(([, value]) => !["complete", "available"].includes(value.state)).map(([name, value]) => <p key={name}>{name}: {value.message ?? (value.truncated ? "inventory incomplete or display limit reached" : value.state)}</p>)}</div>}
    </div>
    <Button variant="outline" size="sm" disabled={refreshing} aria-label={`Refresh ${label}`} onClick={onRefresh}><RefreshCw className={refreshing ? "animate-spin" : undefined} /> Refresh</Button>
  </div>;
}

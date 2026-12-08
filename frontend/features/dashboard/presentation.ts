import type { ClusterSummary, Machine } from "@/lib/api/types";
import type { ResourceUsage } from "@/lib/api/kube";
import { clusterObservation } from "@/features/clusters/health-status";

export function measuredUsage(usage: ResourceUsage, kind: "cpu" | "memory", now: number) {
  const value = kind === "cpu" ? usage.used_m : usage.used_bytes;
  const at = Date.parse(usage.measured_at ?? "");
  return value != null && Number.isFinite(value) && value >= 0 && Number.isFinite(at) && at <= now + 5000 && now - at <= 180000 ? value : null;
}

export function machineStatus(machine: Pick<Machine, "lifecycle_state" | "connectivity_status" | "connectivity_checked_at" | "connectivity_stale_after_seconds">, now: number) {
  if (["deleted", "deprovisioning", "provisioning"].includes(machine.lifecycle_state)) return "not_probed";
  const at = Date.parse(machine.connectivity_checked_at ?? "");
  return Number.isFinite(at) && at <= now + 5000 && now - at <= (machine.connectivity_stale_after_seconds ?? 90) * 1000 ? machine.connectivity_status : "unknown";
}

export function workloadSummary(clusters: ClusterSummary[], now: number) {
  const current = clusters.filter((c) => c.health && clusterObservation(c, now) === "current");
  return { covered: current.length, total: clusters.length, partial: current.some((c) => c.health?.pods_truncated),
    running: current.length ? current.reduce((n, c) => n + c.health!.pods.running, 0) : null,
    problems: current.length ? current.reduce((n, c) => n + c.health!.pods.problems, 0) : null };
}

export function storageSample(samples: [number, number | null][], now: number, expectedEnd?: number) {
  const valid = samples.filter(([at, value]) => Number.isFinite(at) && value != null && Number.isFinite(value) && value >= 0 && value <= 100 && at * 1000 <= now + 5000).sort((a, b) => b[0] - a[0]);
  const last = valid[0];
  return last ? { value: last[1]!, at: last[0] * 1000, stale: now - last[0] * 1000 > 180000 || (expectedEnd !== undefined && last[0] < expectedEnd) } : null;
}

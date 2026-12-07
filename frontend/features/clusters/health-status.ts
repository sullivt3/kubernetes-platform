import type { ClusterSummary, HealthObservation } from "@/lib/api/types";

export function observationState(observation: HealthObservation | undefined, observedAt: string | null | undefined, hasData: boolean, failed: boolean, now: number) {
  if (failed || observation?.state === "unavailable") return "unavailable";
  if (observation?.state === "unknown") return "unknown";
  const at = Date.parse(observation?.observed_at ?? observedAt ?? "");
  if (!hasData || !Number.isFinite(at) || at > now) return "unknown";
  if (observation?.state === "stale" || now - at > (observation?.stale_after_seconds ?? 180) * 1000) return "stale";
  return "current";
}

export function clusterObservation(cluster: Pick<ClusterSummary, "health" | "observed_at" | "health_error" | "health_observation">, now: number) {
  return observationState(cluster.health_observation, cluster.observed_at, Boolean(cluster.health), Boolean(cluster.health_error), now);
}

export const OBSERVATION_LABEL = { current: "Current observation", stale: "Stale observation", unknown: "Health unknown", unavailable: "Health unavailable" } as const;

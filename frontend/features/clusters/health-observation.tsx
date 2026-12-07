"use client";

import type { ClusterSummary, HealthObservation } from "@/lib/api/types";
import { formatRelative } from "@/lib/format";
import { useHealthClock } from "./health-clock";
import { observationState, OBSERVATION_LABEL } from "./health-status";

export function HealthObservationNotice({ observation, observedAt, hasData, error }: { observation?: HealthObservation; observedAt?: string | null; hasData: boolean; error?: ClusterSummary["health_error"] }) {
  const state = observationState(observation, observedAt, hasData, Boolean(error), useHealthClock());
  const at = observation?.observed_at ?? observedAt;
  return <div className="space-y-1 text-xs text-muted-foreground" role="status">
    <p className={state === "current" ? undefined : "text-amber-300"}>{OBSERVATION_LABEL[state]} · {observation?.source === "live" ? "Live request" : "Stored observation"}{at && Number.isFinite(Date.parse(at)) && ` · ${state === "current" ? "observed" : "last known"} ${formatRelative(at)}`}</p>
    {state !== "current" && hasData && <p>Retained figures are last known data, not current health.</p>}
    {state === "unknown" && !hasData && <p>Waiting for a successful health observation.</p>}
    {observation?.last_attempt_at && Number.isFinite(Date.parse(observation.last_attempt_at)) && <p>Last health attempt {formatRelative(observation.last_attempt_at)}</p>}
    {error && <p>{["credentials_updated", "connection_updated"].includes(error.code) ? "Connection verification needed" : error.category === "permission" ? "Kubernetes permission denied" : error.category === "tls" ? "TLS verification failed" : error.category === "authentication" ? "Authentication failed" : "Latest check failed"}: {error.message}</p>}
  </div>;
}

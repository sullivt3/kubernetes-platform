import { describe, expect, it } from "vitest";
import { observationState } from "@/features/clusters/health-status";
import type { HealthObservation } from "@/lib/api/types";

const at = Date.parse("2026-12-07T16:00:00Z");
const observation: HealthObservation = { state: "current", source: "stored", observed_at: new Date(at).toISOString(), evaluated_at: new Date(at).toISOString(), age_seconds: 0, stale_after_seconds: 180, last_attempt_at: new Date(at).toISOString() };

describe("health freshness", () => {
  it("ages cached responses without another network response", () => {
    expect(observationState(observation, null, true, false, at + 180000)).toBe("current");
    expect(observationState(observation, null, true, false, at + 180001)).toBe("stale");
  });
  it("never presents failed retained observations as current", () => {
    expect(observationState(observation, null, true, true, at)).toBe("unavailable");
    expect(observationState({ ...observation, state: "unavailable" }, null, true, false, at)).toBe("unavailable");
  });
  it("handles missing, invalid, future and server-unknown observations conservatively", () => {
    for (const value of [null, "invalid", new Date(at + 1000).toISOString()]) expect(observationState(undefined, value, true, false, at)).toBe("unknown");
    expect(observationState(observation, null, false, false, at)).toBe("unknown");
    expect(observationState({ ...observation, state: "unknown" }, null, true, false, at)).toBe("unknown");
  });
  it("does not turn a server-stale response green with a different client clock", () => {
    expect(observationState({ ...observation, state: "stale" }, null, true, false, at)).toBe("stale");
  });
});

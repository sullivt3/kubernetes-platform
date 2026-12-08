import { describe, expect, it } from "vitest";
import { machineStatus, measuredUsage, storageSample, workloadSummary } from "@/features/dashboard/presentation";
import type { ClusterSummary } from "@/lib/api/types";

const now = Date.parse("2026-12-07T18:00:00Z");
describe("dashboard source and coverage rules", () => {
  it("retains real zero but refuses missing/stale/invalid measurements", () => {
    const sample = { used_m: 0, measured_at: new Date(now).toISOString() };
    expect(measuredUsage(sample, "cpu", now)).toBe(0);
    expect(measuredUsage(sample, "cpu", now + 180001)).toBeNull();
    expect(measuredUsage({ used_m: 20 }, "cpu", now)).toBeNull();
    expect(measuredUsage({ ...sample, used_m: NaN }, "cpu", now)).toBeNull();
  });
  it("ages machine liveness with the server policy, independent of power state", () => {
    const machine = { lifecycle_state: "ready", connectivity_status: "reachable", connectivity_checked_at: new Date(now).toISOString(), connectivity_stale_after_seconds: 90, power_state: "running" } as const;
    expect(machineStatus(machine, now)).toBe("reachable");
    expect(machineStatus(machine, now + 90001)).toBe("unknown");
    expect(machineStatus({ ...machine, lifecycle_state: "deleted" }, now)).toBe("not_probed");
  });
  it("excludes failed/stale registrations instead of reporting zero workloads", () => {
    const good = { health: { pods: { running: 4, problems: 1 } }, observed_at: new Date(now).toISOString(), health_error: null } as ClusterSummary;
    const stale = { ...good, observed_at: new Date(now - 181000).toISOString() };
    const result = workloadSummary([good, stale], now);
    expect(result).toMatchObject({ covered: 1, total: 2, running: 4, problems: 1 });
    expect(workloadSummary([stale], now).running).toBeNull();
    expect(workloadSummary([{ ...good, health: { ...good.health!, pods_truncated: true } }], now).partial).toBe(true);
  });
  it("shows filesystem sample identity/time and never invents a storage total", () => {
    expect(storageSample([[now / 1000, null], [now / 1000 - 181, 30]], now)).toMatchObject({ value: 30, stale: true });
    expect(storageSample([[now / 1000, 0]], now)).toMatchObject({ value: 0, stale: false });
    expect(storageSample([[now / 1000 - 30, 12]], now, now / 1000)).toMatchObject({ stale: true });
    expect(storageSample([[now / 1000, 101], [now / 1000, NaN]], now)).toBeNull();
  });
});

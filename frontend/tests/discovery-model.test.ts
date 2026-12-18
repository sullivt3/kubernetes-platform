import { describe, expect, it } from "vitest";

import { countAddresses, estimateProbes, scanView, targetsWith } from "@/features/infrastructure/discovery-model";
import type { NetworkScanResult } from "@/lib/api/types";

describe("probe estimate", () => {
  it("counts addresses as the server does", () => {
    expect(countAddresses("10.0.0.0/24")).toBe(254);
    expect(countAddresses("10.0.0.0/31")).toBe(2);
    expect(countAddresses("10.0.0.7/32")).toBe(1);
    expect(countAddresses("10.0.0.10-40")).toBe(31);
    expect(countAddresses(" 192.168.1.5 ")).toBe(1);
    for (const bad of ["10.0.0.40-10", "10.0.0.1-300", "10.0.0.256", "10.0.0.0/33", "fd00::1", "host"]) {
      expect(countAddresses(bad)).toBeNull();
    }
  });

  it("multiplies by ports and flags scans over the limit", () => {
    expect(estimateProbes(["10.0.0.0/24", "10.0.1.5"], [22, 2222], 8192)).toEqual({
      addresses: 255,
      probes: 510,
      unknown: [],
      tooMany: false,
    });
    const big = estimateProbes(["10.0.0.0/20", "fd00::/120"], [22, 2222, 2200], 8192);
    expect(big).toMatchObject({ addresses: 4094, probes: 12282, unknown: ["fd00::/120"], tooMany: true });
  });
});

describe("scan view", () => {
  const result = (extra: Partial<NetworkScanResult> = {}): NetworkScanResult => ({
    hosts: [{ address: "10.0.0.2", port: 22, banner: "SSH-2.0-OpenSSH_9.9", os_hint: null, hostname: null, registered_as: null }],
    targets: { refused: ["10.0.0.3:22"], timed_out: [], unreachable: [], not_ssh: [], skipped: [] },
    counts: { ssh: 1, refused: 1 },
    scanned: 2,
    total: 2,
    complete: true,
    ranges: ["10.0.0.2-3"],
    ports: [22],
    ...extra,
  });

  it("labels a stopped scan with results as partial, not empty", () => {
    expect(scanView({ status: "succeeded", result: result(), progress: 1 }).state).toBe("succeeded");
    const cancelled = scanView({
      status: "cancelled",
      progress: 0.2,
      result: result({ complete: false, stopped: "cancelled", scanned: 8, total: 40 }),
    });
    expect(cancelled).toMatchObject({ state: "partial", probed: 8, total: 40 });
    expect(scanView({ status: "cancelled", result: null, progress: 0 }).state).toBe("cancelled_early");
    expect(scanView({ status: "running", result: null, progress: 0.5 }).state).toBe("running");
    expect(scanView({ status: "cancelling", result: null, progress: 0.5 }).state).toBe("running");
    expect(scanView({ status: "failed", result: null, progress: 0 }).state).toBe("failed");
  });

  it("reads scans made before outcomes were recorded", () => {
    const old = { hosts: result().hosts, scanned: 254, ranges: ["10.0.0.0/24"], ports: [22] };
    expect(scanView({ status: "succeeded", result: old, progress: 1 })).toMatchObject({
      state: "succeeded",
      total: null,
      counts: { ssh: 1 },
    });
    expect(targetsWith(old, "refused")).toEqual([]);
  });

  it("lists the targets of each outcome", () => {
    expect(targetsWith(result(), "ssh")).toEqual(["10.0.0.2:22"]);
    expect(targetsWith(result(), "refused")).toEqual(["10.0.0.3:22"]);
    expect(targetsWith(null, "ssh")).toEqual([]);
  });
});

describe("page access", () => {
  it("lets readers see scans but keeps provisioning for writers", async () => {
    const { pagePermission } = await import("@/lib/api/identity");
    expect(pagePermission("/infrastructure/discovery")).toBe("infrastructure.read");
    expect(pagePermission("/infrastructure/provisioning")).toBe("infrastructure.write");
  });
});

import { describe, expect, it } from "vitest";

import type { Machine } from "@/lib/api/types";
import {
  UNASSIGNED,
  distinctOptions,
  filterMachines,
  hasFilters,
  inspectionFact,
  livenessFact,
  machineInventoryState,
  normalizeFingerprint,
  powerFact,
  selectionState,
  updateMachineInventory,
} from "@/features/infrastructure/machine-inventory";

function machine(overrides: Partial<Machine> = {}): Machine {
  return {
    id: "m1", name: "cp-1", lifecycle_state: "ready", connectivity_status: "reachable",
    connectivity_stale_after_seconds: 90, connectivity_checked_at: "2026-12-15T10:00:00Z", connectivity_error: null,
    last_seen_at: null, ssh_host: "10.0.0.11", ssh_port: 22, ssh_username: "root", access_credential_id: "c1",
    host_key_fingerprint: "SHA256:x", addresses: [{ type: "primary", address: "10.0.0.11" }],
    os_info: { pretty_name: "Fedora Linux 44" }, hardware: {}, checks: [], labels: {}, last_error: null,
    inspected_at: null, created_at: "2026-12-01T00:00:00Z", provider_connection_id: "conn-ssh", external_id: "10.0.0.11:22",
    power_state: "unknown", provisioned: false, requested_spec: {}, provider_metadata: {}, connection_name: "Linux servers (SSH)",
    provider_type: "ssh", cluster_id: null, cluster_name: null, cluster_role: null, ...overrides,
  };
}
const empty = machineInventoryState(new URLSearchParams()).filters;

describe("machine inventory URL state", () => {
  it("reads filters and the selected machine from the query", () => {
    const state = machineInventoryState(new URLSearchParams("q=cp&lifecycle=ready&machine=m1&other=x"));
    expect(state.filters).toEqual({ ...empty, q: "cp", lifecycle: "ready" });
    expect(state.selected).toBe("m1");
    expect(hasFilters(state.filters)).toBe(true);
    expect(hasFilters(empty)).toBe(false);
  });

  it("sets and clears values without touching unrelated parameters", () => {
    const next = updateMachineInventory(new URLSearchParams("q=cp&keep=1"), { q: null, cluster: UNASSIGNED, machine: "m2" });
    expect(next.toString()).toBe("keep=1&cluster=unassigned&machine=m2");
  });
});

describe("filtering", () => {
  const list = [
    machine(),
    machine({ id: "m2", name: "worker-1", ssh_host: "10.0.0.12", addresses: [], cluster_id: "k1", cluster_name: "prod", connectivity_status: "unreachable" }),
    machine({ id: "m3", name: "vm-1", provider_type: "local", provider_connection_id: "conn-local", connection_name: "Docker", lifecycle_state: "error" }),
  ];
  const ids = (filters: Partial<typeof empty>) => filterMachines(list, { ...empty, ...filters }).map((m) => m.id);

  it("matches each filter on its own field", () => {
    expect(ids({ q: "10.0.0.12" })).toEqual(["m2"]);
    expect(ids({ q: "FEDORA" })).toEqual(["m1", "m2", "m3"]);
    expect(ids({ provider: "local" })).toEqual(["m3"]);
    expect(ids({ lifecycle: "error" })).toEqual(["m3"]);
    expect(ids({ connectivity: "unreachable" })).toEqual(["m2"]);
    expect(ids({ cluster: "k1" })).toEqual(["m2"]);
    expect(ids({ cluster: UNASSIGNED })).toEqual(["m1", "m3"]);
    expect(ids({ connection: "conn-local" })).toEqual(["m3"]);
    expect(ids({ provider: "ssh", cluster: UNASSIGNED })).toEqual(["m1"]);
  });

  it("builds filter options from the inventory", () => {
    expect(distinctOptions(list)).toEqual({
      providers: ["local", "ssh"],
      clusters: [["k1", "prod"]],
      connections: [["conn-local", "Docker"], ["conn-ssh", "Linux servers (SSH)"]],
    });
  });
});

describe("selection", () => {
  const all = [machine(), machine({ id: "m2" })];
  it("reports a selected machine as visible, hidden by filters, or missing, never another one", () => {
    expect(selectionState(all, all, null)).toBe("none");
    expect(selectionState(undefined, [], "m1")).toBe("loading");
    expect(selectionState(all, all, "m2")).toBe("visible");
    expect(selectionState(all, [all[0]], "m2")).toBe("hidden");
    expect(selectionState(all, all, "gone")).toBe("missing");
  });
});

describe("separate machine facts", () => {
  const checked = Date.parse("2026-12-15T10:00:00Z");
  it("treats an SSH check older than its window as unknown", () => {
    expect(livenessFact(machine(), checked + 30_000)).toEqual({ state: "reachable", stale: false, checkedAt: "2026-12-15T10:00:00Z" });
    expect(livenessFact(machine(), checked + 91_000)).toMatchObject({ state: "unknown", stale: true });
    expect(livenessFact(machine({ connectivity_checked_at: null }), checked)).toMatchObject({ state: "unknown", stale: false });
    expect(livenessFact(machine({ connectivity_status: "unreachable" }), checked)).toMatchObject({ state: "unreachable" });
  });

  it("summarizes inspection checks with their own time", () => {
    expect(inspectionFact(machine()).state).toBe("not_inspected");
    const check = (status: "pass" | "warn" | "fail") => ({ key: status, label: status, status, message: "" });
    const inspected = { inspected_at: "2026-12-15T09:00:00Z" };
    expect(inspectionFact(machine({ ...inspected, checks: [check("pass")] }))).toMatchObject({ state: "pass", pass: 1 });
    expect(inspectionFact(machine({ ...inspected, checks: [check("pass"), check("warn")] })).state).toBe("warn");
    expect(inspectionFact(machine({ ...inspected, checks: [check("warn"), check("fail")] }))).toMatchObject({ state: "fail", fail: 1, warn: 1 });
  });

  it("only reports power for providers that control it", () => {
    expect(powerFact(machine({ power_state: "running" }), false)).toEqual({ state: "not_managed", observedAt: null });
    const at = "2026-12-15T09:30:00Z";
    expect(powerFact(machine({ power_state: "stopped", power_observed_at: at }), true)).toEqual({ state: "stopped", observedAt: at });
    // A state with no provider report behind it is not claimed.
    expect(powerFact(machine({ power_state: "running", power_observed_at: null }), true)).toEqual({ state: "unknown", observedAt: null });
  });
});

describe("SSH trust", () => {
  const checked = Date.parse("2026-12-15T10:00:00Z");
  it("keeps a changed host key and a refused login as their own states", () => {
    expect(livenessFact(machine({ connectivity_status: "host_key_changed" }), checked).state).toBe("host_key_changed");
    expect(livenessFact(machine({ connectivity_status: "auth_failed" }), checked).state).toBe("auth_failed");
    const ids = filterMachines(
      [machine(), machine({ id: "m2", connectivity_status: "host_key_changed" })],
      { ...machineInventoryState(new URLSearchParams()).filters, connectivity: "host_key_changed" },
    ).map((m) => m.id);
    expect(ids).toEqual(["m2"]);
  });

  it("normalizes ssh-keygen fingerprints and rejects other forms", () => {
    expect(normalizeFingerprint(" sha256:AbC+/9= ")).toBe("SHA256:AbC+/9");
    expect(normalizeFingerprint("MD5:16:27:ac")).toBeNull();
    expect(normalizeFingerprint("SHA256:")).toBeNull();
    expect(normalizeFingerprint("SHA256:has spaces")).toBeNull();
  });
});

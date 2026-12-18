import { describe, expect, it } from "vitest";

import {
  changedIdentity,
  connectionState,
  FAILURE_EXPLANATION,
  lockedFields,
  TLS_LABEL,
} from "@/features/infrastructure/connection-model";
import type { ProviderConnection } from "@/lib/api/types";

const run = (status: string) => ({
  operation_id: "op",
  status: status as NonNullable<ProviderConnection["validation"]>["status"],
  created_at: "2026-12-18T00:00:00Z",
  finished_at: null,
});

describe("connection status", () => {
  it("spins only while a validation operation is actually running", () => {
    expect(connectionState({ status: "unknown", validation: run("running") })).toBe("validating");
    expect(connectionState({ status: "connected", validation: run("queued") })).toBe("validating");
    expect(connectionState({ status: "connected", validation: run("succeeded") })).toBe("connected");
    expect(connectionState({ status: "error", validation: run("failed") })).toBe("failed");
  });

  it("says a connection was never validated instead of pretending to validate it", () => {
    expect(connectionState({ status: "unknown", validation: null })).toBe("not_validated");
    expect(connectionState({ status: "unknown", validation: run("cancelled") })).toBe("not_validated");
  });

  it("explains every failure code and labels every TLS mode", () => {
    for (const code of ["auth_failed", "tls_failed", "unreachable", "rejected", "identity_changed", "failed"] as const) {
      expect(FAILURE_EXPLANATION[code].label).toBeTruthy();
      expect(FAILURE_EXPLANATION[code].hint.length).toBeGreaterThan(40);
    }
    expect(TLS_LABEL.not_verified.tone).toBe("warning");
    expect(TLS_LABEL.pinned.label).toBe("Pinned certificate");
  });
});

describe("identity fields", () => {
  const connection = {
    identity_fields: ["api_url", "node"],
    config: { api_url: "https://pve.lab:8006/", node: "pve1", template_vmid: 9000 },
    machine_count: 0,
  };

  it("are locked only while machines belong to the connection", () => {
    expect(lockedFields(connection)).toEqual([]);
    expect(lockedFields({ ...connection, machine_count: 2 })).toEqual(["api_url", "node"]);
  });

  it("detects which identity fields an edit changes", () => {
    expect(changedIdentity(connection, { ...connection.config, template_vmid: 9001 })).toEqual([]);
    expect(changedIdentity(connection, { ...connection.config, node: "pve2" })).toEqual(["node"]);
    expect(changedIdentity(connection, { template_vmid: 9000 })).toEqual(["api_url", "node"]);
  });
});

import { describe, expect, it } from "vitest";

import {
  CREDENTIAL_FILTERS,
  credentialStatus,
  filterCredentials,
  parseFilter,
  revalidatable,
  revalidationSummary,
  usageCountText,
  usageHref,
} from "@/features/security/credential-usage";
import type { Credential, CredentialUsage } from "@/lib/api/types";

function credential(name: string, usage: Credential["usage"]): Credential {
  return {
    id: name, name, kind: "ssh_private_key", description: null, public_metadata: {}, secret_backend: "fernet",
    key_id: "k1", project_id: null, created_at: "2026-12-15T10:00:00Z", updated_at: "2026-12-15T10:00:00Z",
    rotated_at: null, last_used_at: null, usage,
  };
}

function usage(overrides: Partial<CredentialUsage>): CredentialUsage {
  return {
    kind: "machine", id: "m1", name: "cp-1", project_id: null, state: "ok", message: null, checked_at: null,
    revalidatable: true, cluster_id: null, cluster_name: null, ...overrides,
  };
}

const unused = credential("unused", { total: 0, failing: 0, needs_check: 0 });
const healthy = credential("healthy", { total: 2, failing: 0, needs_check: 0 });
const refused = credential("refused", { total: 2, failing: 1, needs_check: 1 });
const rotated = credential("rotated", { total: 1, failing: 0, needs_check: 1 });
const legacy = credential("legacy", null);

describe("credential usage", () => {
  it("derives one status per credential, refusals first", () => {
    expect([unused, healthy, refused, rotated, legacy].map(credentialStatus)).toEqual([
      "unused", "in_use", "failing", "needs_check", "unknown",
    ]);
  });

  it("filters by usage and health", () => {
    const all = [unused, healthy, refused, rotated, legacy];
    const names = (filter: (typeof CREDENTIAL_FILTERS)[number]) => filterCredentials(all, filter).map((c) => c.name);
    expect(names("all")).toEqual(["unused", "healthy", "refused", "rotated", "legacy"]);
    expect(names("in_use")).toEqual(["healthy", "refused", "rotated"]);
    expect(names("unused")).toEqual(["unused"]);
    expect(names("failing")).toEqual(["refused"]);
    expect(names("needs_check")).toEqual(["rotated"]);
    expect(parseFilter("failing")).toBe("failing");
    expect(parseFilter("bogus")).toBe("all");
    expect(parseFilter(null)).toBe("all");
  });

  it("links each user to where it can be checked", () => {
    expect(usageHref(usage({ kind: "machine", id: "m1" }))).toBe("/infrastructure/machines/m1");
    expect(usageHref(usage({ kind: "provider_connection", id: "p1" }))).toBe("/infrastructure/providers");
    expect(usageHref(usage({ kind: "cluster", id: "c1" }))).toBe("/kubernetes/clusters/c1?tab=settings");
    expect(usageHref(usage({ kind: "notification_destination", id: "n1", cluster_id: "c1" }))).toBe("/ops/alerts");
  });

  it("counts and summarizes in plain words", () => {
    expect([0, 1, 3].map(usageCountText)).toEqual(["Unused", "1 user", "3 users"]);
    expect(revalidatable([usage({}), usage({ kind: "notification_destination", revalidatable: false })])).toBe(1);
    expect(
      revalidationSummary([
        { kind: "machine", id: "m1", name: "cp-1", status: "started", operation_id: "o1", reason: null },
        { kind: "machine", id: "m2", name: "cp-2", status: "skipped", operation_id: null, reason: "busy" },
        { kind: "notification_destination", id: "n1", name: "hook", status: "skipped", operation_id: null, reason: "review" },
      ]),
    ).toBe("1 check started, 2 skipped");
    expect(revalidationSummary([])).toBe("0 checks started");
  });
});

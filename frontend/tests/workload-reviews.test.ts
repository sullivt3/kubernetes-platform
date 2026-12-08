import { describe, expect, it } from "vitest";
import { applyIntent, currentReview, containsSecret } from "@/features/workloads/review-state";
import { objectIdentity } from "@/lib/api/workloads";
import type { ApplyResponse } from "@/lib/api/workloads";

const target = { uid: "target", resource_version: "7" };
const now = Date.parse("2026-12-08T12:00:00Z");
const response: ApplyResponse = { dry_run: true, ok: true, results: [], review_id: "review", expires_at: "2026-12-08T12:05:00Z" };
const key = applyIntent("a", "manifest", "apps", false, target);

describe("server-bound workload review state", () => {
  it("requires a real successful unexpired review, including its server ID", () => {
    const planned = { intent: key, response };
    expect(currentReview(planned, key, now)).toBe(true);
    expect(currentReview(planned, key, now + 300000)).toBe(false);
    expect(currentReview({ ...planned, response: { ...response, review_id: undefined } }, key, now)).toBe(false);
    expect(currentReview({ ...planned, response: { ...response, ok: false } }, key, now)).toBe(false);
    expect(currentReview({ ...planned, response: { ...response, expires_at: "invalid" } }, key, now)).toBe(false);
  });
  it("invalidates changes to text, namespace, cluster, force or the live identity/version", () => {
    const changed = [
      applyIntent("b", "manifest", "apps", false, target),
      applyIntent("a", "manifest\n", "apps", false, target),
      applyIntent("a", "manifest", "other", false, target),
      applyIntent("a", "manifest", "apps", true, target),
      applyIntent("a", "manifest", "apps", false, { ...target, uid: "replacement" }),
      applyIntent("a", "manifest", "apps", false, { ...target, resource_version: "8" }),
    ];
    for (const intent of changed) expect(currentReview({ intent: key, response }, intent, now)).toBe(false);
  });
  it("withholds raw Secret export, including nested Lists and invalid YAML", () => {
    expect(containsSecret("apiVersion: v1\nkind: ConfigMap\nmetadata: {name: demo}" )).toBe(false);
    expect(containsSecret("kind: Secret\nstringData: {token: synthetic}" )).toBe(true);
    expect(containsSecret("kind: List\nitems: [{kind: List, items: [{kind: Secret}]}]" )).toBe(true);
    expect(containsSecret("bad: [" )).toBe(true);
  });
  it("does not invent action preconditions without a verified UID and resourceVersion", () => {
    expect(objectIdentity({ metadata: { uid: "target", resourceVersion: "7" } })).toEqual(target);
    expect(objectIdentity({ metadata: { uid: "target" } })).toBeUndefined();
    expect(objectIdentity(null)).toBeUndefined();
  });
});

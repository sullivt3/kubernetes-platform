import { describe, expect, it } from "vitest";
import { SEARCH_KINDS, localMatch, resourceGroups, resourceHref, sameResource, type SearchHit } from "@/lib/api/resource-search";
const a = "11111111-1111-1111-1111-111111111111";
const b = "22222222-2222-2222-2222-222222222222";
const pod: SearchHit = { kind: "pod", name: "web", namespace: "default", cluster_id: a, cluster_name: "first", resource_id: "uid-a", status: "Running", source: "live_api", observed_at: "2026-12-07T18:00:00Z" };
describe("resource search navigation", () => {
  it("pins same-named resources to their own cluster/namespace/UID", () => {
    expect(resourceHref(pod)).toBe(`/kubernetes/resource?cluster=${a}&kind=pod&name=web&namespace=default&uid=uid-a`);
    expect(resourceHref({ ...pod, cluster_id: b, namespace: "apps" })).toContain(`cluster=${b}`);
    expect(resourceHref({ ...pod, cluster_id: b, namespace: "apps" })).toContain("namespace=apps");
  });
  it("supports every kind with stable local destinations", () => {
    expect(resourceHref({ ...pod, kind: "cluster" })).toBe(`/kubernetes/clusters/${a}`);
    expect(resourceHref({ ...pod, kind: "machine", resource_id: b })).toBe(`/infrastructure/machines/${b}`);
    for (const kind of ["node", "namespace", "deployment", "service"] as const) expect(resourceHref({ ...pod, kind })).toContain(`kind=${kind}`);
  });
  it("rejects missing scope, path injection and incomplete identities", () => {
    for (const override of [{ cluster_id: null }, { cluster_id: "https://evil.invalid" }, { name: "../secret" }, { namespace: null }]) expect(resourceHref({ ...pod, ...override })).toBeNull();
    expect(resourceHref({ ...pod, kind: "machine", resource_id: "../evil" })).toBeNull();
  });
  it("detects replaced objects and unknown IDs without blocking legacy links", () => {
    expect(sameResource("uid-a", "uid-b")).toBe(false);
    expect(sameResource("uid-a", undefined)).toBe(false);
    expect(sameResource("uid-a", "uid-a")).toBe(true);
    expect(sameResource(null, "current")).toBe(true);
  });
  it("caps each resource group without losing the coverage warning", () => {
    const result = resourceGroups(Array.from({ length: 25 }, (_, i) => ({ ...pod, name: `pod-${i}` })));
    expect(result.count).toBe(10); expect(result.limited).toBe(true);
    expect(result.groups.find((g) => g.kind === "pod")?.items).toHaveLength(10);
  });
  it("enforces the overall display ceiling across multiple resource groups", () => {
    const hits = SEARCH_KINDS.flatMap((kind) => Array.from({ length: 10 }, (_, i) => ({ ...pod, kind, name: `${kind}-${i}` })));
    const result = resourceGroups(hits);
    expect(result.count).toBe(50);
    expect(result.groups.every((g) => g.items.length <= 10)).toBe(true);
    expect(result.limited).toBe(true);
  });
  it("keeps immediate local matching case insensitive and independent of metadata fetching", () => {
    expect(localMatch("  NODES ", "Kubernetes", "Nodes")).toBe(true);
    expect(localMatch("scale", "Scale deployment", "failed")).toBe(true);
    expect(localMatch("nomatch", "Pods")).toBe(false);
  });
});

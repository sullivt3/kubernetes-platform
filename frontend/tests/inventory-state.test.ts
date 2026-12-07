import { describe, expect, it } from "vitest";
import { inventoryFilters, inventoryHref, updatedInventoryFilters } from "@/features/kubernetes/inventory-state";

describe("inventory identity and URL filters", () => {
  it("retains a pinned cluster's filters for direct URLs and refresh", () => {
    expect(inventoryFilters(new URLSearchParams("namespace=apps&node=worker1&problems=true&pod=web"), "a", true)).toEqual({ namespace: "apps", node: "worker1", problems: true, warnings: false, pod: "web" });
  });
  it("does not apply prior-cluster selections to the new cluster", () => {
    const search = new URLSearchParams("cluster=old&namespace=apps&node=old-node&pod=old-pod&problems=true");
    expect(inventoryFilters(search, "new", false).namespace).toBe("");
    const updated = updatedInventoryFilters(search, "new", false, { namespace: "new-app" });
    expect(updated.get("node")).toBeNull();
    expect(updated.get("pod")).toBeNull();
    expect(updated.get("problems")).toBeNull();
    expect(updated.get("namespace")).toBe("new-app");
  });
  it("does not resurrect a closed target and preserves unrelated compatible filters", () => {
    const updated = updatedInventoryFilters(new URLSearchParams("tab=pods&namespace=apps&node=worker&pod=web"), "a", true, { pod: "" });
    expect(updated.get("pod")).toBeNull();
    expect(updated.get("tab")).toBe("pods");
    expect(updated.get("node")).toBe("worker");
  });
  it("encodes namespace and resource identities in the pinned destination", () => {
    const target = inventoryHref("cluster-a", "pods", { namespace: "apps", pod: "web+name" });
    expect(target).toBe("/kubernetes/clusters/cluster-a?tab=pods&namespace=apps&pod=web%2Bname");
  });
});

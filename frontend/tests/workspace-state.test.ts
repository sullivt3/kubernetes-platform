import { describe, expect, it } from "vitest";
import { workspaceState, updateWorkspace, workloadHref } from "@/features/workloads/workspace-state";

describe("workload workspace identity and history", () => {
  it("round-trips list filters separately from pinned details and tabs", () => {
    const query = updateWorkspace(new URLSearchParams(), "a", { namespace: "apps", filter: "web & db", resource: "web", resourceNamespace: "other", uid: "original", detailTab: "events" });
    expect(workspaceState(new URLSearchParams(query.toString()), "a")).toEqual({ namespace: "apps", filter: "web & db", target: { namespace: "other", name: "web", uid: "original", tab: "events" } });
    const closed = updateWorkspace(query, "a", { resource: "", uid: "", resourceNamespace: "", detailTab: "" });
    expect(workspaceState(closed, "a").target).toBeNull();
    expect(workspaceState(query, "a").target?.uid).toBe("original"); // Prior history entry is unchanged.
  });
  it("cannot inherit filters or controls from another cluster", () => {
    const old = new URLSearchParams("cluster=a&namespace=private&filter=old&resource=web&resourceNamespace=private&uid=old&detailTab=yaml");
    expect(workspaceState(old, "b")).toEqual({ namespace: "", filter: "", target: null });
    expect(updateWorkspace(old, "b", {}).toString()).toBe("cluster=b");
  });
  it("retains selected namespace missing from inventory and rejects unsupported tab names", () => {
    expect(workspaceState(new URLSearchParams("cluster=a&namespace=missing&resource=web&resourceNamespace=missing&detailTab=bogus"), "a")).toMatchObject({ namespace: "missing", target: { tab: "overview" } });
  });
  it("does not impose namespace filters on cluster-scoped objects", () => {
    expect(workspaceState(new URLSearchParams("cluster=a&namespace=apps&resource=pv"), "a", true)).toMatchObject({ namespace: "", target: { namespace: "cluster", name: "pv" } });
  });
  it("links supported owner kinds and related objects to their pinned workspace", () => {
    for (const kind of ["Pod", "Deployment", "ReplicaSet", "StatefulSet", "DaemonSet", "Job", "CronJob", "Service", "ConfigMap", "Secret"]) {
      const href = workloadHref("a", kind, { name: "web", namespace: "apps", uid: "owner-uid" })!;
      expect(workspaceState(new URLSearchParams(href.split("?")[1]), "a").target).toMatchObject({ name: "web", uid: "owner-uid", namespace: "apps" });
    }
    expect(workloadHref("a", "UnknownController", { namespace: "apps", name: "x" })).toBeNull();
  });
});

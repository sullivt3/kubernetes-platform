import type { ResourceKind } from "@/lib/api/workloads";

export interface ResourceTarget { namespace: string; name: string; uid?: string | null; tab?: string }
export const DETAIL_TABS = ["overview", "logs", "terminal", "pods", "history", "jobs", "data", "form", "yaml", "events"];
const keys = ["namespace", "filter", "resource", "resourceNamespace", "uid", "detailTab"];
export function workspaceState(query: URLSearchParams, clusterId: string, clusterScoped = false) {
  if (query.get("cluster") !== clusterId) return { namespace: "", filter: "", target: null };
  const name = query.get("resource");
  const ns = clusterScoped ? "cluster" : query.get("resourceNamespace");
  return {
    namespace: clusterScoped ? "" : query.get("namespace") ?? "",
    filter: query.get("filter") ?? "",
    target: name && ns ? { name, namespace: ns, uid: query.get("uid"), tab: DETAIL_TABS.includes(query.get("detailTab") ?? "") ? query.get("detailTab")! : "overview" } : null,
  };
}
export function updateWorkspace(query: URLSearchParams, clusterId: string, values: Record<string, string>) {
  const next = new URLSearchParams(query);
  if (next.get("cluster") !== clusterId) keys.forEach((key) => next.delete(key));
  next.set("cluster", clusterId);
  for (const [key, value] of Object.entries(values)) { if (value) next.set(key, value); else next.delete(key); }
  return next;
}
const routes: Partial<Record<string, ResourceKind>> = {
  Pod: "pods", Deployment: "deployments", ReplicaSet: "replicasets", StatefulSet: "statefulsets",
  DaemonSet: "daemonsets", Job: "jobs", CronJob: "cronjobs", Service: "services", ConfigMap: "configmaps", Secret: "secrets",
};
export function workloadHref(clusterId: string, kind: string, target: ResourceTarget) {
  const route = routes[kind];
  if (!route) return null;
  const query = updateWorkspace(new URLSearchParams(), clusterId, {
    namespace: target.namespace, resourceNamespace: target.namespace, resource: target.name,
    uid: target.uid ?? "", detailTab: target.tab ?? "overview",
  });
  const family = ["services", "configmaps", "secrets"].includes(route) ? (route === "services" ? "networking" : "configuration") : "workloads";
  return `/${family}/${route}?${query}`;
}

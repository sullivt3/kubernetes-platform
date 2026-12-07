export const FILTER_KEYS = ["namespace", "node", "problems", "warnings", "pod"] as const;

export function inventoryFilters(search: URLSearchParams, clusterId: string, pinned: boolean) {
  if ((!pinned && search.get("cluster") !== clusterId) || (search.has("cluster") && search.get("cluster") !== clusterId)) return { namespace: "", node: "", problems: false, warnings: false, pod: "" };
  return { namespace: search.get("namespace") ?? "", node: search.get("node") ?? "", problems: search.get("problems") === "true", warnings: search.get("warnings") === "true", pod: search.get("pod") ?? "" };
}

export function inventoryHref(clusterId: string, tab: string, filters: Record<string, string> = {}) {
  const query = new URLSearchParams({ tab, ...filters });
  return `/kubernetes/clusters/${encodeURIComponent(clusterId)}?${query}`;
}

export function updatedInventoryFilters(search: URLSearchParams, clusterId: string, pinned: boolean, values: Record<string, string | boolean>) {
  const query = new URLSearchParams(search);
  if ((query.has("cluster") && query.get("cluster") !== clusterId) || (!pinned && query.get("cluster") !== clusterId)) FILTER_KEYS.forEach((key) => query.delete(key));
  query.set("cluster", clusterId);
  for (const [key, value] of Object.entries(values)) { if (value) query.set(key, String(value)); else query.delete(key); }
  return query;
}

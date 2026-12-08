export const SEARCH_KINDS = ["cluster", "machine", "node", "pod", "deployment", "namespace", "service"] as const;
export type SearchKind = typeof SEARCH_KINDS[number];
export interface SearchHit {
  kind: SearchKind; name: string; resource_id: string | null;
  cluster_id: string | null; cluster_name: string | null; namespace: string | null;
  status: string | null; source: "saved_inventory" | "live_api"; observed_at: string;
}
export interface SearchReport {
  query: string; scope: "selected_cluster" | "authorized_clusters"; cluster_id: string | null;
  items: SearchHit[]; coverage: { kind: SearchKind; cluster_id: string | null; state: string; scanned: number; message: string | null }[];
  partial: boolean; results_truncated: boolean; clusters_truncated: boolean; elapsed_ms: number;
  limits: Record<string, number>;
}
export function localMatch(query: string, ...values: string[]) {
  return values.join(" ").toLowerCase().includes(query.trim().toLowerCase());
}
export function resourceGroups(items: SearchHit[]) {
  let remaining = 50;
  const groups = SEARCH_KINDS.map((kind) => {
    const matches = items.filter((hit) => hit.kind === kind).slice(0, Math.min(10, remaining));
    remaining -= matches.length;
    return { kind, items: matches };
  });
  const count = 50 - remaining;
  return { groups, limited: count < items.length, count };
}
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const dns = /^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$/;
export function resourceHref(hit: SearchHit): string | null {
  if (hit.kind === "machine") return hit.resource_id && uuid.test(hit.resource_id) ? `/infrastructure/machines/${hit.resource_id}` : null;
  if (!hit.cluster_id || !uuid.test(hit.cluster_id)) return null;
  if (hit.kind === "cluster") return `/kubernetes/clusters/${hit.cluster_id}`;
  if (!SEARCH_KINDS.includes(hit.kind) || !dns.test(hit.name) || hit.name.length > 253 || hit.namespace && (!dns.test(hit.namespace) || hit.namespace.length > 63)) return null;
  if (["pod", "deployment", "service"].includes(hit.kind) && !hit.namespace) return null;
  const query = new URLSearchParams({ cluster: hit.cluster_id, kind: hit.kind, name: hit.name });
  if (hit.namespace) query.set("namespace", hit.namespace);
  if (hit.resource_id) query.set("uid", hit.resource_id);
  return `/kubernetes/resource?${query}`;
}
export function sameResource(expected: string | null | undefined, actual: unknown) {
  return !expected || (typeof actual === "string" && actual === expected);
}
export const REPLACED_RESOURCE = "This search result is no longer the same object. It may have been replaced. Search again to open the current resource.";

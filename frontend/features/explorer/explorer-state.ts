import type { ExplorerCatalog, ExplorerDescriptor, ExplorerIdentity } from "@/lib/api/explorer";
import { workloadHref } from "@/features/workloads/workspace-state";

// URL identity for the API explorer. The URL is a request, never a grant: the server
// authorizes every read, and a selection the catalog does not contain is kept and labelled,
// never silently replaced by another group, version or resource.

const GROUP = /^(?:[a-z0-9](?:[-a-z0-9]*[a-z0-9])?(?:\.[a-z0-9](?:[-a-z0-9]*[a-z0-9])?)*)$/;
const VERSION = /^[a-z][a-z0-9]{0,62}$/;
const RESOURCE = /^[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?$/;
const NAMESPACE = RESOURCE;
const NAME = /^[A-Za-z0-9](?:[A-Za-z0-9._:@-]{0,251}[A-Za-z0-9])?$/;
export const EXPLORER_TABS = ["overview", "content", "change"] as const;
export type ExplorerTab = (typeof EXPLORER_TABS)[number];
const KEYS = ["api", "res", "ns", "q", "all", "filter", "obj", "objNs", "uid", "tab"];

export interface ExplorerUrlState {
  selection: ExplorerIdentity | null;
  invalid: boolean;
  namespace: string;
  search: string;
  allVersions: boolean;
  filter: string;
  target: { name: string; namespace: string | null; uid: string | null; tab: ExplorerTab } | null;
}

export function splitGroupVersion(value: string): { group: string; version: string } | null {
  const parts = value.split("/");
  if (parts.length === 1 && VERSION.test(parts[0])) return { group: "", version: parts[0] };
  if (parts.length === 2 && parts[0] && parts[0].length <= 253 && GROUP.test(parts[0]) && VERSION.test(parts[1])) return { group: parts[0], version: parts[1] };
  return null;
}
export const groupVersion = (ident: { group: string; version: string }) => (ident.group ? `${ident.group}/${ident.version}` : ident.version);

export function explorerState(query: URLSearchParams, clusterId: string): ExplorerUrlState {
  const empty: ExplorerUrlState = { selection: null, invalid: false, namespace: "", search: "", allVersions: false, filter: "", target: null };
  if (query.get("cluster") !== clusterId) return empty;
  const search = (query.get("q") ?? "").slice(0, 100);
  const allVersions = query.get("all") === "1";
  const api = query.get("api");
  const res = query.get("res");
  if (!api && !res) return { ...empty, search, allVersions };
  const gv = api ? splitGroupVersion(api) : null;
  if (!gv || !res || !RESOURCE.test(res)) return { ...empty, search, allVersions, invalid: true };
  const ns = query.get("ns") ?? "";
  const namespace = NAMESPACE.test(ns) ? ns : "";
  const obj = query.get("obj");
  const objNs = query.get("objNs");
  const tab = (EXPLORER_TABS as readonly string[]).includes(query.get("tab") ?? "") ? (query.get("tab") as ExplorerTab) : "overview";
  const target = obj && NAME.test(obj) && (!objNs || NAMESPACE.test(objNs))
    ? { name: obj, namespace: objNs || null, uid: query.get("uid")?.slice(0, 128) || null, tab }
    : null;
  return { selection: { ...gv, resource: res }, invalid: false, namespace, search, allVersions, filter: (query.get("filter") ?? "").slice(0, 253), target };
}

/** Apply changes; a different cluster drops every explorer key first. Empty values delete. */
export function updateExplorer(query: URLSearchParams, clusterId: string, values: Record<string, string>) {
  const next = new URLSearchParams(query);
  if (next.get("cluster") !== clusterId) KEYS.forEach((key) => next.delete(key));
  next.set("cluster", clusterId);
  for (const [key, value] of Object.entries(values)) { if (value) next.set(key, value); else next.delete(key); }
  return next;
}

export const CLOSE_TARGET = { obj: "", objNs: "", uid: "", tab: "" };

/** Values for selecting a resource type: clears object/filter, keeps the namespace only for namespaced types. */
export function selectType(d: Pick<ExplorerDescriptor, "group" | "version" | "resource" | "namespaced">, namespace: string) {
  return { api: groupVersion(d), res: d.resource, ns: d.namespaced ? namespace : "", filter: "", ...CLOSE_TARGET };
}

export type Resolution =
  | { state: "found"; descriptor: ExplorerDescriptor }
  | { state: "partial"; reason: string; source: string; alternatives: ExplorerDescriptor[] }
  | { state: "missing"; alternatives: ExplorerDescriptor[] };

/** Find the selected descriptor without substituting another; explain why it is absent. */
export function resolveSelection(catalog: ExplorerCatalog, selection: ExplorerIdentity): Resolution {
  const found = catalog.descriptors.find((d) => d.group === selection.group && d.version === selection.version && d.resource === selection.resource);
  if (found) return { state: "found", descriptor: found };
  const alternatives = catalog.descriptors.filter((d) => d.group === selection.group && d.resource === selection.resource);
  const gv = groupVersion(selection);
  const gap = catalog.partial.find((p) => p.source === gv)
    ?? (catalog.truncated ? catalog.partial.find((p) => p.source === "catalog") : undefined)
    ?? (selection.group ? catalog.partial.find((p) => p.source === "customresourcedefinitions") : undefined);
  if (gap) return { state: "partial", reason: gap.reason, source: gap.source, alternatives };
  return { state: "missing", alternatives };
}

/** Catalog list for the picker: text search over kind/resource/group/short names; preferred versions unless all. */
export function filterCatalog(descriptors: ExplorerDescriptor[], search: string, allVersions: boolean) {
  const needle = search.trim().toLowerCase();
  return descriptors.filter((d) => (allVersions || d.preferred) && (!needle || [d.kind, d.resource, d.group || "core", d.group_version, ...d.short_names].some((v) => v.toLowerCase().includes(needle))));
}

export function explorerHref(clusterId: string, d: Pick<ExplorerDescriptor, "group" | "version" | "resource" | "namespaced">, target?: { name: string; namespace: string | null; uid?: string | null }) {
  const query = updateExplorer(new URLSearchParams(), clusterId, {
    ...selectType(d, target?.namespace ?? ""),
    obj: target?.name ?? "", objNs: d.namespaced ? target?.namespace ?? "" : "", uid: target?.uid ?? "", tab: target ? "overview" : "",
  });
  return `/kubernetes/explorer?${query}`;
}

/**
 * Link for a controller owner: the dedicated workspace for registry kinds, otherwise the explorer
 * when exactly one preferred descriptor has that kind (ambiguous kinds stay plain text).
 */
export function ownerHref(clusterId: string, catalog: ExplorerCatalog | undefined, owner: { kind: string; name: string }, namespace: string | null) {
  const dedicated = workloadHref(clusterId, owner.kind, { name: owner.name, namespace: namespace ?? "" });
  if (dedicated && namespace) return dedicated;
  const matches = (catalog?.descriptors ?? []).filter((d) => d.kind === owner.kind && d.preferred && d.policy.get && (d.namespaced ? Boolean(namespace) : true));
  if (matches.length !== 1) return null;
  return explorerHref(clusterId, matches[0], { name: owner.name, namespace: matches[0].namespaced ? namespace : null });
}

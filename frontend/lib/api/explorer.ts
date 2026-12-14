"use client";

// Generic API-resource explorer (Phase 2 Steps 9–10): catalog, bounded lists, details,
// audited reveal/schema and reviewed changes. Every request is authorized by the server.

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";

import { apiRequest } from "./client";

export type ExplorerAction = "create" | "update" | "merge_patch" | "delete";
export interface ExplorerPolicy {
  list: boolean;
  get: boolean;
  content: "registry" | "withheld" | "secret_reveal";
  registry_key: string | null;
  mutations: { mode: "workload" | "custom_resource" | null; enabled: boolean; actions: ExplorerAction[]; reason: string | null };
  subresources: string;
}
export interface ExplorerDescriptor {
  group: string;
  version: string;
  group_version: string;
  resource: string;
  kind: string;
  namespaced: boolean;
  verbs: string[];
  short_names: string[];
  preferred_version: string;
  preferred: boolean;
  source: "api" | "crd" | "unverified";
  schema: "structural" | "none" | "openapi_v3" | "unavailable" | "unknown";
  subresources: string[];
  crd_definition: string | null;
  policy: ExplorerPolicy;
}
export interface ExplorerCatalog {
  descriptors: ExplorerDescriptor[];
  partial: { source: string; reason: string }[];
  truncated: boolean;
  rejected_entries: number;
  requests: number;
  bytes: number;
  fetched_at: string;
  cache: { source: "live" | "cache" | "stale"; age_seconds: number; refresh_error?: string };
  limits: Record<string, number>;
}
export interface ExplorerCondition { type: string; status: string; reason?: string | null; last_transition_time?: string | null }
export interface ExplorerRow {
  name: string;
  namespace: string | null;
  uid: string;
  resource_version: string;
  generation?: number;
  observed_generation?: number;
  created_at?: string | null;
  deletion_timestamp?: string | null;
  conditions: ExplorerCondition[];
  finalizer_count: number;
  owner_count: number;
  kind: string;
  label_count: number;
  controller: { kind: string; name: string } | null;
}
export interface ExplorerList {
  descriptor: Omit<ExplorerDescriptor, "policy">;
  policy: ExplorerPolicy;
  items: ExplorerRow[];
  continue_token: string | null;
  coverage: { returned: number; seen: number; remaining_item_count: number | null; complete: boolean; truncated: boolean; logical_limit: number };
  observed_at: string;
}
export interface ExplorerDetail {
  descriptor: Omit<ExplorerDescriptor, "policy">;
  policy: ExplorerPolicy;
  summary: ExplorerRow;
  observed_at: string;
  yaml?: string;
  notice?: string;
}
export interface ExplorerReveal { yaml: string; edit_yaml: string; uid: string; resource_version: string }
export interface ExplorerReview {
  id: string;
  expires_at: string;
  action: ExplorerAction;
  group_version: string;
  resource: string;
  kind: string;
  namespace: string | null;
  name: string;
  fields: string[];
  confirm: string;
  notice: string;
}
export interface ExplorerResult { action: ExplorerAction; status: string; uid: string | null; group_version: string; resource: string; kind: string; namespace: string | null; name: string }
export interface ExplorerSchema {
  group_version: string;
  resource: string;
  kind: string;
  source: "crd" | "openapi_v3";
  status: "available" | "missing" | "unavailable";
  reason: string | null;
  schema: Record<string, unknown> | null;
  unsupported: { path: string; reason: string }[];
  withheld: { defaults: number; examples: number; validation_rules: number };
  limits: Record<string, number>;
}
export interface ExplorerIdentity { group: string; version: string; resource: string }

export const explorerBase = (clusterId: string) => `/clusters/${clusterId}/explorer`;
const key = (clusterId: string, ...rest: unknown[]) => ["clusters", clusterId, "explorer", ...rest] as const;

export function useExplorerCatalog(clusterId: string) {
  return useQuery({
    queryKey: key(clusterId, "catalog"),
    queryFn: ({ signal }) => apiRequest<ExplorerCatalog>(`${explorerBase(clusterId)}/catalog`, { signal }),
    retry: false,
    staleTime: 30_000,
  });
}

/** Forces a live catalog read (the server cache otherwise answers for up to 60 seconds). */
export const refreshCatalog = (clusterId: string) => apiRequest<ExplorerCatalog>(`${explorerBase(clusterId)}/catalog`, { query: { refresh: true } });

export const LIST_PAGE = 100;

export function useExplorerList(clusterId: string, ident: ExplorerIdentity | null, namespace: string) {
  return useInfiniteQuery({
    queryKey: key(clusterId, "list", ident?.group, ident?.version, ident?.resource, namespace),
    enabled: Boolean(ident),
    initialPageParam: null as string | null,
    queryFn: ({ signal, pageParam }) =>
      apiRequest<ExplorerList>(`${explorerBase(clusterId)}/resources`, {
        signal,
        query: { ...ident, namespace: namespace || undefined, limit: LIST_PAGE, continue_token: pageParam ?? undefined },
      }),
    getNextPageParam: (last) => last.continue_token,
    retry: false,
    staleTime: 10_000,
  });
}

export interface ExplorerTarget extends ExplorerIdentity { namespace: string | null; name: string; expected_uid?: string | null }

export function useExplorerDetail(clusterId: string, target: ExplorerTarget | null) {
  return useQuery({
    queryKey: key(clusterId, "detail", target?.group, target?.version, target?.resource, target?.namespace, target?.name, target?.expected_uid),
    enabled: Boolean(target),
    queryFn: ({ signal }) =>
      apiRequest<ExplorerDetail>(`${explorerBase(clusterId)}/resource`, {
        signal,
        query: { group: target!.group, version: target!.version, resource: target!.resource, name: target!.name, namespace: target!.namespace ?? undefined, expected_uid: target!.expected_uid ?? undefined },
      }),
    retry: false,
    staleTime: 0,
    refetchOnWindowFocus: false, // an open editor keeps the object it was opened on
  });
}

"use client";

// Live Kubernetes data and cluster connectivity (Phase 1).

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError, api, apiRequest } from "./client";
import { queryKeys } from "./hooks";
import type { HealthObservation, OperationDetail } from "./types";

export interface ResourceUsage {
  capacity_m?: number;
  capacity_bytes?: number;
  measured_at?: string | null;
  requests_complete?: boolean;
  allocatable_m?: number;
  requested_m?: number;
  used_m?: number | null;
  allocatable_bytes?: number;
  requested_bytes?: number;
  used_bytes?: number | null;
}

export interface ClusterAlert {
  severity: "critical" | "warning";
  message: string;
  pods?: string[];
}

export interface ClusterHealth {
  measurement_coverage?: { expected_nodes: number; cpu_nodes: number; memory_nodes: number; stale_nodes: number; missing_nodes: number; incomplete_nodes: number };
  version: string | null;
  platform?: string | null;
  api_ready: boolean | null;
  observation?: HealthObservation;
  partial?: boolean;
  sources?: Record<string, { state: string; code?: string; message?: string | null }>;
  nodes: { total: number; ready: number; not_ready: string[] };
  pods: { total: number; running: number; pending: number; failed: number; succeeded: number; problems: number; restarts: number };
  cpu: ResourceUsage;
  memory: ResourceUsage;
  metrics_available: boolean;
  alerts: ClusterAlert[];
  readyz_checks?: { name: string; ok: boolean }[];
  pods_truncated?: boolean;
  nodes_truncated?: boolean;
}

export interface NodeCondition {
  type: string;
  status: string;
  reason: string | null;
  message: string | null;
  last_transition: string | null;
}

export interface KubeNode {
  uid?: string | null;
  coverage?: InventoryCoverage;
  name: string;
  roles: string[];
  ready: boolean;
  status: string;
  problems: string[];
  unschedulable: boolean;
  kubelet_version: string;
  os_image: string;
  kernel: string;
  container_runtime: string;
  architecture: string;
  internal_ip: string | null;
  external_ip: string | null;
  created: string;
  labels: Record<string, string>;
  taints: { key: string; value: string | null; effect: string }[];
  cpu: { capacity_m: number; allocatable_m: number; requested_m: number; used_m: number | null } & ResourceUsage;
  memory: { capacity_bytes: number; allocatable_bytes: number; requested_bytes: number; used_bytes: number | null } & ResourceUsage;
  pods: { count: number; capacity: number };
  conditions: NodeCondition[];
}

export interface KubePod {
  uid?: string | null;
  name: string;
  namespace: string;
  phase: string;
  status: string;
  problem: boolean;
  ready: string;
  restarts: number;
  node: string | null;
  pod_ip: string | null;
  created: string;
  owner_kind: string | null;
  owner_name: string | null;
  images: string[];
  qos_class: string | null;
}

export interface KubeEvent {
  namespace: string | null;
  type: string;
  reason: string;
  message: string;
  object: string;
  /** Absent when Kubernetes did not record a count. */
  count: number | null;
  first_seen?: string | null;
  last_seen: string | null;
  source: string | null;
}

export interface KubeNodeDetail extends KubeNode {
  pod_list: KubePod[];
  events: KubeEvent[];
}

export interface KubeNamespace {
  uid?: string | null;
  coverage?: InventoryCoverage;
  name: string;
  status: string;
  created: string;
  labels: Record<string, string>;
  pods: { total: number; running?: number; pending?: number; failed?: number; succeeded?: number };
  problem_pods: number;
}

export interface Topology {
  unmapped?: KubePod[];
  coverage?: InventoryCoverage;
  nodes: (Pick<KubeNode, "name" | "roles" | "ready" | "status" | "internal_ip" | "cpu" | "memory" | "pods"> & { pod_list: KubePod[] })[];
  unscheduled: KubePod[];
  truncated: boolean;
}

export interface KubeconfigContext {
  name: string;
  cluster: string;
  user: string;
  server: string | null;
  namespace: string | null;
  auth_type: string;
  supported: boolean;
  problem: string | null;
}

export function isUnreachable(error: unknown): boolean {
  return error instanceof ApiError && (error.code === "cluster_unreachable" || error.code === "cluster_auth_failed");
}

const live = (key: string, id: string, extra: unknown[] = []) => ["clusters", id, "live", key, ...extra] as const;
const LIVE_OPTIONS = { refetchInterval: 15_000, retry: false, staleTime: 5_000 } as const;

export interface InventoryCoverage { observed_at: string; partial: boolean; sources: Record<string, { state: string; truncated?: boolean; message?: string | null; reason?: string | null }> }
export interface Inventory<T> { items: T[]; truncated: boolean; coverage: InventoryCoverage }

export function useClusterHealth(id: string | null) {
  return useQuery({
    queryKey: live("health", id ?? ""),
    queryFn: ({ signal }) => apiRequest<ClusterHealth>(`/clusters/${id}/health`, { signal }),
    enabled: Boolean(id),
    ...LIVE_OPTIONS,
    refetchInterval: 30_000,
  });
}

export function useClusterNodes(id: string | null) {
  const result = useQuery({
    queryKey: live("nodes", id ?? ""),
    queryFn: ({ signal }) => apiRequest<Inventory<KubeNode>>(`/clusters/${id}/nodes`, { signal, query: { include_coverage: true } }),
    enabled: Boolean(id),
    ...LIVE_OPTIONS,
  });
  return { ...result, data: result.data?.items, coverage: result.data?.coverage };
}

export function useClusterNode(id: string | null, name: string | null) {
  return useQuery({
    queryKey: live("node", id ?? "", [name]),
    queryFn: ({ signal }) => apiRequest<KubeNodeDetail>(`/clusters/${id}/nodes/${encodeURIComponent(name ?? "")}`, { signal }),
    enabled: Boolean(id && name),
    ...LIVE_OPTIONS,
  });
}

export type PodSecurityMode = "enforce" | "audit" | "warn";

export interface PodSecurityNamespace {
  namespace: string;
  modes: Record<PodSecurityMode, { level: string | null; version: string | null }>;
}

export function usePodSecurity(clusterId: string) {
  return useQuery({
    queryKey: live("pod-security", clusterId),
    queryFn: () => api.get<{ items: PodSecurityNamespace[]; truncated: boolean }>(
      `/clusters/${clusterId}/security/pod-security`
    ),
    ...LIVE_OPTIONS,
  });
}

export function useClusterNamespaces(id: string | null) {
  const result = useQuery({
    queryKey: live("namespaces", id ?? ""),
    queryFn: ({ signal }) => apiRequest<Inventory<KubeNamespace>>(`/clusters/${id}/namespaces`, { signal, query: { include_coverage: true } }),
    enabled: Boolean(id),
    ...LIVE_OPTIONS,
  });
  return { ...result, data: result.data?.items, coverage: result.data?.coverage };
}

export function useClusterPods(id: string | null, filters: { namespace?: string; node?: string; problems?: boolean }) {
  return useQuery({
    queryKey: live("pods", id ?? "", [filters]),
    queryFn: ({ signal }) =>
      apiRequest<Inventory<KubePod>>(`/clusters/${id}/pods`, { signal, query: {
        namespace: filters.namespace || undefined,
        node: filters.node || undefined,
        problems: filters.problems || undefined,
      } }),
    enabled: Boolean(id),
    ...LIVE_OPTIONS,
  });
}

export function useClusterEvents(id: string | null, filters: { namespace?: string; warnings?: boolean }) {
  const result = useQuery({
    queryKey: live("events", id ?? "", [filters]),
    queryFn: ({ signal }) =>
      apiRequest<Inventory<KubeEvent>>(`/clusters/${id}/events`, { signal, query: {
        include_coverage: true,
        namespace: filters.namespace || undefined,
        warnings: filters.warnings || undefined,
        limit: 200,
      } }),
    enabled: Boolean(id),
    ...LIVE_OPTIONS,
  });
  return { ...result, data: result.data?.items, coverage: result.data?.coverage };
}

export function useClusterTopology(id: string | null) {
  return useQuery({
    queryKey: live("topology", id ?? ""),
    queryFn: ({ signal }) => apiRequest<Topology>(`/clusters/${id}/topology`, { signal }),
    enabled: Boolean(id),
    ...LIVE_OPTIONS,
  });
}

// ---- connectivity mutations -----------------------------------------------------

function useInvalidateClusters() {
  const client = useQueryClient();
  return () => {
    void client.invalidateQueries({ queryKey: queryKeys.clusters });
    void client.invalidateQueries({ queryKey: queryKeys.operations });
  };
}

export function useInspectKubeconfig() {
  return useMutation({
    mutationFn: (kubeconfig: string) =>
      api.post<{ current_context: string | null; contexts: KubeconfigContext[] }>("/clusters/import/inspect", { kubeconfig }),
  });
}

export interface ClusterImportBody {
  name: string;
  kubeconfig: string;
  context?: string | null;
  server_override?: string | null;
  tls_server_name?: string | null;
  description?: string | null;
}

export function useImportCluster() {
  const invalidate = useInvalidateClusters();
  return useMutation({
    mutationFn: (body: ClusterImportBody) =>
      api.post<{ cluster_id: string; operation: OperationDetail }>("/clusters/import", body),
    onSuccess: invalidate,
  });
}

export function useUpdateConnection(id: string) {
  const invalidate = useInvalidateClusters();
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: { server_override: string | null; tls_server_name: string | null }) =>
      api.put<OperationDetail>(`/clusters/${id}/connection`, body),
    onSuccess: () => {
      invalidate();
      void client.invalidateQueries({ queryKey: ["clusters", id] });
    },
  });
}

export function useReconnectCluster(id: string) {
  const invalidate = useInvalidateClusters();
  return useMutation({ mutationFn: () => api.post<OperationDetail>(`/clusters/${id}/connect`), onSuccess: invalidate });
}

export function useUnregisterCluster() {
  const invalidate = useInvalidateClusters();
  return useMutation({
    mutationFn: ({ id, confirm }: { id: string; confirm: string }) =>
      apiRequest<void>(`/clusters/${id}/unregister`, { method: "POST", query: { confirm } }),
    onSuccess: invalidate,
  });
}

export function useInstallMetricsServer(id: string) {
  const invalidate = useInvalidateClusters();
  return useMutation({
    mutationFn: (kubeletInsecureTls: boolean) =>
      api.post<OperationDetail>(`/clusters/${id}/addons/metrics-server`, { kubelet_insecure_tls: kubeletInsecureTls }),
    onSuccess: invalidate,
  });
}

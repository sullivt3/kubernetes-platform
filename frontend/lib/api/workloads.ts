"use client";

// Workload management (Phase 2): resources, actions, YAML plan/apply, secrets, logs, terminals.

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError, api, apiRequest, buildUrl } from "./client";
import type { InventoryCoverage, KubeEvent, KubePod } from "./kube";

export type ResourceKind =
  | "pods"
  | "deployments"
  | "replicasets"
  | "statefulsets"
  | "daemonsets"
  | "jobs"
  | "cronjobs"
  | "services"
  | "ingresses"
  | "networkpolicies"
  | "endpointslices"
  | "persistentvolumes"
  | "persistentvolumeclaims"
  | "storageclasses"
  | "csidrivers"
  | "volumeattachments"
  | "gatewayclasses"
  | "gateways"
  | "httproutes"
  | "referencegrants"
  | "resourcequotas"
  | "limitranges"
  | "roles"
  | "clusterroles"
  | "rolebindings"
  | "clusterrolebindings"
  | "serviceaccounts"
  | "validatingadmissionpolicies"
  | "validatingadmissionpolicybindings"
  | "configmaps"
  | "secrets";

/** A list row; fields vary by kind (see backend workloads/summaries.py). */
export type ResourceRow = Record<string, unknown> & { name: string; namespace: string | null; created: string | null; uid?: string | null; owners?: { kind: string; name: string; uid?: string; apiVersion?: string }[] };

export interface Rollout {
  /** `waiting`: the controller did what its strategy allows on its own (OnDelete, a partition, or no eligible node). */
  state: "complete" | "progressing" | "failed" | "paused" | "waiting";
  message: string;
}

/** Observed Job outcome; an accepted Job is not a successful one. */
export interface JobOutcome { state: "pending" | "running" | "succeeded" | "failed" | "suspended"; message: string; reason?: string }
export interface TriggerResult { job: string; namespace?: string; uid?: string | null; owner?: { kind: string; name: string; uid?: string | null }; repeated?: boolean }

/** What an accepted controller action changed; its rollout is observed separately. */
export interface ActionResult { generation?: number | null; observed_generation?: number | null; resource_version?: string | null }

/** A HorizontalPodAutoscaler whose scale target is the workload. */
export interface Autoscaler { name: string; uid?: string; managed_by_platform: boolean; minimum: number; maximum: number | null; current_replicas?: number | null; desired_replicas?: number | null; able_to_scale?: string | null; scaling_limited: boolean; limited_reason?: string | null }

/** Per-container facts for choosing a log or shell target (from the Pod's status). */
export interface ContainerStateRow { name: string; type: "regular" | "init" | "ephemeral"; state: string; reason?: string | null; started: boolean; previous_logs: boolean; restarts: number }

/** Observed StatefulSet service identity and per-Pod storage (detail endpoint). */
export interface StatefulPrerequisites {
  service: { name: string | null; state: "headless" | "not_headless" | "selector_mismatch" | "missing" | "unspecified" | "unavailable" };
  templates: { name: string; storage_class: string | null; default_classes: string[]; access_modes: string[]; request: string | null; class_state: "present" | "missing" | "default" | "no_default" | "unknown" }[];
  claims: { name: string; uid?: string; template: string; ordinal: number; phase: string | null; storage_class: string | null; capacity: string | null; volume: string | null; beyond_replicas: boolean; owned_by_statefulset: boolean }[];
  retention: { whenDeleted?: string; whenScaled?: string } | null;
  update_strategy: string;
  pod_management: string;
}

export interface Revision {
  revision: number | null;
  replicaset: string;
  created: string;
  images: string[];
  change_cause: string | null;
  replicas: number;
  current: boolean;
}

export interface ResourceDetail {
  coverage?: InventoryCoverage;
  kind: string;
  summary: ResourceRow;
  object: Record<string, unknown>;
  yaml: string;
  events: KubeEvent[];
  capabilities: { scale: boolean; restart: boolean; delete: boolean; namespaced: boolean };
  scaling_policy?: Record<string, unknown> | null;
  autoscalers?: Autoscaler[];
  container_states?: ContainerStateRow[];
  rollout?: Rollout;
  history?: Revision[];
  pods?: KubePod[];
  containers?: string[];
  init_containers?: string[];
  jobs?: ResourceRow[];
  stateful?: StatefulPrerequisites;
  outcome?: JobOutcome;
  exposure?: ServiceExposure;
  services?: SelectingService[];
}

/** Observed reachability of a Service (selected Pods, endpoints, addresses); nothing is probed. */
export interface ServiceExposure {
  type: string;
  headless: boolean;
  dns: string;
  selector: Record<string, string>;
  ports: { name?: string | null; port: number; target_port: number | string; protocol: string; node_port?: number | null }[];
  selection: {
    state: "ready" | "not_ready" | "none" | "manual" | "unknown" | "not_applicable";
    message: string;
    count?: number;
    ready?: number;
    pods?: { name: string; uid?: string; ready: boolean; phase?: string | null }[];
    missing_target_ports?: string[];
  };
  endpoints: { state: "ready" | "not_ready" | "none" | "unknown" | "not_applicable"; message: string; ready?: number; not_ready?: number; terminating?: number; addresses?: string[] };
  address: {
    state: "assigned" | "pending" | "failed" | "no_controller" | "headless" | "external_name";
    message: string;
    addresses: string[];
    cluster_ips?: string[];
    node_ports?: number[];
    external_ips?: string[];
    load_balancer_class?: string | null;
  };
}

/** A Service whose selector matches a workload's Pod template labels. */
export interface SelectingService { name: string; uid?: string; type: string; headless: boolean }

export interface PlanResult {
  kind: string;
  name: string;
  namespace: string | null;
  action: "create" | "update" | "unchanged" | "error" | "skipped";
  diff?: string;
  applied: boolean | null;
  error?: string;
  causes?: { field: string | null; message: string | null; reason: string | null }[];
  note?: string;
}

export interface ApplyResponse {
  dry_run: boolean;
  review_id?: string;
  expires_at?: string;
  force_conflicts?: boolean;
  ok: boolean;
  results: PlanResult[];
}

export interface ExpectedTarget { uid: string; resource_version: string }
export function objectIdentity(object: Record<string, unknown> | null | undefined): ExpectedTarget | undefined {
  const meta = object?.metadata as { uid?: unknown; resourceVersion?: unknown } | undefined;
  return typeof meta?.uid === "string" && typeof meta.resourceVersion === "string" ? { uid: meta.uid, resource_version: meta.resourceVersion } : undefined;
}
export function resourceIdentity(detail: ResourceDetail | undefined) { return objectIdentity(detail?.object); }

const base = (clusterId: string) => `/clusters/${clusterId}`;
const keys = {
  list: (cid: string, kind: string, ns: string) => ["clusters", cid, "workloads", kind, ns] as const,
  item: (cid: string, kind: string, ns: string, name: string) => ["clusters", cid, "workloads", kind, ns, name] as const,
};

export function useResources(clusterId: string, kind: ResourceKind, namespace: string) {
  return useQuery({
    queryKey: keys.list(clusterId, kind, namespace),
    queryFn: ({ signal }) => apiRequest<{ items: ResourceRow[]; truncated: boolean; coverage?: InventoryCoverage }>(`${base(clusterId)}/resources/${kind}`, { signal, query: { namespace: namespace || undefined } }),
    refetchInterval: 10_000,
    retry: false,
  });
}

export function useResource(clusterId: string, kind: ResourceKind, namespace: string | null, name: string | null) {
  return useQuery({
    queryKey: keys.item(clusterId, kind, namespace ?? "", name ?? ""),
    queryFn: ({ signal }) => apiRequest<ResourceDetail>(`${base(clusterId)}/resources/${kind}/${encodeURIComponent(namespace ?? "")}/${encodeURIComponent(name ?? "")}`, { signal }),
    enabled: Boolean(namespace && name),
    refetchOnMount: "always",
    refetchInterval: 5_000,
    retry: false,
  });
}

function useInvalidate(clusterId: string) {
  const client = useQueryClient();
  return () => client.invalidateQueries({ queryKey: ["clusters", clusterId] });
}

export function useScale(clusterId: string, kind: ResourceKind, expected?: ExpectedTarget) {
  const invalidate = useInvalidate(clusterId);
  return useMutation({
    mutationFn: ({ namespace, name, replicas }: { namespace: string; name: string; replicas: number }) =>
      api.post<ActionResult & { replicas: number; previous: number }>(`${base(clusterId)}/resources/${kind}/${namespace}/${name}/scale`, { replicas, expected_target: expected }),
    onSuccess: invalidate,
  });
}

export function useSetScalingPolicy(clusterId: string, expected?: ExpectedTarget, related?: ExpectedTarget) {
  const invalidate = useInvalidate(clusterId);
  return useMutation({
    mutationFn: ({ namespace, name, ...body }: { namespace: string; name: string; minimum: number; maximum: number; metric: "cpu" | "memory"; target_utilization: number; scale_down_stabilization_seconds: number }) =>
      api.put<Record<string, unknown>>(`${base(clusterId)}/deployments/${namespace}/${name}/scaling-policy`, { ...body, expected_target: expected, related_target: related }),
    onSuccess: invalidate,
  });
}

export function useDeleteScalingPolicy(clusterId: string, expected?: ExpectedTarget, related?: ExpectedTarget) {
  const invalidate = useInvalidate(clusterId);
  return useMutation({
    mutationFn: ({ namespace, name }: { namespace: string; name: string }) =>
      apiRequest<void>(`${base(clusterId)}/deployments/${namespace}/${name}/scaling-policy`, { method: "DELETE", body: { expected_target: expected, related_target: related, confirm: name } }),
    onSuccess: invalidate,
  });
}

export function useRestart(clusterId: string, kind: ResourceKind, expected?: ExpectedTarget) {
  const invalidate = useInvalidate(clusterId);
  return useMutation({
    mutationFn: ({ namespace, name }: { namespace: string; name: string }) =>
      api.post<ActionResult & { restarted_at: string }>(`${base(clusterId)}/resources/${kind}/${namespace}/${name}/restart`, { expected_target: expected }),
    onSuccess: invalidate,
  });
}

export function useDeleteResource(clusterId: string, kind: ResourceKind, expected?: ExpectedTarget) {
  const invalidate = useInvalidate(clusterId);
  return useMutation({
    mutationFn: ({ namespace, name }: { namespace: string; name: string }) =>
      apiRequest<void>(`${base(clusterId)}/resources/${kind}/${namespace}/${name}`, { method: "DELETE", query: { confirm: name, expected_uid: expected?.uid, expected_resource_version: expected?.resource_version } }),
    onSuccess: invalidate,
  });
}

export function useRollback(clusterId: string, expected?: ExpectedTarget) {
  const invalidate = useInvalidate(clusterId);
  return useMutation({
    mutationFn: ({ namespace, name, revision }: { namespace: string; name: string; revision: number }) =>
      api.post<ActionResult & { rolled_back_to: number; images: string[] }>(`${base(clusterId)}/deployments/${namespace}/${name}/rollback`, { revision, expected_target: expected }),
    onSuccess: invalidate,
  });
}

export function useCronJobTrigger(clusterId: string, expected?: ExpectedTarget) {
  const invalidate = useInvalidate(clusterId);
  return useMutation({
    mutationFn: ({ namespace, name, runToken }: { namespace: string; name: string; runToken: string }) =>
      api.post<TriggerResult>(`${base(clusterId)}/cronjobs/${namespace}/${name}/trigger`, { expected_target: expected, run_token: runToken }),
    onSuccess: invalidate,
  });
}

export function useCronJobSuspend(clusterId: string, expected?: ExpectedTarget) {
  const invalidate = useInvalidate(clusterId);
  return useMutation({
    mutationFn: ({ namespace, name, suspend }: { namespace: string; name: string; suspend: boolean }) =>
      api.post<{ suspend: boolean; active_jobs?: string[] }>(`${base(clusterId)}/cronjobs/${namespace}/${name}/suspend`, { suspend, expected_target: expected }),
    onSuccess: invalidate,
  });
}

export function useApply(clusterId: string) {
  const invalidate = useInvalidate(clusterId);
  return useMutation({
    gcTime: 0,
    mutationFn: (body: { manifest: string; namespace: string; dry_run: boolean; review_id?: string; confirm?: string; force_conflicts?: boolean; force_confirmation?: string; expected_target?: ExpectedTarget; secret_keys?: { keep: string[]; remove: string[] }; edit_mode?: "apply" | "replace" }) =>
      api.post<ApplyResponse>(`${base(clusterId)}/apply`, body),
    onSuccess: (data) => {
      if (!data.dry_run) void invalidate();
    },
  });
}

export function useRevealSecret(clusterId: string) {
  return useMutation({
    mutationFn: ({ namespace, name }: { namespace: string; name: string }) =>
      api.post<{ values: Record<string, { text: string; binary: boolean }> }>(`${base(clusterId)}/secrets/${namespace}/${name}/reveal`),
  });
}

export interface LogSnapshot { text: string; container: string | null; truncated: boolean }

/** A bounded log snapshot of exactly one container; failures keep the server's log state. */
export async function fetchLogs(
  clusterId: string,
  namespace: string,
  pod: string,
  options: { container?: string; tail: number; previous: boolean; timestamps: boolean; uid?: string },
  signal?: AbortSignal,
): Promise<LogSnapshot> {
  const response = await fetch(
    buildUrl(`${base(clusterId)}/pods/${namespace}/${pod}/logs`, {
      container: options.container,
      tail: options.tail,
      previous: options.previous || undefined,
      timestamps: options.timestamps || undefined,
      uid: options.uid,
    }),
    { signal, cache: "no-store" },
  );
  if (!response.ok) {
    let error = new ApiError(response.status, "request_failed", `Could not load logs (HTTP ${response.status})`);
    try {
      const body = (await response.json()) as { error?: { code?: string; message?: string; details?: Record<string, unknown> } };
      if (body.error?.message) error = new ApiError(response.status, body.error.code ?? "request_failed", body.error.message, body.error.details ?? {});
    } catch {
      /* keep default */
    }
    throw error;
  }
  return { text: await response.text(), container: response.headers.get("x-log-container"), truncated: response.headers.get("x-log-truncated") === "true" };
}

export function logStreamUrl(clusterId: string, namespace: string, pod: string, options: { container?: string; tail: number; timestamps: boolean; uid?: string }): string {
  return buildUrl(`${base(clusterId)}/pods/${namespace}/${pod}/logs/stream`, { container: options.container, tail: options.tail, timestamps: options.timestamps, uid: options.uid });
}

export function terminalUrl(clusterId: string, namespace: string, pod: string, container?: string, uid?: string): string {
  const scheme = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${scheme}//${window.location.host}${buildUrl(`${base(clusterId)}/pods/${namespace}/${pod}/exec`, { container, uid })}`;
}

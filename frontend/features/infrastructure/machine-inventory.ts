import type { InspectionChange, Machine } from "@/lib/api/types";
import { formatRelative } from "@/lib/format";

/** URL-held machine inventory state: filters (replaced while typing) and the selected machine (pushed). */
export const FILTER_KEYS = ["q", "provider", "lifecycle", "connectivity", "cluster", "connection"] as const;
export type FilterKey = (typeof FILTER_KEYS)[number];
export type MachineFilters = Record<FilterKey, string>;
export const UNASSIGNED = "unassigned";

export function machineInventoryState(query: URLSearchParams): { filters: MachineFilters; selected: string | null } {
  const filters = Object.fromEntries(FILTER_KEYS.map((key) => [key, query.get(key)?.trim() ?? ""])) as MachineFilters;
  return { filters, selected: query.get("machine") || null };
}

export function updateMachineInventory(
  query: URLSearchParams,
  values: Partial<Record<FilterKey | "machine", string | null>>,
): URLSearchParams {
  const next = new URLSearchParams(query);
  for (const [key, value] of Object.entries(values)) {
    if (value) next.set(key, value);
    else next.delete(key);
  }
  return next;
}

export function hasFilters(filters: MachineFilters): boolean {
  return FILTER_KEYS.some((key) => filters[key] !== "");
}

export function filterMachines(machines: Machine[], filters: MachineFilters): Machine[] {
  const text = filters.q.toLowerCase();
  return machines.filter((m) => {
    if (text) {
      const haystack = [m.name, m.ssh_host, ...m.addresses.map((a) => a.address), m.os_info.pretty_name, m.connection_name]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      if (!haystack.includes(text)) return false;
    }
    if (filters.provider && m.provider_type !== filters.provider) return false;
    if (filters.lifecycle && m.lifecycle_state !== filters.lifecycle) return false;
    if (filters.connectivity && m.connectivity_status !== filters.connectivity) return false;
    if (filters.cluster === UNASSIGNED ? m.cluster_id != null : filters.cluster && m.cluster_id !== filters.cluster) return false;
    if (filters.connection && m.provider_connection_id !== filters.connection) return false;
    return true;
  });
}

/** Where the selected machine is: shown, hidden by filters, or no longer in this inventory. Never swapped. */
export function selectionState(
  all: Machine[] | undefined,
  visible: Machine[],
  selected: string | null,
): "none" | "loading" | "visible" | "hidden" | "missing" {
  if (!selected) return "none";
  if (!all) return "loading";
  if (visible.some((m) => m.id === selected)) return "visible";
  return all.some((m) => m.id === selected) ? "hidden" : "missing";
}

export interface LivenessFact {
  state: Machine["connectivity_status"];
  /** True when the browser's copy is older than the freshness window, even if the server said reachable. */
  stale: boolean;
  checkedAt: string | null;
  /** Who produced the result: the periodic monitor, or an operation (linked by operationId). */
  source: "monitor" | "operation" | null;
  operationId: string | null;
}

export function livenessFact(m: Machine, now: number): LivenessFact {
  const window = (m.connectivity_stale_after_seconds ?? 90) * 1000;
  const checked = m.connectivity_checked_at ? Date.parse(m.connectivity_checked_at) : NaN;
  const stale = Number.isFinite(checked) && now - checked > window;
  const state = stale || !Number.isFinite(checked) ? "unknown" : m.connectivity_status;
  const checkedAt = m.connectivity_checked_at;
  const source = checkedAt ? (m.connectivity_source ?? null) : null;
  const operationId = source === "operation" ? (m.connectivity_operation_id ?? null) : null;
  return { state, stale, checkedAt, source, operationId };
}

export interface InspectionFact {
  state: "not_inspected" | "pass" | "warn" | "fail";
  pass: number;
  warn: number;
  fail: number;
  /** When the facts shown were gathered. */
  inspectedAt: string | null;
  /** Outcome of the latest attempt, which may be newer than the facts. */
  latest: "succeeded" | "partial" | "failed" | null;
  attemptedAt: string | null;
  error: string | null;
  /** The latest attempt did not produce these facts: they are older than it. */
  outdated: boolean;
}

export function inspectionFact(m: Machine): InspectionFact {
  const count = (status: "pass" | "warn" | "fail") => m.checks.filter((c) => c.status === status).length;
  const [pass, warn, fail] = [count("pass"), count("warn"), count("fail")];
  const state = !m.inspected_at || m.checks.length === 0 ? "not_inspected" : fail ? "fail" : warn ? "warn" : "pass";
  const latest = m.inspection_status ?? null;
  const attemptedAt = m.inspection_attempted_at ?? null;
  return {
    state,
    pass,
    warn,
    fail,
    inspectedAt: m.inspected_at,
    latest,
    attemptedAt,
    error: latest === "succeeded" ? null : (m.inspection_error ?? null),
    outdated: latest === "failed",
  };
}

const show = (value: string | number | null) => (value === null || value === "" ? "none" : String(value));

/** Same wording as the operation log ("Changed since the previous inspection: …"). */
export function describeChange(change: InspectionChange): string {
  if (change.kind === "check") {
    return `${change.label} check: ${show(change.before)} → ${change.after} (${change.reason})`;
  }
  return `${change.label}: ${show(change.before)} → ${show(change.after)}`;
}

/** The rule text that applies to a check's current status, from the published reference. */
export function checkRule(
  definition: { passes: string; warns: string; fails: string } | undefined,
  status: "pass" | "warn" | "fail",
): string | null {
  if (!definition) return null;
  return status === "pass" ? definition.passes : status === "warn" ? definition.warns : definition.fails;
}

export interface PowerFact {
  state: "not_managed" | "unknown" | "running" | "stopped" | "suspended";
  /** When the provider last reported it; null for unmanaged machines or before any report. */
  observedAt: string | null;
}

/** Provider power state, only for providers that control power; registered servers are not managed. */
export function powerFact(m: Machine, providerControlsPower: boolean): PowerFact {
  if (!providerControlsPower) return { state: "not_managed", observedAt: null };
  const observedAt = m.power_observed_at ?? null;
  return { state: observedAt ? m.power_state : "unknown", observedAt };
}

/** OpenSSH SHA-256 fingerprint, as printed by `ssh-keygen -lf` (padding optional). */
export function normalizeFingerprint(value: string): string | null {
  let text = value.trim();
  if (text.toLowerCase().startsWith("sha256:")) text = "SHA256:" + text.slice(7);
  text = text.replace(/=+$/, "");
  return /^SHA256:[A-Za-z0-9+/]{1,86}$/.test(text) ? text : null;
}

export const TRUST_LABEL: Record<NonNullable<Machine["host_key_trust"]>, string> = {
  first_use: "Trusted on first use",
  verified: "Verified against the fingerprint given at registration",
  retrusted: "Re-trusted after a confirmed key change",
};

export function distinctOptions(machines: Machine[]) {
  const providers = [...new Set(machines.map((m) => m.provider_type).filter((p): p is string => Boolean(p)))].sort();
  const clusters = new Map<string, string>();
  const connections = new Map<string, string>();
  for (const m of machines) {
    if (m.cluster_id && m.cluster_name) clusters.set(m.cluster_id, m.cluster_name);
    connections.set(m.provider_connection_id, m.connection_name ?? m.provider_connection_id);
  }
  const sorted = (map: Map<string, string>) => [...map.entries()].sort((a, b) => a[1].localeCompare(b[1]));
  return { providers, clusters: sorted(clusters), connections: sorted(connections) };
}

/** The last check against the provider as a sentence; undefined for registered SSH servers. */
export function providerCheckSummary(
  machine: Pick<Machine, "provider_type" | "provider_checked_at" | "provider_problems">,
  now: number = Date.now(),
): string | undefined {
  if (!machine.provider_type || machine.provider_type === "ssh") return undefined;
  if (!machine.provider_checked_at) return "Not checked against the provider yet";
  const when = formatRelative(machine.provider_checked_at, now);
  const problems = machine.provider_problems ?? [];
  return problems.length
    ? `${problems.map((p) => p.message).join(" ")} (checked ${when})`
    : `Matches the provider (checked ${when})`;
}

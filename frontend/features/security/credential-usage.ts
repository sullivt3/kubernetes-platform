// Pure helpers for the credentials page: where a credential is used and whether those users can still use it.
import type {
  Credential,
  CredentialRevalidationResult,
  CredentialUsage,
  CredentialUsageKind,
  CredentialUsageState,
} from "@/lib/api/types";

export const USAGE_KIND_LABEL: Record<CredentialUsageKind, string> = {
  machine: "Machine",
  provider_connection: "Provider connection",
  cluster: "Cluster",
  notification_destination: "Notification destination",
};

export const USAGE_STATE: Record<CredentialUsageState, { label: string; tone: "ok" | "bad" | "warn" | "muted" }> = {
  ok: { label: "Working", tone: "ok" },
  failing: { label: "Refused", tone: "bad" },
  needs_check: { label: "Needs a check", tone: "warn" },
  unchecked: { label: "Not checked", tone: "muted" },
  other_issue: { label: "Other problem", tone: "muted" },
};

/** Where to go to see (and re-check) a user of the credential. */
export function usageHref(usage: CredentialUsage): string {
  switch (usage.kind) {
    case "machine":
      return `/infrastructure/machines/${usage.id}`;
    case "provider_connection":
      return "/infrastructure/providers";
    case "cluster":
      return `/kubernetes/clusters/${usage.id}?tab=settings`;
    case "notification_destination":
      return "/ops/alerts";
  }
}

export type CredentialStatus = "unused" | "failing" | "needs_check" | "in_use" | "unknown";

export function credentialStatus(credential: Credential): CredentialStatus {
  const usage = credential.usage;
  if (!usage) return "unknown";
  if (usage.total === 0) return "unused";
  if (usage.failing > 0) return "failing";
  if (usage.needs_check > 0) return "needs_check";
  return "in_use";
}

export const CREDENTIAL_FILTERS = ["all", "in_use", "unused", "failing", "needs_check"] as const;
export type CredentialFilter = (typeof CREDENTIAL_FILTERS)[number];

export const FILTER_LABEL: Record<CredentialFilter, string> = {
  all: "All credentials",
  in_use: "In use",
  unused: "Unused",
  failing: "Refused somewhere",
  needs_check: "Needs a check",
};

export function filterCredentials(items: Credential[], filter: CredentialFilter): Credential[] {
  if (filter === "all") return items;
  return items.filter((c) => {
    const status = credentialStatus(c);
    if (filter === "in_use") return status !== "unused" && status !== "unknown";
    return status === filter;
  });
}

export function parseFilter(value: string | null): CredentialFilter {
  return (CREDENTIAL_FILTERS as readonly string[]).includes(value ?? "") ? (value as CredentialFilter) : "all";
}

export function usageCountText(total: number): string {
  if (total === 0) return "Unused";
  return total === 1 ? "1 user" : `${total} users`;
}

export function revalidationSummary(results: CredentialRevalidationResult[]): string {
  const started = results.filter((r) => r.status === "started").length;
  const skipped = results.length - started;
  const parts = [started === 1 ? "1 check started" : `${started} checks started`];
  if (skipped) parts.push(`${skipped} skipped`);
  return parts.join(", ");
}

/** Users the platform can re-check now (machines, provider connections, clusters). */
export function revalidatable(usages: CredentialUsage[]): number {
  return usages.filter((u) => u.revalidatable).length;
}

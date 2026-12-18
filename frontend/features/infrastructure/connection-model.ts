import type { ProviderConnection, TlsMode, ValidationFailureCode } from "@/lib/api/types";

const TERMINAL = new Set(["succeeded", "failed", "cancelled"]);

/**
 * What to show for a connection's status. "Validating" only while a validation operation is
 * actually running; a connection that was never validated (or whose last run was cancelled)
 * says so instead of spinning.
 */
export type ConnectionState = "validating" | "connected" | "failed" | "not_validated";

export function connectionState(connection: Pick<ProviderConnection, "status" | "validation">): ConnectionState {
  if (connection.validation && !TERMINAL.has(connection.validation.status)) return "validating";
  if (connection.status === "connected") return "connected";
  if (connection.status === "error") return "failed";
  return "not_validated";
}

/** What each validation failure means and what to do about it. */
export const FAILURE_EXPLANATION: Record<ValidationFailureCode, { label: string; hint: string }> = {
  auth_failed: {
    label: "Credential refused",
    hint: "The provider rejected the credential or it lacks a permission. Check the credential (replace its secret under Security → Credentials) and the account's permissions, then validate again.",
  },
  tls_failed: {
    label: "Certificate not trusted",
    hint: "The endpoint answered but its certificate did not verify. Check the address, or supply the CA certificate or the certificate's SHA-256 fingerprint.",
  },
  unreachable: {
    label: "Not reachable",
    hint: "No answer from the endpoint. Check the address and port, DNS, and any firewall or proxy between the platform's worker and the provider.",
  },
  rejected: {
    label: "Not usable",
    hint: "The provider was reached and accepted the credential, but something it needs is missing or offline (see the message).",
  },
  identity_changed: {
    label: "Different account or engine",
    hint: "Validation reached a different account, project or Docker engine than the one this connection's machines belong to. Restore the previous credential or configuration, or create a separate connection for the new one.",
  },
  failed: {
    label: "Validation failed",
    hint: "The provider returned an error (see the message). Fix the cause, then validate again.",
  },
};

/** How a connection's TLS is verified, in words. */
export const TLS_LABEL: Record<TlsMode, { label: string; tone: "success" | "neutral" | "warning" }> = {
  system_trust: { label: "Verified (system CAs)", tone: "success" },
  ca_bundle: { label: "Verified (supplied CA)", tone: "success" },
  pinned: { label: "Pinned certificate", tone: "success" },
  not_verified: { label: "Not verified", tone: "warning" },
  local_socket: { label: "Local socket (no TLS)", tone: "neutral" },
  not_applicable: { label: "—", tone: "neutral" },
};

/** Identity fields that are locked because machines live behind their current value. */
export function lockedFields(connection: Pick<ProviderConnection, "identity_fields" | "machine_count">): string[] {
  return connection.machine_count > 0 ? connection.identity_fields : [];
}

/** The identity fields an edit would change (a server refuses these while machines exist). */
export function changedIdentity(
  connection: Pick<ProviderConnection, "identity_fields" | "config">,
  config: Record<string, unknown>,
): string[] {
  const same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
  return connection.identity_fields.filter((field) => !same(connection.config[field], config[field]));
}

// Pure helpers for workload actions, logs and terminals (Phase 2 Step 11).

import { ApiError } from "@/lib/api/client";

/** Why a log or shell is not shown, as the server classifies it. */
export type LogState =
  | "choose_container"
  | "unknown_container"
  | "unsupported_container"
  | "no_previous"
  | "not_started"
  | "not_running"
  | "replaced"
  | "denied"
  | "unavailable"
  | "limit";

export interface LogProblem { state: LogState | "error"; message: string }

const KNOWN: readonly string[] = ["choose_container", "unknown_container", "unsupported_container", "no_previous", "not_started", "not_running", "replaced", "denied", "unavailable", "limit"];

/** Turn a failed log/terminal request into a distinct, explained state. */
export function logProblem(error: unknown): LogProblem {
  if (error instanceof ApiError) {
    const state = typeof error.details.log_state === "string" && KNOWN.includes(error.details.log_state) ? (error.details.log_state as LogState) : error.status === 403 ? "denied" : error.isUnavailable ? "unavailable" : "error";
    return { state, message: error.message };
  }
  return { state: "error", message: error instanceof Error ? error.message : "Logs could not be loaded." };
}

/** States that describe the container rather than a failure. */
export const LOG_STATE_TONE: Record<LogProblem["state"], "info" | "warning" | "error"> = {
  choose_container: "info",
  unknown_container: "warning",
  unsupported_container: "info",
  no_previous: "info",
  not_started: "info",
  not_running: "info",
  replaced: "warning",
  denied: "error",
  unavailable: "warning",
  limit: "warning",
  error: "error",
};

export const MAX_LOG_LINES = 5000;
export const MAX_LOG_CHARS = 4 * 1024 * 1024;
export const FOLLOW_TAIL_MAX = 5000;

/** Append lines, keeping at most `maxLines` lines and `maxChars` characters (oldest dropped). */
export function appendBounded(previous: string[], added: string[], maxLines = MAX_LOG_LINES, maxChars = MAX_LOG_CHARS): { lines: string[]; dropped: number } {
  const lines = [...previous, ...added];
  let start = Math.max(0, lines.length - maxLines);
  let chars = 0;
  for (let i = lines.length - 1; i >= start; i -= 1) {
    chars += lines[i].length + 1;
    if (chars > maxChars) {
      start = i + 1;
      break;
    }
  }
  return { lines: start ? lines.slice(start) : lines, dropped: start };
}

/** Why a follow session ended, in words. */
export function followEnd(reason: string | undefined): string {
  switch (reason) {
    case "time": return "Following stopped after the 15-minute session limit. Follow again to continue.";
    case "limit": return "Following stopped at the 16 MiB session output limit. Follow again to continue.";
    case "access": return "Following stopped because your sign-in, permission or cluster access changed.";
    case "error": return "Following stopped: Kubernetes ended the stream with an error.";
    case "ended": return "The log stream ended (the container stopped or Kubernetes closed it).";
    default: return "The log stream closed.";
  }
}

export interface ContainerState { name: string; type: "regular" | "init" | "ephemeral"; state: string; reason?: string | null; started: boolean; previous_logs: boolean; restarts: number }

/** Rows from the server, or plain names (regular containers) when the Pod's status was not returned. */
export function containerRows(states: ContainerState[] | undefined, names: string[]): ContainerState[] {
  return states?.length ? states : names.map((name) => ({ name, type: "regular", state: "unknown", started: true, previous_logs: true, restarts: 0 }));
}

/** Label a container in a chooser so init/ephemeral and non-running ones are obvious. */
export function containerLabel(c: ContainerState): string {
  const kind = c.type === "regular" ? "" : ` (${c.type})`;
  const state = c.state === "running" ? "" : ` · ${c.reason ?? c.state}`;
  return `${c.name}${kind}${state}`;
}

/** Terminal WebSocket close codes from the server, explained. */
export function terminalClose(code: number, reason: string): string | null {
  if (code === 1000 || code === 1005) return null;
  if (code === 4403) return reason === "session or permission changed" ? "Session closed: your sign-in, permission or cluster access changed." : `Refused: ${reason || "permission denied"}.`;
  if (code === 4404) return `Refused: ${reason || "the Pod or cluster was not found"}.`;
  if (code === 4409) return `Refused: ${reason || "the Pod or container changed"}.`;
  if (code === 4422 || code === 4400) return `Refused: ${reason || "invalid terminal target"}.`;
  if (code === 4401) return "Refused: sign in again.";
  if (code >= 4000) return `Refused: ${reason || code}.`;
  return "Connection lost. Open the shell again to reconnect; nothing reconnects automatically.";
}

/** Requested generation versus what the controller has observed, for an accepted action. */
export interface ActionRecord { label: string; generation?: number | null }
export type ActionProgress = "accepted" | "observed" | "replaced";

export function actionProgress(record: ActionRecord, object: Record<string, unknown> | undefined): ActionProgress {
  const meta = (object?.metadata ?? {}) as { generation?: number };
  const status = (object?.status ?? {}) as { observedGeneration?: number };
  if (typeof record.generation !== "number") return "accepted";
  if (typeof meta.generation === "number" && meta.generation < record.generation) return "replaced";
  return typeof status.observedGeneration === "number" && status.observedGeneration >= record.generation ? "observed" : "accepted";
}

/** A fresh client run token for one confirmed "Run now" (reused on retry of that same run). */
export function newRunToken(random: () => number = Math.random): string {
  const alphabet = "abcdefghijklmnopqrstuvwxyz0123456789";
  return Array.from({ length: 12 }, () => alphabet[Math.floor(random() * alphabet.length)]).join("");
}

interface Cause { field?: string | null; reason?: string | null; message?: string | null }

/** A rejection's value-free causes from an API error, for listing under its message. */
export function rejectionCauses(error: unknown): Cause[] {
  if (!(error instanceof ApiError) || !Array.isArray(error.details.causes)) return [];
  return (error.details.causes as Cause[]).filter((c) => c && typeof c.message === "string").slice(0, 50);
}

/** One line for an error toast or banner: the server message already names fields and reasons. */
export function errorText(error: unknown, fallback = "The request failed. Inspect current state before retrying."): string {
  if (error instanceof ApiError) {
    const fields = Array.isArray(error.details.fields) ? (error.details.fields as unknown[]).filter((f): f is string => typeof f === "string") : [];
    const named = fields.filter((f) => !error.message.includes(f));
    return named.length ? `${error.message} Fields: ${named.join(", ")}` : error.message;
  }
  return error instanceof Error ? error.message : fallback;
}

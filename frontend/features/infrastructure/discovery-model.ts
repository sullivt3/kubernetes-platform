import type { NetworkScanResult, OperationStatus, ScanOutcome } from "@/lib/api/types";

/** Labels for each target outcome, in the order they are shown. */
export const OUTCOMES: { key: ScanOutcome; label: string; meaning: string }[] = [
  { key: "ssh", label: "SSH found", meaning: "Answered with an SSH greeting." },
  { key: "refused", label: "Refused", meaning: "The address answered, but nothing listens on the port." },
  { key: "timed_out", label: "Timed out", meaning: "No answer within the timeout: no host, or a firewall drops it." },
  { key: "unreachable", label: "Unreachable", meaning: "No route to the address, or another network error." },
  { key: "not_ssh", label: "No SSH greeting", meaning: "Something accepted the connection but did not speak SSH." },
  { key: "skipped", label: "Not probed", meaning: "The scan stopped before reaching it." },
];

const IPV4 = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/;
const validIpv4 = (text: string) => {
  const m = IPV4.exec(text);
  return Boolean(m && m.slice(1).every((part) => Number(part) <= 255));
};

/**
 * How many addresses one range entry covers, as the server counts them (a CIDR larger than
 * /31 excludes its network and broadcast addresses). Null when the entry is not understood
 * here (for example IPv6): the server still checks it.
 */
export function countAddresses(entry: string): number | null {
  const item = entry.trim();
  const range = /^(\d{1,3}(?:\.\d{1,3}){3})-(\d{1,3})$/.exec(item);
  if (range) {
    if (!validIpv4(range[1])) return null;
    const start = Number(range[1].split(".")[3]);
    const end = Number(range[2]);
    return end <= 255 && end >= start ? end - start + 1 : null;
  }
  const cidr = /^(\d{1,3}(?:\.\d{1,3}){3})\/(\d{1,2})$/.exec(item);
  if (cidr) {
    const prefix = Number(cidr[2]);
    if (!validIpv4(cidr[1]) || prefix > 32) return null;
    const size = 2 ** (32 - prefix);
    return size > 2 ? size - 2 : size;
  }
  return validIpv4(item) ? 1 : null;
}

export interface ProbeEstimate {
  addresses: number;
  probes: number;
  /** Entries this estimate could not count (left to the server). */
  unknown: string[];
  tooMany: boolean;
}

export function estimateProbes(ranges: string[], ports: number[], maxProbes: number): ProbeEstimate {
  let addresses = 0;
  const unknown: string[] = [];
  for (const entry of ranges) {
    const n = countAddresses(entry);
    if (n === null) unknown.push(entry);
    else addresses += n;
  }
  const probes = addresses * ports.length;
  return { addresses, probes, unknown, tooMany: probes > maxProbes };
}

export type ScanState = "running" | "succeeded" | "partial" | "cancelled_early" | "failed";

export interface ScanView {
  state: ScanState;
  result: NetworkScanResult | null;
  probed: number;
  total: number | null;
  counts: Partial<Record<ScanOutcome, number>>;
}

/** What a scan operation shows: a cancelled scan with results is partial, not empty. */
export function scanView(op: { status: OperationStatus; result: unknown; progress: number }): ScanView {
  const result = (op.result as NetworkScanResult | null) ?? null;
  const hosts = result?.hosts ?? [];
  const counts = result?.counts ?? (result ? { ssh: hosts.length } : {});
  const total = result?.total ?? null;
  const probed = result?.scanned ?? 0;
  let state: ScanState;
  if (op.status === "failed") state = "failed";
  else if (op.status === "succeeded") state = result?.complete === false ? "partial" : "succeeded";
  else if (op.status === "cancelled") state = result ? "partial" : "cancelled_early";
  else state = "running";
  return { state, result, probed, total, counts };
}

/** The targets with one outcome, as "address:port" (SSH servers come from `hosts`). */
export function targetsWith(result: NetworkScanResult | null, outcome: ScanOutcome): string[] {
  if (!result) return [];
  if (outcome === "ssh") return result.hosts.map((h) => `${h.address.includes(":") ? `[${h.address}]` : h.address}:${h.port}`);
  return result.targets?.[outcome] ?? [];
}

"use client";

import { AlertTriangle, Ban, Plus, Radar, ServerOff, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { EmptyState, PageHeader, TableSkeleton } from "@/components/common/page";
import { OperationStatusBadge, StatusPill } from "@/components/common/status";
import { useCan } from "@/components/providers/auth";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api/client";
import { useCancelOperation, useOperations } from "@/lib/api/hooks";
import { useNetworkDiscoveryLimits, useNetworkScan, useOperationResult } from "@/lib/api/infra";
import type { NetworkDiscoveryLimits, NetworkHost, ScanOutcome } from "@/lib/api/types";
import { formatRelative } from "@/lib/format";
import { cn } from "@/lib/utils";
import { OUTCOMES, estimateProbes, scanView, targetsWith } from "./discovery-model";
import { RegisterDialog } from "./machines";

const SHOWN = 500;
const number = (n: number) => n.toLocaleString("en-US");
const STICKY = "sticky right-0 z-10 bg-card shadow-[inset_1px_0_0_var(--border)]";

function LimitsNote({ limits }: { limits: NetworkDiscoveryLimits | undefined }) {
  if (!limits) return null;
  return (
    <ul aria-label="Scan limits" className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
      <li>
        {limits.public_ranges_allowed
          ? "Public ranges allowed by the administrator"
          : "Private, loopback and link-local ranges only"}
      </li>
      <li>Up to {number(limits.max_probes)} probes (addresses × ports)</li>
      <li>
        {limits.max_ranges} ranges, {limits.max_ports} ports at most
      </li>
      <li>
        Timeout {limits.timeout_seconds.min}–{limits.timeout_seconds.max} s per probe
      </li>
      <li>{limits.concurrency} probes at once</li>
      <li>
        {limits.scans_per_user} running scan{limits.scans_per_user === 1 ? "" : "s"} per user
      </li>
      <li className="flex items-center gap-1">
        <ShieldCheck className="size-3.5" /> No credentials are sent; only the SSH greeting is read
      </li>
    </ul>
  );
}

function InventoryCell({ host }: { host: NetworkHost }) {
  const match = host.inventory;
  if (match) {
    return (
      <div>
        <Link className="underline-offset-4 hover:underline" href={`/infrastructure/machines/${match.machine_id}`}>
          <StatusPill tone={match.match === "endpoint" ? "success" : "info"}>{match.name}</StatusPill>
        </Link>
        <p className="mt-1 text-[11px] text-muted-foreground">
          {match.match === "endpoint" ? "Registered at this address and port" : "A known address of this machine, on another endpoint"}
        </p>
      </div>
    );
  }
  if (host.registered_as) return <StatusPill tone="success">{host.registered_as}</StatusPill>;
  return <span className="text-sm text-muted-foreground">Not in the inventory</span>;
}

function ScanResults({ operationId, canWrite }: { operationId: string; canWrite: boolean }) {
  const op = useOperationResult(operationId);
  const cancel = useCancelOperation();
  const [registering, setRegistering] = useState<NetworkHost | null>(null);
  const [outcome, setOutcome] = useState<ScanOutcome>("ssh");
  if (!op.data) return <TableSkeleton rows={3} columns={4} />;
  const view = scanView(op.data);
  const hosts = view.result?.hosts ?? [];
  const running = view.state === "running";
  const cancelling = op.data.status === "cancelling";
  const others = targetsWith(view.result, outcome);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3 text-sm text-muted-foreground">
        <OperationStatusBadge status={op.data.status} />
        {view.state === "partial" && <StatusPill tone="warning" icon={AlertTriangle}>Partial</StatusPill>}
        {running && <span>{Math.round(op.data.progress * 100)}% probed</span>}
        {(view.state === "succeeded" || view.state === "partial") && (
          <span>
            {hosts.length} SSH server{hosts.length === 1 ? "" : "s"} in {number(view.probed)}
            {view.total !== null && view.total !== view.probed ? ` of ${number(view.total)}` : ""} probes
          </span>
        )}
        {view.state === "failed" && <span className="text-red-300">{op.data.error?.message}</span>}
        <Link className="text-xs underline underline-offset-4" href={`/operations/${operationId}`}>Operation log</Link>
        {running && canWrite && (
          <Button
            size="sm"
            variant="outline"
            className="ml-auto"
            disabled={cancelling || cancel.isPending}
            onClick={() =>
              cancel.mutate(operationId, {
                onSuccess: () => toast.info("Stopping the scan after the probes in flight"),
                onError: (e) => toast.error("Could not cancel the scan", { description: e.message }),
              })
            }
          >
            <Ban /> {cancelling ? "Stopping…" : "Cancel scan"}
          </Button>
        )}
      </div>
      {view.state === "partial" && (
        <div role="status" className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm">
          <p className="font-medium">
            This scan was stopped after {number(view.probed)}
            {view.total !== null ? ` of ${number(view.total)}` : ""} probes. The results below are partial.
          </p>
          <p className="text-xs text-muted-foreground">
            {view.total !== null && view.total > view.probed
              ? `${number(view.total - view.probed)} targets were not probed; scan again to cover them.`
              : "Scan again to cover the rest."}
          </p>
        </div>
      )}
      {view.state === "cancelled_early" && (
        <EmptyState icon={Ban} title="Cancelled before any results" description="The scan stopped before it recorded any probes." />
      )}

      {view.result && (
        <div role="group" aria-label="Show targets by outcome" className="flex flex-wrap gap-1.5">
          {OUTCOMES.map(({ key, label, meaning }) => {
            const count = view.counts[key];
            if (count === undefined) return null;
            return (
              <Button
                key={key}
                size="xs"
                variant={outcome === key ? "secondary" : "outline"}
                aria-pressed={outcome === key}
                title={meaning}
                onClick={() => setOutcome(key)}
              >
                {label} <span className="tabular-nums text-muted-foreground">{number(count)}</span>
              </Button>
            );
          })}
        </div>
      )}

      {outcome === "ssh" && (view.state === "succeeded" || view.state === "partial") && hosts.length === 0 && (
        <EmptyState
          icon={ServerOff}
          title="No SSH servers found"
          description={
            view.state === "partial"
              ? "Nothing answered with an SSH greeting before the scan was stopped."
              : "Nothing answered with an SSH greeting on the scanned addresses and ports."
          }
        />
      )}
      {outcome === "ssh" && hosts.length > 0 && (
        <Table containerClassName="scrollbar-visible">
          <TableHeader>
            <TableRow>
              <TableHead>Address</TableHead>
              <TableHead>Operating system (from banner)</TableHead>
              <TableHead>SSH banner</TableHead>
              <TableHead>Inventory</TableHead>
              {canWrite && <TableHead className={cn(STICKY, "w-28")}><span className="sr-only">Actions</span></TableHead>}
            </TableRow>
          </TableHeader>
          <TableBody>
            {hosts.map((h) => {
              const registered = h.inventory?.match === "endpoint" || Boolean(h.registered_as);
              return (
                <TableRow key={`${h.address}:${h.port}`} className="group" data-host={`${h.address}:${h.port}`}>
                  <TableCell>
                    <p className="font-mono text-sm">{h.address}:{h.port}</p>
                    {h.hostname && <p className="text-xs text-muted-foreground">{h.hostname}</p>}
                  </TableCell>
                  <TableCell className="text-sm">
                    {h.os_hint ?? <span className="text-muted-foreground">Unknown</span>}
                    <p className="text-[11px] text-muted-foreground">A hint only; inspection reads the real OS</p>
                  </TableCell>
                  <TableCell className="max-w-80 truncate font-mono text-xs text-muted-foreground" title={h.banner}>{h.banner}</TableCell>
                  <TableCell><InventoryCell host={h} /></TableCell>
                  {canWrite && (
                    <TableCell className={cn(STICKY, "text-right group-hover:bg-[color-mix(in_oklab,var(--muted)_50%,var(--card))]")}>
                      {!registered && (
                        <Button size="xs" variant="outline" onClick={() => setRegistering(h)} aria-label={`Register ${h.address}:${h.port}`}>
                          <Plus /> Register
                        </Button>
                      )}
                    </TableCell>
                  )}
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      )}
      {outcome !== "ssh" && (
        <div>
          <p className="mb-2 text-xs text-muted-foreground">{OUTCOMES.find((o) => o.key === outcome)?.meaning}</p>
          {others.length === 0 ? (
            <p className="text-sm text-muted-foreground">No targets with this outcome.</p>
          ) : (
            <>
              <ul aria-label={`${OUTCOMES.find((o) => o.key === outcome)?.label} targets`} className="grid grid-cols-[repeat(auto-fill,minmax(11rem,1fr))] gap-1 font-mono text-xs">
                {others.slice(0, SHOWN).map((target) => <li key={target}>{target}</li>)}
              </ul>
              {others.length > SHOWN && (
                <p className="mt-2 text-xs text-muted-foreground">
                  Showing the first {SHOWN} of {number(others.length)}; the operation result has them all.
                </p>
              )}
            </>
          )}
        </div>
      )}
      <RegisterDialog
        open={canWrite && registering !== null}
        onOpenChange={(open) => !open && setRegistering(null)}
        initial={registering ? { host: registering.address, port: String(registering.port), name: suggestName(registering) } : undefined}
        note={
          registering && (
            <>
              Found by a network scan. Only the address and port are taken from it: the SSH banner is not
              verified, and nothing is trusted from it. The host key is checked at first contact (or against the
              fingerprint you enter below), and inspection reads the real operating system.
            </>
          )
        }
      />
    </div>
  );
}

function suggestName(host: NetworkHost): string {
  const base = (host.hostname?.split(".")[0] ?? `host-${host.address.replace(/[.:]/g, "-")}`).toLowerCase();
  return base.replace(/[^a-z0-9-]/g, "-").replace(/^-+|-+$/g, "").slice(0, 63);
}

export function NetworkDiscoveryPage() {
  const scan = useNetworkScan();
  const limits = useNetworkDiscoveryLimits();
  const canWrite = useCan("infrastructure.write");
  const recent = useOperations({ type: "network.discover", limit: 10 });
  const [ranges, setRanges] = useState("");
  const [ports, setPorts] = useState("22");
  const [timeout, setTimeoutValue] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const rangeList = ranges.split(/[\s,]+/).map((r) => r.trim()).filter(Boolean);
  const portList = ports.split(/[\s,]+/).filter(Boolean).map(Number);
  const portsValid = portList.length > 0 && portList.every((p) => Number.isInteger(p) && p > 0 && p < 65536);
  const bounds = limits.data;
  const timeoutNumber = timeout.trim() === "" ? undefined : Number(timeout);
  const timeoutValid =
    timeoutNumber === undefined ||
    (bounds ? timeoutNumber >= bounds.timeout_seconds.min && timeoutNumber <= bounds.timeout_seconds.max : timeoutNumber > 0);
  const estimate = bounds ? estimateProbes(rangeList, portsValid ? portList : [], bounds.max_probes) : null;
  const tooManyRanges = bounds ? rangeList.length > bounds.max_ranges : false;
  const tooManyPorts = bounds ? portList.length > bounds.max_ports : false;
  const current = selected ?? recent.data?.items[0]?.id ?? null;
  const ready =
    rangeList.length > 0 && portsValid && timeoutValid && !estimate?.tooMany && !tooManyRanges && !tooManyPorts;

  const submit = () => {
    setError(null);
    scan.mutate(
      { ranges: rangeList, ports: portList, ...(timeoutNumber !== undefined ? { timeout_seconds: timeoutNumber } : {}) },
      {
        onSuccess: (op) => {
          setSelected(op.id);
          toast.info("Scan started");
        },
        onError: (e) => setError(e instanceof ApiError ? e.message : String(e)),
      },
    );
  };

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Infrastructure"
        title="Network discovery"
        description="Find Linux servers by probing address ranges for SSH. Probes only read the SSH greeting; no credentials are sent. Register what you find to inspect it properly."
      />
      <Card>
        <CardContent className="space-y-4">
          {canWrite ? (
            <div className="grid gap-4 md:grid-cols-[1fr_10rem_8rem_auto] md:items-start">
              <div className="space-y-1.5">
                <Label htmlFor="d-ranges">Address ranges</Label>
                <Textarea
                  id="d-ranges"
                  rows={2}
                  value={ranges}
                  onChange={(e) => setRanges(e.target.value)}
                  placeholder="192.168.1.0/24, 10.0.0.10-40, 10.0.5.7"
                  className="font-mono text-xs"
                />
                <p className="text-xs text-muted-foreground" aria-live="polite">
                  CIDRs, last-octet ranges or single addresses.
                  {estimate && rangeList.length > 0 && (
                    <span className={cn(estimate.tooMany && "text-red-300")}>
                      {" "}
                      {estimate.unknown.length ? "At least " : ""}
                      {number(estimate.addresses)} address{estimate.addresses === 1 ? "" : "es"} × {portsValid ? portList.length : 0} port
                      {portList.length === 1 ? "" : "s"} = {number(estimate.probes)} probes
                      {estimate.tooMany ? ` (more than ${number(bounds!.max_probes)}; narrow the ranges)` : ""}.
                    </span>
                  )}
                  {tooManyRanges && <span className="text-red-300"> At most {bounds!.max_ranges} ranges.</span>}
                </p>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="d-ports">SSH ports</Label>
                <Input id="d-ports" value={ports} onChange={(e) => setPorts(e.target.value)} className="font-mono text-xs" aria-invalid={!portsValid || tooManyPorts} />
                <p className={cn("text-xs text-muted-foreground", (!portsValid || tooManyPorts) && "text-red-300")}>
                  {!portsValid ? "Ports 1–65535, comma-separated" : tooManyPorts ? `At most ${bounds!.max_ports} ports` : "Comma-separated"}
                </p>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="d-timeout">Timeout (s)</Label>
                <Input
                  id="d-timeout"
                  inputMode="decimal"
                  value={timeout}
                  onChange={(e) => setTimeoutValue(e.target.value)}
                  placeholder={bounds ? String(bounds.timeout_seconds.default) : "1.5"}
                  className="font-mono text-xs"
                  aria-invalid={!timeoutValid}
                />
                <p className={cn("text-xs text-muted-foreground", !timeoutValid && "text-red-300")}>
                  {bounds ? `${bounds.timeout_seconds.min}–${bounds.timeout_seconds.max} s per probe` : "Per probe"}
                </p>
              </div>
              <Button onClick={submit} disabled={!ready || scan.isPending} className="md:mt-6">
                <Radar /> {scan.isPending ? "Starting…" : "Scan"}
              </Button>
              {error && <p role="alert" className="rounded border border-red-500/30 bg-red-500/5 p-2 text-sm text-red-300 md:col-span-4">{error}</p>}
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">
              Your role can view scans and their results, but not start, cancel or register from them.
            </p>
          )}
          {limits.isError ? (
            <p className="text-xs text-red-300">Could not load the scan limits: {limits.error.message}</p>
          ) : (
            <LimitsNote limits={bounds} />
          )}
        </CardContent>
      </Card>

      <div className="grid gap-6 lg:grid-cols-[16rem_1fr]">
        <div className="space-y-2">
          <p className="text-sm font-medium">Recent scans</p>
          {recent.isLoading && <TableSkeleton rows={3} columns={1} />}
          {recent.data?.items.length === 0 && <p className="text-sm text-muted-foreground">No scans yet.</p>}
          <ul className="space-y-1">
            {recent.data?.items.map((op) => (
              <li key={op.id}>
                <button
                  type="button"
                  onClick={() => setSelected(op.id)}
                  aria-current={current === op.id ? "true" : undefined}
                  className={cn(
                    "w-full rounded-md border px-3 py-2 text-left text-sm transition-colors hover:bg-muted/40",
                    current === op.id ? "border-primary/50 bg-muted/40" : "border-border/60",
                  )}
                >
                  <p className="truncate">{op.title.replace("Network discovery ", "")}</p>
                  <p className="flex items-center gap-2 text-xs text-muted-foreground">
                    {formatRelative(op.created_at)} · <OperationStatusBadge status={op.status} />
                  </p>
                </button>
              </li>
            ))}
          </ul>
        </div>
        <div>
          {current ? (
            <ScanResults key={current} operationId={current} canWrite={canWrite} />
          ) : (
            <EmptyState icon={Radar} title="No scan selected" description={canWrite ? "Run a scan to find servers on your network." : "No scans have been run yet."} />
          )}
        </div>
      </div>
    </div>
  );
}

"use client";

import {
  AlertTriangle,
  CheckCircle2,
  ChevronRight,
  KeyRound,
  MoreHorizontal,
  Pencil,
  Play,
  Plus,
  Power,
  RefreshCw,
  Rocket,
  RotateCcw,
  SearchX,
  Server,
  ShieldAlert,
  Trash2,
  XCircle,
  Zap,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Fragment, useEffect, useState } from "react";
import { toast } from "sonner";

import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { EmptyState, ErrorState, PageHeader, TableSkeleton } from "@/components/common/page";
import { StatusPill } from "@/components/common/status";
import { useCan } from "@/components/providers/auth";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ApiError } from "@/lib/api/client";
import { MachineNetwork } from "./machine-network";
import {
  useCredentials,
  useDeleteMachine,
  useInspectMachine,
  useMachineInspectionReference,
  useMachines,
  useProviders,
  useRegisterMachine,
  useUpdateMachineAddress,
} from "@/lib/api/hooks";
import { type PowerAction, useDestroyMachine, usePowerMachine } from "@/lib/api/infra";
import type { Machine, MachineState } from "@/lib/api/types";
import { formatRelative } from "@/lib/format";
import { cn } from "@/lib/utils";
import {
  UNASSIGNED,
  checkRule,
  describeChange,
  distinctOptions,
  filterMachines,
  hasFilters,
  inspectionFact,
  livenessFact,
  machineInventoryState,
  normalizeFingerprint,
  TRUST_LABEL,
  powerFact,
  selectionState,
  updateMachineInventory,
  type FilterKey,
  providerCheckSummary,
} from "./machine-inventory";

const NAME_PATTERN = /^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$/;
const POWER_LABEL: Record<PowerAction, string> = { start: "Starting", stop: "Stopping", reboot: "Rebooting" };

export function MachineStateBadge({ state, provisioned = false }: { state: MachineState; provisioned?: boolean }) {
  switch (state) {
    case "ready":
      return <StatusPill tone="success" icon={CheckCircle2}>Ready</StatusPill>;
    case "requested":
    case "provisioning":
      return <StatusPill tone="info" icon={RefreshCw} spin>{provisioned ? "Provisioning" : "Inspecting"}</StatusPill>;
    case "deprovisioning":
      return <StatusPill tone="warning" icon={RefreshCw} spin>Destroying</StatusPill>;
    case "unreachable":
      return <StatusPill tone="warning" icon={AlertTriangle}>Unreachable</StatusPill>;
    case "error":
      return <StatusPill tone="danger" icon={XCircle}>Not ready</StatusPill>;
    default:
      return <StatusPill tone="neutral">{state}</StatusPill>;
  }
}

export function primaryAddress(machine: Machine): string | undefined {
  return machine.addresses.find((a) => a.type === "primary")?.address;
}

const LIFECYCLE_STATES: MachineState[] = ["requested", "provisioning", "ready", "unreachable", "error", "deprovisioning"];

function FactTime({ children }: { children: React.ReactNode }) {
  return <p className="mt-1 text-[11px] text-muted-foreground">{children}</p>;
}

export function LivenessCell({ machine, now }: { machine: Machine; now: number }) {
  const fact = livenessFact(machine, now);
  return (
    <div>
      {fact.state === "reachable" ? (
        <StatusPill tone="success" icon={CheckCircle2}>Reachable</StatusPill>
      ) : fact.state === "unreachable" ? (
        <StatusPill tone="danger" icon={XCircle}>Unreachable</StatusPill>
      ) : fact.state === "host_key_changed" ? (
        <StatusPill tone="danger" icon={ShieldAlert}>Host key changed</StatusPill>
      ) : fact.state === "auth_failed" ? (
        <StatusPill tone="danger" icon={KeyRound}>Login refused</StatusPill>
      ) : (
        <StatusPill tone="neutral">Unknown</StatusPill>
      )}
      <FactTime>
        {fact.checkedAt
          ? `${fact.stale ? "Last check " : "Checked "}${formatRelative(fact.checkedAt, now)}${fact.stale ? " (too old to trust)" : ""}`
          : "Not checked yet"}
        {fact.source === "monitor" && " by the monitor"}
        {fact.source === "operation" &&
          (fact.operationId ? (
            <>
              {" during an "}
              <Link
                className="underline underline-offset-2"
                href={`/operations/${fact.operationId}`}
                onClick={(e) => e.stopPropagation()}
              >
                operation
              </Link>
            </>
          ) : (
            " during an operation"
          ))}
      </FactTime>
      {machine.connectivity_error && !fact.stale && (
        <p className="max-w-56 text-xs text-muted-foreground">{machine.connectivity_error}</p>
      )}
    </div>
  );
}

export function InspectionCell({ machine }: { machine: Machine }) {
  const fact = inspectionFact(machine);
  return (
    <div>
      {fact.latest === "failed" ? (
        <StatusPill tone="danger" icon={XCircle}>Latest inspection failed</StatusPill>
      ) : fact.state === "not_inspected" ? (
        <StatusPill tone="neutral">Not inspected</StatusPill>
      ) : fact.state === "pass" ? (
        <StatusPill tone="success" icon={CheckCircle2}>{fact.pass} checks pass</StatusPill>
      ) : fact.state === "warn" ? (
        <StatusPill tone="warning" icon={AlertTriangle}>{fact.warn} warning{fact.warn === 1 ? "" : "s"}</StatusPill>
      ) : (
        <StatusPill tone="danger" icon={XCircle}>{fact.fail} failed</StatusPill>
      )}
      {fact.latest === "partial" && <span className="ml-1"><StatusPill tone="warning">Partial</StatusPill></span>}
      <FactTime>
        {fact.outdated
          ? fact.inspectedAt
            ? `Facts from ${formatRelative(fact.inspectedAt)}`
            : "No facts gathered yet"
          : fact.inspectedAt
            ? `Inspected ${formatRelative(fact.inspectedAt)}`
            : "No inspection recorded"}
      </FactTime>
    </div>
  );
}

export function PowerCell({ machine, controlsPower }: { machine: Machine; controlsPower: boolean }) {
  const { state: fact, observedAt } = powerFact(machine, controlsPower);
  return (
    <div>
      {fact === "not_managed" ? (
        <span className="text-sm text-muted-foreground">Not managed</span>
      ) : fact === "running" ? (
        <StatusPill tone="success" icon={Power}>Running</StatusPill>
      ) : fact === "stopped" ? (
        <StatusPill tone="neutral" icon={Power}>Stopped</StatusPill>
      ) : fact === "suspended" ? (
        <StatusPill tone="warning" icon={Power}>Suspended</StatusPill>
      ) : (
        <StatusPill tone="neutral">Unknown</StatusPill>
      )}
      <FactTime>
        {fact === "not_managed"
          ? "Registered server; power is outside the platform"
          : observedAt
            ? `Reported by the provider ${formatRelative(observedAt)}`
            : "No provider report yet"}
      </FactTime>
    </div>
  );
}

/** Kubernetes node membership. Its readiness comes from Kubernetes, never from SSH or power. */
export function NodeCell({ machine }: { machine: Machine }) {
  if (!machine.cluster_id || !machine.cluster_name) {
    return (
      <div>
        <span className="text-sm text-muted-foreground">Not a node</span>
        <FactTime>Not part of a cluster</FactTime>
      </div>
    );
  }
  return (
    <div>
      <ClusterLink machine={machine} />
      <FactTime>Node readiness is reported by Kubernetes on the cluster&apos;s page, not by SSH or power</FactTime>
    </div>
  );
}

export function LifecycleCell({ machine }: { machine: Machine }) {
  return (
    <div>
      <MachineStateBadge state={machine.lifecycle_state} provisioned={machine.provisioned} />
      <FactTime>{machine.provisioned ? "Provisioned" : "Registered"} {formatRelative(machine.created_at)}</FactTime>
      {machine.last_error && (
        <p className="mt-1 max-w-64 truncate text-xs text-red-300" title={machine.last_error}>{machine.last_error}</p>
      )}
      <ProviderAttention machine={machine} />
    </div>
  );
}

/** What the last comparison with the provider found, when something needs attention. */
export function ProviderAttention({ machine }: { machine: Machine }) {
  const problems = machine.provider_problems ?? [];
  if (problems.length === 0) return null;
  return (
    <div className="mt-1 space-y-0.5" data-provider-attention>
      <StatusPill tone="warning" icon={AlertTriangle}>Needs attention</StatusPill>
      <p className="max-w-64 truncate text-xs text-amber-200" title={problems.map((p) => p.message).join("\n")}>
        {problems[0].message}
      </p>
      {machine.provider_checked_at && <FactTime>Provider check {formatRelative(machine.provider_checked_at)}</FactTime>}
    </div>
  );
}

export function HostKeyFact({ machine }: { machine: Machine }) {
  if (!machine.host_key_fingerprint) {
    return (
      <div className="space-y-0.5">
        <p className="text-muted-foreground">Not trusted yet</p>
        {machine.host_key_expected_fingerprint && (
          <p className="font-mono text-xs break-all">Expecting {machine.host_key_expected_fingerprint}</p>
        )}
        {machine.host_key_presented_fingerprint && (
          <p className="text-xs text-red-300 break-all">
            Refused {machine.host_key_presented_fingerprint}
            {machine.host_key_presented_at && ` (${formatRelative(machine.host_key_presented_at)})`}
          </p>
        )}
      </div>
    );
  }
  return (
    <div className="space-y-0.5">
      <p className="font-mono text-xs break-all">
        {machine.host_key_type && <span className="text-muted-foreground">{machine.host_key_type} </span>}
        {machine.host_key_fingerprint}
      </p>
      <p className="text-xs text-muted-foreground">
        {machine.host_key_trust ? TRUST_LABEL[machine.host_key_trust] : "Trusted"}
        {machine.host_key_trusted_at ? ` ${formatRelative(machine.host_key_trusted_at)}` : " (time not recorded)"}
      </p>
      {machine.host_key_trust === "first_use" && (
        <p className="text-xs text-muted-foreground">
          Verify it on the server&apos;s console: <code className="font-mono">ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub</code>
        </p>
      )}
      {machine.host_key_presented_fingerprint && (
        <p className="text-xs text-red-300 break-all">
          The server now presents {machine.host_key_presented_fingerprint}
          {machine.host_key_presented_at && ` (${formatRelative(machine.host_key_presented_at)})`}. Nothing was trusted.
        </p>
      )}
    </div>
  );
}

export function ClusterLink({ machine }: { machine: Machine }) {
  if (!machine.cluster_id || !machine.cluster_name) return <span className="text-muted-foreground">Unassigned</span>;
  return (
    <span>
      <Link className="underline-offset-4 hover:underline" href={`/kubernetes/clusters/${machine.cluster_id}`}>
        {machine.cluster_name}
      </Link>{" "}
      <span className="text-xs text-muted-foreground">({machine.cluster_role === "control_plane" ? "control plane" : "worker"})</span>
    </span>
  );
}

export function ConnectionLink({ machine }: { machine: Machine }) {
  // The built-in SSH connection is not a managed provider connection (the providers page hides it).
  if (machine.provider_type === "ssh") return <span>{machine.connection_name ?? "Registered server"}</span>;
  return (
    <Link
      className="underline-offset-4 hover:underline"
      href={`/infrastructure/providers#connection-${machine.provider_connection_id}`}
    >
      {machine.connection_name ?? "Provider connection"}
    </Link>
  );
}

export function RegisterDialog({
  open,
  onOpenChange,
  initial,
  note,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  initial?: { name?: string; host?: string; port?: string };
  /** Shown under the description, e.g. where the prefilled address came from. */
  note?: React.ReactNode;
}) {
  const router = useRouter();
  const credentials = useCredentials();
  const register = useRegisterMachine();
  const sshCredentials = (credentials.data?.items ?? []).filter(
    (c) => c.kind === "ssh_private_key" || c.kind === "ssh_password",
  );
  const [name, setName] = useState("");
  const [host, setHost] = useState("");
  const [port, setPort] = useState("22");
  const [username, setUsername] = useState("");
  const [credentialId, setCredentialId] = useState("");
  const [fingerprint, setFingerprint] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [prefilled, setPrefilled] = useState<typeof initial>(undefined);
  if (open && initial && prefilled !== initial) {
    setPrefilled(initial);
    setName(initial.name ?? "");
    setHost(initial.host ?? "");
    setPort(initial.port ?? "22");
  }

  const selected = sshCredentials.find((c) => c.id === credentialId);
  const nameError = name && !NAME_PATTERN.test(name) ? "Lowercase letters, digits and '-' (becomes the node name)" : null;
  const portNumber = Number(port);
  const portError = port && (!Number.isInteger(portNumber) || portNumber < 1 || portNumber > 65535) ? "1–65535" : null;
  const expected = fingerprint.trim() ? normalizeFingerprint(fingerprint) : null;
  const fingerprintError = fingerprint.trim() && !expected ? "Use the SHA-256 form, e.g. SHA256:AbC… (from ssh-keygen -lf)" : null;
  const valid = name && !nameError && host.trim() && !portError && credentialId && !fingerprintError;

  const reset = () => {
    setName("");
    setHost("");
    setPort("22");
    setUsername("");
    setCredentialId("");
    setFingerprint("");
    setError(null);
  };

  const submit = () => {
    setError(null);
    register.mutate(
      {
        name,
        host: host.trim(),
        port: portNumber || null,
        username: username.trim() || null,
        credential_id: credentialId,
        host_key_fingerprint: expected,
      },
      {
        onSuccess: ({ machine, operation }) => {
          toast.success(`Registered ${machine.name}`, {
            description: "Inspecting connectivity, host key, OS and hardware…",
            action: { label: "View progress", onClick: () => router.push(`/operations/${operation.id}`) },
          });
          reset();
          onOpenChange(false);
        },
        onError: (e) => setError(e instanceof ApiError ? e.message : String(e)),
      },
    );
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) reset();
        onOpenChange(next);
      }}
    >
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Register machine</DialogTitle>
          <DialogDescription>
            Add an existing Linux server. The platform connects over SSH, records the server&apos;s host key and
            checks it against Kubernetes requirements. Nothing is installed until you create a cluster.
          </DialogDescription>
          {note && <div className="rounded-md border border-sky-500/30 bg-sky-500/5 p-2 text-xs">{note}</div>}
        </DialogHeader>
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (valid) submit();
          }}
        >
          <div className="space-y-1.5">
            <Label htmlFor="m-name">Name</Label>
            <Input id="m-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="node-1" aria-invalid={Boolean(nameError)} />
            <p className={cn("text-xs", nameError ? "text-red-400" : "text-muted-foreground")}>
              {nameError ?? "Used as the Kubernetes node name."}
            </p>
          </div>
          <div className="grid grid-cols-[1fr_6rem] gap-3">
            <div className="space-y-1.5">
              <Label htmlFor="m-host">Host or IP address</Label>
              <Input id="m-host" value={host} onChange={(e) => setHost(e.target.value)} placeholder="10.0.0.21" />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="m-port">SSH port</Label>
              <Input id="m-port" value={port} onChange={(e) => setPort(e.target.value)} inputMode="numeric" aria-invalid={Boolean(portError)} />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label>SSH credential</Label>
            {credentials.isLoading ? (
              <Input disabled placeholder="Loading credentials…" />
            ) : sshCredentials.length === 0 ? (
              <p className="rounded-md border border-amber-500/30 bg-amber-500/5 p-2 text-sm text-amber-200">
                No SSH credentials stored yet.{" "}
                <Link href="/security/credentials" className="underline underline-offset-4">
                  Add an SSH key or password
                </Link>{" "}
                first.
              </p>
            ) : (
              <Select value={credentialId} onValueChange={setCredentialId}>
                <SelectTrigger className="w-full">
                  <SelectValue placeholder="Select a credential" />
                </SelectTrigger>
                <SelectContent>
                  {sshCredentials.map((c) => (
                    <SelectItem key={c.id} value={c.id}>
                      {c.name} {c.kind === "ssh_password" ? "(password)" : "(private key)"}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="m-user">Username (optional)</Label>
            <Input
              id="m-user"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder={selected?.public_metadata.username ?? "root"}
            />
            <p className="text-xs text-muted-foreground">
              Non-root users need sudo (passwordless sudo for key-based logins).
            </p>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="m-fingerprint">Expected host key fingerprint (optional)</Label>
            <Input
              id="m-fingerprint"
              value={fingerprint}
              onChange={(e) => setFingerprint(e.target.value)}
              placeholder="SHA256:…"
              className="font-mono text-xs"
              aria-invalid={Boolean(fingerprintError)}
            />
            <p className={cn("text-xs", fingerprintError ? "text-red-400" : "text-muted-foreground")}>
              {fingerprintError ?? (
                <>
                  Recommended. On the server&apos;s console run{" "}
                  <code className="font-mono">ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub</code>. If the server
                  presents a different key, nothing is trusted and no credential is sent. Left empty, the first
                  key seen is trusted.
                </>
              )}
            </p>
          </div>
          {error && <p role="alert" className="rounded border border-red-500/30 bg-red-500/5 p-2 text-sm text-red-300">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={!valid || register.isPending}>
              {register.isPending ? "Registering…" : "Register and inspect"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function CheckIcon({ status }: { status: "pass" | "warn" | "fail" }) {
  if (status === "pass") return <CheckCircle2 className="size-4 text-emerald-400" />;
  if (status === "warn") return <AlertTriangle className="size-4 text-amber-400" />;
  return <XCircle className="size-4 text-red-400" />;
}

export function MachineDetails({ machine }: { machine: Machine }) {
  const facts: [string, string | number | undefined | null][] = [
    ["Operating system", machine.os_info.pretty_name],
    ["Kernel", machine.os_info.kernel],
    ["Hostname", machine.os_info.hostname],
    ["Architecture", machine.hardware.architecture],
    ["CPU cores", machine.hardware.cpu_cores],
    ["Memory", machine.hardware.memory_mb ? `${machine.hardware.memory_mb} MB` : undefined],
    ["Free disk (/)", machine.hardware.root_disk_free_gb != null ? `${machine.hardware.root_disk_free_gb} GB` : undefined],
    ["Addresses", machine.addresses.map((a) => a.address).join(", ")],
    ["SSH", `${machine.ssh_username ?? "?"}@${machine.ssh_host}:${machine.ssh_port}`],
    ["Last seen", machine.last_seen_at ? formatRelative(machine.last_seen_at) : "Never"],
    ["Provisioned", machine.provisioned ? "By the platform" : "No (registered server)"],
    ["Provider ID", machine.provider_type && machine.provider_type !== "ssh" ? machine.external_id : undefined],
    ["Provider check", providerCheckSummary(machine)],
    [
      "Requested size",
      machine.requested_spec.cpu_cores
        ? `${machine.requested_spec.cpu_cores} CPU · ${machine.requested_spec.memory_mb} MB · ${machine.requested_spec.disk_gb} GB`
        : undefined,
    ],
    [
      "Kubernetes API via",
      machine.provider_metadata.kube_api_host
        ? `${machine.provider_metadata.kube_api_host}:${machine.provider_metadata.kube_api_port}`
        : undefined,
    ],
    ["containerd", machine.os_info.kubernetes?.containerd],
    ["kubeadm", machine.os_info.kubernetes?.kubeadm],
  ];
  const fact = inspectionFact(machine);
  const changes = machine.inspection_changes ?? [];
  const [showReference, setShowReference] = useState(false);
  const reference = useMachineInspectionReference();
  const definitions = new Map((reference.data?.checks ?? []).map((c) => [c.key, c]));
  return (
    <div className="grid gap-6 bg-muted/20 px-6 py-4 lg:grid-cols-2">
      {(fact.latest === "failed" || fact.latest === "partial") && (
        <div
          role="status"
          className={cn(
            "flex gap-2 rounded-md border px-3 py-2 text-sm lg:col-span-2",
            fact.latest === "failed" ? "border-red-500/40 bg-red-500/10" : "border-amber-500/40 bg-amber-500/10",
          )}
        >
          {fact.latest === "failed" ? (
            <XCircle className="mt-0.5 size-4 shrink-0 text-red-400" />
          ) : (
            <AlertTriangle className="mt-0.5 size-4 shrink-0 text-amber-400" />
          )}
          <div>
            <p className="font-medium">
              {fact.latest === "failed"
                ? `The latest inspection failed${fact.attemptedAt ? ` ${formatRelative(fact.attemptedAt)}` : ""}.`
                : "The latest inspection was partial."}{" "}
              {fact.latest === "failed"
                ? fact.inspectedAt
                  ? `The facts below are from ${formatRelative(fact.inspectedAt)} and may be out of date.`
                  : "No facts have been gathered yet."
                : "Facts it could not read are left empty, and their checks say so."}
            </p>
            {fact.error && <p className="mt-0.5 text-xs text-muted-foreground">{fact.error}</p>}
          </div>
        </div>
      )}
      <div>
        <div className="mb-2 flex items-center justify-between gap-2">
          <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">Kubernetes prerequisites</p>
          <Button variant="link" size="sm" className="h-auto p-0 text-xs" onClick={() => setShowReference(true)}>
            Checks and supported systems
          </Button>
        </div>
        {machine.checks.length === 0 ? (
          <p className="text-sm text-muted-foreground">Not inspected yet.</p>
        ) : (
          <ul className="space-y-1.5">
            {machine.checks.map((check) => {
              const definition = definitions.get(check.key);
              const rule = check.status === "pass" ? null : checkRule(definition, check.status);
              return (
                <li key={check.key} className="flex gap-2 text-sm">
                  <span className="mt-0.5"><CheckIcon status={check.status} /></span>
                  <span>
                    <span className="font-medium" title={definition?.meaning}>{check.label}:</span>{" "}
                    <span className="text-muted-foreground">{check.message}</span>
                    {rule && (
                      <span className="block text-xs text-muted-foreground/80">
                        {check.status === "warn" ? "Warns when" : "Fails when"}: {rule}
                        {check.status === "fail" ? " The machine cannot join a cluster until this passes." : " This does not block clusters."}
                      </span>
                    )}
                  </span>
                </li>
              );
            })}
          </ul>
        )}
        {changes.length > 0 && (
          <div className="mt-4">
            <p className="mb-1 text-xs font-medium tracking-wide text-muted-foreground uppercase">
              Changed since the previous inspection
            </p>
            <ul className="list-disc space-y-0.5 pl-5 text-sm">
              {changes.map((change) => (
                <li key={`${change.kind}:${change.key}`}>{describeChange(change)}</li>
              ))}
            </ul>
          </div>
        )}
      </div>
      <div>
        <p className="mb-2 text-xs font-medium tracking-wide text-muted-foreground uppercase">Facts</p>
        <dl className="grid grid-cols-[9rem_1fr] gap-x-3 gap-y-1 text-sm">
          {facts
            .filter(([, v]) => v !== undefined && v !== null && v !== "")
            .map(([label, value]) => (
              <Fragment key={label}>
                <dt className="text-muted-foreground">{label}</dt>
                <dd className="truncate font-mono text-xs leading-5">{value}</dd>
              </Fragment>
            ))}
          <dt className="text-muted-foreground">Host key</dt>
          <dd className="text-sm leading-5"><HostKeyFact machine={machine} /></dd>
          <dt className="text-muted-foreground">Connection</dt>
          <dd className="truncate text-sm leading-5"><ConnectionLink machine={machine} /></dd>
          <dt className="text-muted-foreground">Cluster</dt>
          <dd className="truncate text-sm leading-5"><ClusterLink machine={machine} /></dd>
        </dl>
        {machine.inspected_at && (
          <p className="mt-2 text-xs text-muted-foreground" title={machine.inspected_at}>
            Facts gathered {formatRelative(machine.inspected_at)}
            {fact.outdated && fact.attemptedAt ? ` · latest attempt ${formatRelative(fact.attemptedAt)} failed` : ""}
          </p>
        )}
      </div>
      {showReference && <InspectionReferenceDialog onClose={() => setShowReference(false)} />}
    </div>
  );
}

function InspectionReferenceDialog({ onClose }: { onClose: () => void }) {
  const reference = useMachineInspectionReference();
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>Checks and supported systems</DialogTitle>
          <DialogDescription>
            Inspection is read-only: it runs a sudo probe (<code>true</code>) and a detection script without sudo, and
            installs nothing. A failed check keeps the machine out of clusters; a warning does not.
          </DialogDescription>
        </DialogHeader>
        {reference.isLoading ? (
          <TableSkeleton rows={4} />
        ) : reference.error ? (
          <ErrorState error={reference.error} onRetry={() => reference.refetch()} />
        ) : reference.data ? (
          <div className="space-y-5 text-sm">
            <section>
              <h3 className="mb-2 font-medium">Supported operating systems</h3>
              <Table containerClassName="scrollbar-visible">
                <TableHeader>
                  <TableRow>
                    <TableHead>System</TableHead>
                    <TableHead>Versions</TableHead>
                    <TableHead>Packages</TableHead>
                    <TableHead>Notes</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {reference.data.supported_os.map((family) => (
                    <TableRow key={family.id}>
                      <TableCell className="font-medium">{family.name}</TableCell>
                      <TableCell>{family.versions.join(", ")}</TableCell>
                      <TableCell className="font-mono text-xs">{family.package_manager}</TableCell>
                      <TableCell className="whitespace-normal text-muted-foreground">{family.notes}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <p className="mt-1 text-xs text-muted-foreground">
                Architectures: {reference.data.architectures.join(", ")}.
              </p>
            </section>
            <section>
              <h3 className="mb-2 font-medium">Checks</h3>
              <dl className="space-y-3">
                {reference.data.checks.map((check) => (
                  <div key={check.key}>
                    <dt className="font-medium">{check.label}</dt>
                    <dd className="text-muted-foreground">
                      <p>{check.meaning}</p>
                      <p><span className="text-foreground">Pass:</span> {check.passes}</p>
                      {check.warns !== "Never." && <p><span className="text-foreground">Warn:</span> {check.warns}</p>}
                      {check.fails !== "Never." && <p><span className="text-foreground">Fail:</span> {check.fails}</p>}
                    </dd>
                  </div>
                ))}
              </dl>
            </section>
          </div>
        ) : null}
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>Close</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function UpdateAddressDialog({ machine, onClose }: { machine: Machine; onClose: () => void }) {
  const router = useRouter();
  const update = useUpdateMachineAddress();
  const [host, setHost] = useState(machine.ssh_host ?? "");
  const [error, setError] = useState<string | null>(null);
  const trimmed = host.trim();
  const valid = trimmed.length > 0 && trimmed !== machine.ssh_host
    && /^[A-Za-z0-9]([A-Za-z0-9.\-:]{0,251}[A-Za-z0-9])?$/.test(trimmed);

  return (
    <Dialog open onOpenChange={(open) => !open && !update.isPending && onClose()}>
      <DialogContent>
        <form onSubmit={(event) => {
          event.preventDefault();
          if (!valid || update.isPending) return;
          setError(null);
          update.mutate({ id: machine.id, host: trimmed }, {
            onSuccess: ({ operation }) => {
              onClose();
              toast.info(`Address saved. Inspecting ${machine.name}`, {
                action: { label: "View progress", onClick: () => router.push(`/operations/${operation.id}`) },
              });
            },
            onError: (e) => setError(e.message),
          });
        }} className="space-y-4">
          <DialogHeader>
            <DialogTitle>Update address for {machine.name}</DialogTitle>
            <DialogDescription>
              Enter the new SSH hostname or IP address. The platform will inspect the connection using the existing credentials and trusted host key.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            <Label htmlFor="machine-new-host">Host or IP address</Label>
            <Input id="machine-new-host" value={host} onChange={(event) => setHost(event.target.value)}
              maxLength={253} autoFocus disabled={update.isPending} required />
            <p className="text-xs text-muted-foreground">Current address: {machine.ssh_host}:{machine.ssh_port}</p>
          </div>
          {machine.cluster_name && (
            <p className="text-sm text-amber-400">
              This machine belongs to {machine.cluster_name}. Updating its SSH address preserves membership, but does not update Kubernetes node networking, API endpoints or certificates.
            </p>
          )}
          {error && <p role="alert" className="text-sm text-red-300">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={update.isPending}>Cancel</Button>
            <Button type="submit" disabled={!valid || update.isPending}>
              {update.isPending ? "Saving…" : "Save and inspect"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function useNow(intervalMs = 15000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(timer);
  }, [intervalMs]);
  return now;
}

function FilterSelect({
  label,
  value,
  onChange,
  options,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: [string, string][];
}) {
  return (
    <Select value={value || "all"} onValueChange={(next) => onChange(next === "all" ? "" : next)}>
      <SelectTrigger size="sm" aria-label={label} className="w-auto min-w-36">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value="all">{label}: all</SelectItem>
        {options.map(([key, text]) => (
          <SelectItem key={key} value={key}>{text}</SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

function RetrustDialog({
  machine,
  pending,
  onClose,
  onConfirm,
}: {
  machine: Machine;
  pending: boolean;
  onClose: () => void;
  onConfirm: (fingerprint: string) => void;
}) {
  const [fingerprint, setFingerprint] = useState(machine.host_key_presented_fingerprint ?? "");
  const [typed, setTyped] = useState("");
  const normalized = normalizeFingerprint(fingerprint);
  const sameAsTrusted = normalized !== null && normalized === machine.host_key_fingerprint;
  const valid = normalized !== null && !sameAsTrusted && typed === machine.name;
  return (
    <Dialog open onOpenChange={(open) => !open && !pending && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (valid && normalized) onConfirm(normalized);
          }}
        >
          <DialogHeader>
            <DialogTitle>Accept a new host key for {machine.name}?</DialogTitle>
            <DialogDescription asChild>
              <div className="space-y-2">
                <p className="flex gap-2">
                  <ShieldAlert className="mt-0.5 size-4 shrink-0 text-amber-400" />
                  Only do this if you know the server was rebuilt or its SSH keys were regenerated. A changed host
                  key can also mean the connection is being intercepted.
                </p>
                <p>
                  Compare the fingerprint below with the server&apos;s own, read on its console:{" "}
                  <code className="font-mono">ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub</code>. Only a key with
                  exactly this fingerprint will be accepted, also if the inspection is retried.
                </p>
              </div>
            </DialogDescription>
          </DialogHeader>
          <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-1 text-xs">
            <dt className="text-muted-foreground">Trusted now</dt>
            <dd className="font-mono break-all">{machine.host_key_fingerprint ?? "—"}</dd>
            <dt className="text-muted-foreground">Server presented</dt>
            <dd className="font-mono break-all">
              {machine.host_key_presented_fingerprint ?? "No different key recorded yet; inspect first"}
            </dd>
          </dl>
          <div className="space-y-1.5">
            <Label htmlFor="retrust-fingerprint">New fingerprint to trust</Label>
            <Input
              id="retrust-fingerprint"
              value={fingerprint}
              onChange={(e) => setFingerprint(e.target.value)}
              className="font-mono text-xs"
              placeholder="SHA256:…"
              aria-invalid={Boolean(fingerprint && (!normalized || sameAsTrusted))}
            />
            {fingerprint && !normalized && <p className="text-xs text-red-400">Use the SHA-256 form, e.g. SHA256:AbC…</p>}
            {sameAsTrusted && <p className="text-xs text-red-400">This is already the trusted key.</p>}
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="retrust-confirm">Type {machine.name} to confirm</Label>
            <Input id="retrust-confirm" value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" />
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={pending}>Cancel</Button>
            <Button type="submit" variant="destructive" disabled={!valid || pending}>
              {pending ? "Starting…" : "Trust this key and inspect"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/**
 * Machine actions and their dialogs, shared by the machine list and the machine page so both
 * offer the same actions under the same rules. `onRemoved` runs after a machine leaves the
 * inventory (the machine page goes back to the list).
 */
export function useMachineActions({ onRemoved }: { onRemoved?: (machine: Machine) => void } = {}) {
  const router = useRouter();
  const inspect = useInspectMachine();
  const remove = useDeleteMachine();
  const power = usePowerMachine();
  const destroy = useDestroyMachine();
  const providers = useProviders();
  const canWrite = useCan("infrastructure.write");
  const can = (m: Machine, capability: string) =>
    Boolean(providers.data?.find((p) => p.type === m.provider_type)?.capabilities.includes(capability));
  const [updatingAddress, setUpdatingAddress] = useState<Machine | null>(null);
  const [destroying, setDestroying] = useState<Machine | null>(null);
  const [powering, setPowering] = useState<{ machine: Machine; action: PowerAction } | null>(null);
  const [deleting, setDeleting] = useState<Machine | null>(null);
  const [retrusting, setRetrusting] = useState<Machine | null>(null);
  const [networking, setNetworking] = useState<Machine | null>(null);

  const startInspect = (machine: Machine, acceptFingerprint?: string) =>
    inspect.mutate(
      acceptFingerprint
        ? { id: machine.id, acceptNewHostKey: true, confirm: machine.name, hostKeyFingerprint: acceptFingerprint }
        : { id: machine.id },
      {
        onSuccess: (op) => {
          setRetrusting(null);
          toast.info(`Inspecting ${machine.name}`, {
            action: { label: "View progress", onClick: () => router.push(`/operations/${op.id}`) },
          });
        },
        onError: (e) => toast.error(`Could not inspect ${machine.name}`, { description: e.message }),
      },
    );

  const startPower = (machine: Machine, action: PowerAction, confirmed = false) => {
    if (action !== "start" && machine.cluster_name && !confirmed) {
      setPowering({ machine, action });
      return;
    }
    power.mutate(
      { id: machine.id, action, confirm: confirmed ? machine.name : undefined },
      {
        onSuccess: (op) => {
          setPowering(null);
          toast.info(`${POWER_LABEL[action]} ${machine.name}`, {
            action: { label: "View progress", onClick: () => router.push(`/operations/${op.id}`) },
          });
        },
        onError: (e) => toast.error(`Could not ${action} ${machine.name}`, { description: e.message }),
      },
    );
  };

  const menu = (m: Machine) =>
    canWrite ? (
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="icon" aria-label={`Actions for ${m.name}`}>
            <MoreHorizontal />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          {m.provider_type === "ssh" && !m.provisioned && (
            <DropdownMenuItem onSelect={() => setUpdatingAddress(m)}>
              <Pencil /> Update address…
            </DropdownMenuItem>
          )}
          <DropdownMenuItem onSelect={() => startInspect(m)}>
            <RefreshCw /> Inspect again
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => setRetrusting(m)}>
            <KeyRound /> Accept new host key…
          </DropdownMenuItem>
          {m.provisioned && can(m, "network") && <DropdownMenuItem onSelect={() => setNetworking(m)}>Configure network…</DropdownMenuItem>}
          {m.provisioned && can(m, "power") && !m.external_id.startsWith("pending:") && (
            <>
              <DropdownMenuSeparator />
              {m.power_state !== "running" && (
                <DropdownMenuItem onSelect={() => startPower(m, "start")}><Play /> Start</DropdownMenuItem>
              )}
              {m.power_state !== "stopped" && (
                <>
                  <DropdownMenuItem onSelect={() => startPower(m, "reboot")}><RotateCcw /> Reboot</DropdownMenuItem>
                  <DropdownMenuItem onSelect={() => startPower(m, "stop")}><Power /> Stop</DropdownMenuItem>
                </>
              )}
            </>
          )}
          <DropdownMenuSeparator />
          {m.provisioned && can(m, "delete") && (
            <DropdownMenuItem
              disabled={Boolean(m.cluster_name)}
              className="text-red-400 focus:text-red-300"
              onSelect={() => setDestroying(m)}
            >
              <Zap /> {m.cluster_name ? `Destroy (node of ${m.cluster_name})` : "Destroy machine…"}
            </DropdownMenuItem>
          )}
          <DropdownMenuItem
            disabled={Boolean(m.cluster_name)}
            className="text-red-400 focus:text-red-300"
            onSelect={() => setDeleting(m)}
          >
            <Trash2 /> {m.cluster_name ? `Remove (node of ${m.cluster_name})` : "Remove from inventory…"}
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    ) : null;

  const dialogs = (
    <>
      {canWrite && networking && <MachineNetwork key={networking.id} machine={networking} onClose={() => setNetworking(null)} />}
      {canWrite && updatingAddress && <UpdateAddressDialog key={updatingAddress.id} machine={updatingAddress} onClose={() => setUpdatingAddress(null)} />}
      <ConfirmDialog
        open={canWrite && destroying !== null}
        onOpenChange={(open) => !open && setDestroying(null)}
        title={`Destroy ${destroying?.name}?`}
        description={
          <p>
            The {destroying?.provider_type === "local" ? "container and its data volume are" : "virtual machine and its disks are"}{" "}
            deleted at {destroying?.connection_name}, then the machine leaves the inventory. This cannot be undone.
          </p>
        }
        confirmText={destroying?.name}
        confirmLabel="Destroy machine"
        pending={destroy.isPending}
        onConfirm={() =>
          destroying &&
          destroy.mutate(
            { id: destroying.id, confirm: destroying.name },
            {
              onSuccess: (op) => {
                toast.info(`Destroying ${destroying.name}`, {
                  action: { label: "View progress", onClick: () => router.push(`/operations/${op.id}`) },
                });
                setDestroying(null);
              },
              onError: (e) => toast.error("Could not destroy machine", { description: e.message }),
            },
          )
        }
      />
      <ConfirmDialog
        open={canWrite && powering !== null}
        onOpenChange={(open) => !open && setPowering(null)}
        title={`${powering?.action === "stop" ? "Stop" : "Reboot"} ${powering?.machine.name}?`}
        description={
          <p>
            {powering?.machine.name} is a node of cluster {powering?.machine.cluster_name}. Its workloads are interrupted
            {powering?.action === "stop" ? " until it is started again." : " while it restarts."}
          </p>
        }
        confirmText={powering?.machine.name}
        confirmLabel={powering?.action === "stop" ? "Stop machine" : "Reboot machine"}
        pending={power.isPending}
        onConfirm={() => powering && startPower(powering.machine, powering.action, true)}
      />
      <ConfirmDialog
        open={canWrite && deleting !== null}
        onOpenChange={(open) => !open && setDeleting(null)}
        title={`Remove ${deleting?.name} from the inventory?`}
        description={
          <p>
            The platform forgets this machine, its facts and its pinned host key. It does not connect to the
            server: nothing is changed on the server itself, and its software and data stay as they are.
            Registering it again trusts its host key anew.
          </p>
        }
        confirmText={deleting?.name}
        confirmLabel="Remove machine"
        pending={remove.isPending}
        onConfirm={() =>
          deleting &&
          remove.mutate(
            { id: deleting.id, confirm: deleting.name },
            {
              onSuccess: () => {
                toast.success(`Removed ${deleting.name} from the inventory`, {
                  description: "Nothing was changed on the server itself.",
                });
                setDeleting(null);
                onRemoved?.(deleting);
              },
              onError: (e) => toast.error("Could not remove machine", { description: e.message }),
            },
          )
        }
      />
      {canWrite && retrusting && (
        <RetrustDialog
          key={retrusting.id}
          machine={retrusting}
          pending={inspect.isPending}
          onClose={() => setRetrusting(null)}
          onConfirm={(fingerprint) => startInspect(retrusting, fingerprint)}
        />
      )}
    </>
  );

  return { menu, dialogs };
}

export function MachinesPage() {
  const router = useRouter();
  const pathname = usePathname();
  const search = useSearchParams();
  const { filters, selected } = machineInventoryState(search);
  const now = useNow();
  const machines = useMachines();
  const providers = useProviders();
  const canWrite = useCan("infrastructure.write");
  const can = (m: Machine, capability: string) =>
    Boolean(providers.data?.find((p) => p.type === m.provider_type)?.capabilities.includes(capability));
  const [registering, setRegistering] = useState(false);
  const visible = filterMachines(machines.data ?? [], filters);
  const options = distinctOptions(machines.data ?? []);
  const selection = selectionState(machines.data, visible, selected);
  const filtered = hasFilters(filters);
  // Filters replace the history entry (typing is not navigation); opening a machine pushes one.
  const navigate = (values: Partial<Record<FilterKey | "machine", string | null>>, mode: "push" | "replace") => {
    const query = updateMachineInventory(search, values).toString();
    const href = query ? `${pathname}?${query}` : pathname;
    if (mode === "push") router.push(href, { scroll: false });
    else router.replace(href, { scroll: false });
  };
  const setFilter = (key: FilterKey, value: string) => navigate({ [key]: value }, "replace");
  const clearFilters = () => navigate({ q: null, provider: null, lifecycle: null, connectivity: null, cluster: null, connection: null }, "replace");
  const denied = machines.error instanceof ApiError && machines.error.status === 403;

  const actions = useMachineActions();

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Infrastructure"
        title="Machines"
        description="Linux servers the platform can install Kubernetes on: existing servers you register and machines it provisions. Each is reached over SSH with a pinned host key and checked against Kubernetes requirements."
        actions={canWrite && (
          <>
            <Button asChild size="sm" variant="outline">
              <Link href="/infrastructure/provisioning"><Rocket /> Provision machines</Link>
            </Button>
            <Button size="sm" onClick={() => setRegistering(true)}>
              <Plus /> Register machine
            </Button>
          </>
        )}
      />
      {machines.data && machines.data.length > 0 && (
        <div className="flex flex-wrap items-center gap-2" role="search" aria-label="Filter machines">
          <Input
            aria-label="Search machines"
            className="h-8 w-60"
            placeholder="Search name, address, OS…"
            value={filters.q}
            onChange={(e) => setFilter("q", e.target.value)}
          />
          <FilterSelect label="Provider" value={filters.provider} onChange={(v) => setFilter("provider", v)}
            options={options.providers.map((p) => [p, p === "ssh" ? "Registered (SSH)" : p])} />
          <FilterSelect label="Lifecycle" value={filters.lifecycle} onChange={(v) => setFilter("lifecycle", v)}
            options={LIFECYCLE_STATES.map((state) => [state, state])} />
          <FilterSelect label="SSH liveness" value={filters.connectivity} onChange={(v) => setFilter("connectivity", v)}
            options={[
              ["reachable", "Reachable"],
              ["unreachable", "Unreachable"],
              ["host_key_changed", "Host key changed"],
              ["auth_failed", "Login refused"],
              ["unknown", "Unknown"],
            ]} />
          <FilterSelect label="Cluster" value={filters.cluster} onChange={(v) => setFilter("cluster", v)}
            options={[[UNASSIGNED, "Unassigned"], ...options.clusters]} />
          <FilterSelect label="Connection" value={filters.connection} onChange={(v) => setFilter("connection", v)}
            options={options.connections} />
          {filtered && <Button size="sm" variant="ghost" onClick={clearFilters}>Clear filters</Button>}
          <span className="ml-auto text-xs text-muted-foreground" aria-live="polite">
            {visible.length} of {machines.data.length} machines
          </span>
        </div>
      )}
      {machines.isError && machines.data && (
        <div role="status" className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-3 text-sm">
          <p className="font-medium text-amber-300">Showing the last list loaded {formatRelative(new Date(machines.dataUpdatedAt).toISOString(), now)}</p>
          <p className="text-muted-foreground">
            Refreshing failed: {machines.error.message}. States below may be out of date.{" "}
            <button type="button" className="underline underline-offset-4" onClick={() => machines.refetch()}>Retry</button>
          </p>
        </div>
      )}
      {selection === "hidden" && (
        <div role="status" className="rounded-lg border border-sky-500/30 bg-sky-500/5 p-3 text-sm">
          The selected machine ({machines.data?.find((m) => m.id === selected)?.name}) is hidden by the filters.{" "}
          <button type="button" className="underline underline-offset-4" onClick={clearFilters}>Clear filters</button>
        </div>
      )}
      {selection === "missing" && (
        <div role="alert" className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-3 text-sm">
          <p className="font-medium text-amber-300">The selected machine is no longer in this inventory</p>
          <p className="text-muted-foreground">
            It was removed, destroyed, or belongs to another organization or project. No other machine was opened in its place.{" "}
            <button type="button" className="underline underline-offset-4" onClick={() => navigate({ machine: null }, "replace")}>
              Dismiss
            </button>
          </p>
        </div>
      )}
      <Card className="py-0">
        <CardContent className="px-0">
          {machines.isLoading && <div className="p-4"><TableSkeleton rows={4} columns={9} /></div>}
          {machines.isError && !machines.data && (denied ? (
            <EmptyState
              className="m-4"
              icon={ShieldAlert}
              title="You do not have access to machines"
              description="Your role in this organization or project does not include reading infrastructure. Ask an administrator for the viewer, operator or administrator role."
            />
          ) : (
            <div className="p-4"><ErrorState error={machines.error} onRetry={() => machines.refetch()} /></div>
          ))}
          {machines.data?.length === 0 && (
            <EmptyState
              className="m-4"
              icon={Server}
              title="No machines yet"
              description="Register the Linux servers (physical or virtual) that will become Kubernetes nodes, or provision new ones locally or on Proxmox. Supported: Ubuntu 22.04/24.04, Debian 12/13, RHEL/Rocky/AlmaLinux 8/9, Fedora 43/44/45 (conventional Server/Workstation installations) with 2+ CPUs and 2 GB+ RAM."
              action={canWrite && (
                <div className="flex gap-2">
                  <Button variant="outline" size="sm" onClick={() => setRegistering(true)}><Plus /> Register machine</Button>
                  <Button asChild variant="outline" size="sm"><Link href="/infrastructure/provisioning"><Rocket /> Provision machines</Link></Button>
                </div>
              )}
            />
          )}
          {machines.data && machines.data.length > 0 && visible.length === 0 && (
            <EmptyState
              className="m-4"
              icon={SearchX}
              title="No machines match these filters"
              description={`${machines.data.length} machine${machines.data.length === 1 ? " is" : "s are"} in the inventory.`}
              action={<Button variant="outline" size="sm" onClick={clearFilters}>Clear filters</Button>}
            />
          )}
          {visible.length > 0 && (
            <Table containerClassName="scrollbar-visible">
              <TableHeader>
                <TableRow>
                  <TableHead className="w-8" />
                  <TableHead>Machine</TableHead>
                  <TableHead>Lifecycle</TableHead>
                  <TableHead>Inspection</TableHead>
                  <TableHead>SSH liveness</TableHead>
                  <TableHead>Power</TableHead>
                  <TableHead>Resources</TableHead>
                  <TableHead>Cluster</TableHead>
                  <TableHead className="sticky right-0 z-10 bg-card shadow-[inset_1px_0_0_var(--border)] w-12"><span className="sr-only">Actions</span></TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {visible.map((m) => {
                  const isOpen = selected === m.id;
                  return (
                    <Fragment key={m.id}>
                      <TableRow
                        className="group cursor-pointer"
                        aria-expanded={isOpen}
                        data-machine-id={m.id}
                        tabIndex={0}
                        aria-label={`${m.name}: ${isOpen ? "hide" : "show"} details`}
                        onClick={() => navigate({ machine: isOpen ? null : m.id }, "push")}
                        onKeyDown={(e) => {
                          if (e.target !== e.currentTarget || (e.key !== "Enter" && e.key !== " ")) return;
                          e.preventDefault();
                          navigate({ machine: isOpen ? null : m.id }, "push");
                        }}
                      >
                        <TableCell>
                          <ChevronRight className={cn("size-4 text-muted-foreground transition-transform", isOpen && "rotate-90")} />
                        </TableCell>
                        <TableCell>
                          <p className="font-medium">{m.name}</p>
                          <p className="font-mono text-[11px] text-muted-foreground">
                            {primaryAddress(m) ?? m.ssh_host}
                            {m.ssh_host && primaryAddress(m) && primaryAddress(m) !== m.ssh_host && ` · via ${m.ssh_host}:${m.ssh_port}`}
                          </p>
                          <p className="text-[11px] text-muted-foreground" onClick={(e) => e.stopPropagation()}>
                            <ConnectionLink machine={m} />
                            {m.os_info.pretty_name && ` · ${m.os_info.pretty_name}`}
                          </p>
                        </TableCell>
                        <TableCell><LifecycleCell machine={m} /></TableCell>
                        <TableCell><InspectionCell machine={m} /></TableCell>
                        <TableCell><LivenessCell machine={m} now={now} /></TableCell>
                        <TableCell><PowerCell machine={m} controlsPower={can(m, "power")} /></TableCell>
                        <TableCell className="text-sm tabular-nums text-muted-foreground">
                          {m.provider_type === "local" && m.requested_spec.cpu_cores ? (
                            // Containers see the Docker host's totals in /proc; their real limits are what was requested.
                            <span title="Container limits (the container reports the Docker host's totals)">
                              {m.requested_spec.cpu_cores} CPU · {Math.round(((m.requested_spec.memory_mb ?? 0) / 1024) * 10) / 10} GB limit
                            </span>
                          ) : m.hardware.cpu_cores ? (
                            `${m.hardware.cpu_cores} CPU · ${Math.round(((m.hardware.memory_mb ?? 0) / 1024) * 10) / 10} GB`
                          ) : (
                            "—"
                          )}
                        </TableCell>
                        <TableCell className="text-sm" onClick={(e) => e.stopPropagation()}>
                          <ClusterLink machine={m} />
                          {m.cluster_id && <FactTime>Node readiness: on the cluster&apos;s page</FactTime>}
                        </TableCell>
                        <TableCell
                          className="sticky right-0 z-10 bg-card shadow-[inset_1px_0_0_var(--border)] group-hover:bg-[color-mix(in_oklab,var(--muted)_50%,var(--card))] group-aria-expanded:bg-[color-mix(in_oklab,var(--muted)_50%,var(--card))]"
                          onClick={(e) => e.stopPropagation()}
                        >
                          {actions.menu(m)}
                        </TableCell>
                      </TableRow>
                      {isOpen && (
                        <TableRow className="hover:bg-transparent">
                          <TableCell colSpan={9} className="p-0 whitespace-normal">
                            <MachineDetails machine={m} />
                            <p className="bg-muted/20 px-6 pb-4 text-xs">
                              <Link className="underline underline-offset-4" href={`/infrastructure/machines/${m.id}`}>Open machine page</Link>
                            </p>
                          </TableCell>
                        </TableRow>
                      )}
                    </Fragment>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <RegisterDialog open={canWrite && registering} onOpenChange={setRegistering} />
      {actions.dialogs}
    </div>
  );
}

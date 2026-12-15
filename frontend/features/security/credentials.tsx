"use client";

import { KeyRound, Lock, Plus, RefreshCw, ShieldCheck, Trash2 } from "lucide-react";
import Link from "next/link";
import { type ReactNode, useState } from "react";
import { toast } from "sonner";

import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { EmptyState, ErrorState, PageHeader, TableSkeleton } from "@/components/common/page";
import { Badge } from "@/components/ui/badge";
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
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api/client";
import {
  CREDENTIAL_FILTERS,
  FILTER_LABEL,
  USAGE_KIND_LABEL,
  USAGE_STATE,
  type CredentialFilter,
  filterCredentials,
  revalidatable,
  revalidationSummary,
  usageCountText,
  usageHref,
} from "@/features/security/credential-usage";
import {
  useCreateCredential,
  useCredential,
  useCredentials,
  useDeleteCredential,
  useReplaceCredential,
  useRevalidateCredential,
} from "@/lib/api/hooks";
import {
  CREDENTIAL_KINDS,
  type Credential,
  type CredentialKind,
  type CredentialRevalidationResult,
} from "@/lib/api/types";
import { formatRelative, humanize } from "@/lib/format";

const NAME_PATTERN = /^[a-z0-9]([-a-z0-9_.]{0,126}[a-z0-9])?$/;

const SECRET_HINT: Record<CredentialKind, string> = {
  ssh_private_key: "PEM or OpenSSH private key (-----BEGIN … PRIVATE KEY-----)",
  ssh_password: "SSH password",
  kubeconfig: "Complete kubeconfig YAML",
  proxmox_api_token: "Proxmox API token secret (the UUID; the token ID goes in the provider connection)",
  vsphere_password: "vCenter password",
  aws_access_key: "AWS secret access key (the access key ID goes in the provider connection)",
  azure_service_principal: "Service principal client secret (tenant and client IDs go in the provider connection)",
  gcp_service_account: "Service account key JSON",
  generic_token: "Token value",
};

interface MetadataRow {
  key: string;
  value: string;
}

function CreateCredentialDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const create = useCreateCredential();
  const [name, setName] = useState("");
  const [kind, setKind] = useState<CredentialKind>("ssh_private_key");
  const [secret, setSecret] = useState("");
  const [description, setDescription] = useState("");
  const [metadata, setMetadata] = useState<MetadataRow[]>([]);
  const [serverError, setServerError] = useState<string | null>(null);

  const nameError = name && !NAME_PATTERN.test(name) ? "Use lowercase letters, digits, '-', '_' or '.'" : null;
  const valid = name && !nameError && secret.trim().length > 0;

  const reset = () => {
    setName("");
    setKind("ssh_private_key");
    setSecret("");
    setDescription("");
    setMetadata([]);
    setServerError(null);
  };

  const submit = () => {
    setServerError(null);
    const public_metadata = Object.fromEntries(
      metadata.filter((m) => m.key.trim()).map((m) => [m.key.trim(), m.value]),
    );
    create.mutate(
      { name, kind, secret_value: secret, description: description || null, public_metadata },
      {
        onSuccess: (credential) => {
          toast.success(`Credential "${credential.name}" stored`, { description: "Encrypted at rest; the value cannot be viewed again." });
          reset();
          onOpenChange(false);
        },
        onError: (error) => setServerError(error instanceof ApiError ? error.message : String(error)),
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
          <DialogTitle>Add credential</DialogTitle>
          <DialogDescription>
            The secret is encrypted before it is stored and is never sent back to the browser. Only orchestration
            workers decrypt it when an operation needs it.
          </DialogDescription>
        </DialogHeader>
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (valid) submit();
          }}
        >
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="cred-name">Name</Label>
              <Input id="cred-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="lab-ssh-key" aria-invalid={Boolean(nameError)} />
              {nameError && <p className="text-xs text-red-400">{nameError}</p>}
            </div>
            <div className="space-y-1.5">
              <Label>Type</Label>
              <Select value={kind} onValueChange={(v) => setKind(v as CredentialKind)}>
                <SelectTrigger className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {CREDENTIAL_KINDS.map((k) => (
                    <SelectItem key={k} value={k}>
                      {humanize(k)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="cred-secret">Secret value</Label>
            <Textarea
              id="cred-secret"
              value={secret}
              onChange={(e) => setSecret(e.target.value)}
              placeholder={SECRET_HINT[kind]}
              className="min-h-32 font-mono text-xs"
              autoComplete="off"
              spellCheck={false}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="cred-description">Description (optional)</Label>
            <Input id="cred-description" value={description} onChange={(e) => setDescription(e.target.value)} />
          </div>
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <Label>Non-secret metadata (optional)</Label>
              <Button type="button" variant="ghost" size="xs" onClick={() => setMetadata((m) => [...m, { key: "", value: "" }])}>
                <Plus /> Add field
              </Button>
            </div>
            {metadata.map((row, index) => (
              <div key={index} className="flex gap-2">
                <Input
                  placeholder="username"
                  value={row.key}
                  onChange={(e) => setMetadata((m) => m.map((r, i) => (i === index ? { ...r, key: e.target.value } : r)))}
                />
                <Input
                  placeholder="value"
                  value={row.value}
                  onChange={(e) => setMetadata((m) => m.map((r, i) => (i === index ? { ...r, value: e.target.value } : r)))}
                />
                <Button type="button" variant="ghost" size="icon" aria-label="Remove field" onClick={() => setMetadata((m) => m.filter((_, i) => i !== index))}>
                  <Trash2 />
                </Button>
              </div>
            ))}
            <p className="text-xs text-muted-foreground">Metadata is stored unencrypted and shown in the UI — never put secrets here.</p>
          </div>
          {serverError && <p role="alert" className="rounded border border-red-500/30 bg-red-500/5 p-2 text-sm text-red-300">{serverError}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={!valid || create.isPending}>
              <Lock /> {create.isPending ? "Encrypting…" : "Store credential"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

const TONE_CLASS = {
  ok: "border-emerald-500/30 bg-emerald-500/10 text-emerald-300",
  bad: "border-red-500/30 bg-red-500/10 text-red-300",
  warn: "border-amber-500/30 bg-amber-500/10 text-amber-300",
  muted: "border-border bg-muted text-muted-foreground",
} as const;

function Pill({ tone, children }: { tone: keyof typeof TONE_CLASS; children: ReactNode }) {
  return <span className={`inline-flex items-center rounded border px-1.5 text-[11px] font-medium ${TONE_CLASS[tone]}`}>{children}</span>;
}

type UsageMode = "view" | "delete" | "replaced";

function UsageDialog({ credential, mode, onClose }: { credential: Credential; mode: UsageMode; onClose: () => void }) {
  const canWrite = useCan("credentials.write");
  const detail = useCredential(credential.id);
  const revalidate = useRevalidateCredential();
  const [results, setResults] = useState<CredentialRevalidationResult[] | null>(null);
  const usages = detail.data?.usages ?? [];
  const checkable = revalidatable(usages);
  const title = mode === "delete" ? `"${credential.name}" is in use` : mode === "replaced" ? "Secret replaced" : `Where "${credential.name}" is used`;
  const description =
    mode === "delete"
      ? "A credential in use cannot be deleted. Remove it from these first, or give them another credential."
      : mode === "replaced"
        ? "Everything below was last checked with the old secret. Re-validate now to confirm the new one works; a refusal shows here and on each item."
        : "Each item shows its last check. Refused means the server or provider rejected this credential.";
  return (
    <Dialog open onOpenChange={(open) => { if (!open && !revalidate.isPending) onClose(); }}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        {detail.isLoading && <TableSkeleton rows={2} columns={3} />}
        {detail.isError && <ErrorState error={detail.error} onRetry={() => detail.refetch()} />}
        {detail.data && usages.length === 0 && <p className="text-sm text-muted-foreground">Nothing uses this credential.</p>}
        {usages.length > 0 && (
          <ul className="divide-y divide-border rounded-md border border-border" aria-label="Credential users">
            {usages.map((u) => {
              const state = USAGE_STATE[u.state];
              const result = results?.find((r) => r.kind === u.kind && r.id === u.id);
              return (
                <li key={`${u.kind}:${u.id}`} className="space-y-1 p-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs text-muted-foreground">{USAGE_KIND_LABEL[u.kind]}</span>
                    <Link className="font-medium underline underline-offset-4" href={usageHref(u)}>{u.name}</Link>
                    {u.cluster_name && <span className="text-xs text-muted-foreground">on cluster {u.cluster_name}</span>}
                    <Pill tone={state.tone}>{state.label}</Pill>
                    {u.checked_at && <span className="text-xs text-muted-foreground">checked {formatRelative(u.checked_at)}</span>}
                  </div>
                  {u.message && <p className={u.state === "failing" ? "text-xs text-red-300" : "text-xs text-muted-foreground"}>{u.message}</p>}
                  {u.kind === "notification_destination" && u.state === "needs_check" && (
                    <p className="text-xs text-muted-foreground">Select cluster {u.cluster_name ?? ""} in the top bar, then review it under Alerts → Notifications.</p>
                  )}
                  {result?.status === "started" && result.operation_id && (
                    <p className="text-xs"><Link className="underline underline-offset-4" href={`/operations/${result.operation_id}`}>Check started</Link></p>
                  )}
                  {result?.status === "skipped" && <p className="text-xs text-amber-300">Not checked: {result.reason}</p>}
                </li>
              );
            })}
          </ul>
        )}
        {revalidate.isError && <p role="alert" className="text-sm text-red-400">{revalidate.error.message}</p>}
        <DialogFooter>
          <Button type="button" variant="outline" disabled={revalidate.isPending} onClick={onClose}>Close</Button>
          {canWrite && mode !== "delete" && checkable > 0 && (
            <Button
              type="button"
              disabled={revalidate.isPending}
              onClick={() =>
                revalidate.mutate(credential.id, {
                  onSuccess: (data) => {
                    setResults(data.results);
                    toast.success("Re-validation started", { description: revalidationSummary(data.results) });
                    void detail.refetch();
                  },
                })
              }
            >
              <ShieldCheck /> {revalidate.isPending ? "Starting checks…" : `Re-validate ${checkable === 1 ? "1 item" : `${checkable} items`}`}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function ReplaceCredentialDialog({ credential, onClose, onReplaced }: { credential: Credential; onClose: () => void; onReplaced: (credential: Credential) => void }) {
  const replace = useReplaceCredential();
  const [secret, setSecret] = useState("");
  const [typed, setTyped] = useState("");
  const [error, setError] = useState<string | null>(null);
  const users = credential.usage?.total ?? 0;
  return <Dialog open onOpenChange={(open) => { if (!open && !replace.isPending) onClose(); }}>
    <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-xl"><DialogHeader><DialogTitle>Replace credential</DialogTitle><DialogDescription>Replace the encrypted value for {credential.name}. {users > 0 ? `${usageCountText(users)} will use the new value from their next connection; you can re-validate them right after.` : "Nothing uses it yet."} Linked cluster operations and session cleanup must finish first.</DialogDescription></DialogHeader>
      <form className="min-w-0 space-y-4" onSubmit={(event) => { event.preventDefault(); if (typed !== credential.name || !secret.trim()) return; setError(null); replace.mutate({ id: credential.id, secret_value: secret }, { onSuccess: (updated) => { setSecret(""); toast.success("Credential replaced", { description: "The old value is gone; the new one is encrypted at rest." }); onReplaced(updated); }, onError: (error) => setError(error.message) }); }}>
        <Label htmlFor="replacement-secret">New secret value</Label><Textarea id="replacement-secret" value={secret} onChange={(event) => setSecret(event.target.value)} readOnly={replace.isPending} placeholder={SECRET_HINT[credential.kind]} autoComplete="off" spellCheck={false} className="field-sizing-fixed min-h-40 max-h-60 min-w-0 overflow-y-auto font-mono text-xs" />
        <Label htmlFor="replacement-confirm">Type {credential.name} to confirm</Label><Input id="replacement-confirm" value={typed} onChange={(event) => setTyped(event.target.value)} readOnly={replace.isPending} autoComplete="off" />
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        <DialogFooter><Button type="button" variant="outline" disabled={replace.isPending} onClick={onClose}>Cancel</Button><Button type="submit" disabled={replace.isPending || typed !== credential.name || !secret.trim()}>{replace.isPending ? "Replacing…" : "Replace secret"}</Button></DialogFooter>
      </form>
    </DialogContent>
  </Dialog>;
}

function UsageCell({ credential, onOpen }: { credential: Credential; onOpen: () => void }) {
  const usage = credential.usage;
  if (!usage) return <span className="text-muted-foreground">—</span>;
  if (usage.total === 0) return <Pill tone="muted">Unused</Pill>;
  return (
    <div className="flex flex-wrap items-center gap-1">
      <button type="button" className="text-sm underline underline-offset-4" aria-label={`Where ${credential.name} is used`} onClick={onOpen}>
        {usageCountText(usage.total)}
      </button>
      {usage.failing > 0 && <Pill tone="bad">{usage.failing} refused</Pill>}
      {usage.needs_check > 0 && <Pill tone="warn">{usage.needs_check} need a check</Pill>}
    </div>
  );
}

export function CredentialsPage() {
  const canWrite = useCan("credentials.write");
  const credentials = useCredentials();
  const remove = useDeleteCredential();
  const [creating, setCreating] = useState(false);
  const [replacing, setReplacing] = useState<Credential | null>(null);
  const [deleting, setDeleting] = useState<Credential | null>(null);
  const [usage, setUsage] = useState<{ credential: Credential; mode: UsageMode } | null>(null);
  const [filter, setFilter] = useState<CredentialFilter>("all");
  const items = credentials.data?.items ?? [];
  const shown = filterCredentials(items, filter);

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Security"
        title="Credentials"
        description="SSH keys, kubeconfigs and cloud credentials used by the platform. Values are encrypted at rest, write-only through the API, and never exposed to the browser."
        actions={canWrite &&
          <Button size="sm" onClick={() => setCreating(true)}>
            <Plus /> Add credential
          </Button>
        }
      />
      {items.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <Label htmlFor="credential-filter" className="text-sm text-muted-foreground">Show</Label>
          <Select value={filter} onValueChange={(v) => setFilter(v as CredentialFilter)}>
            <SelectTrigger id="credential-filter" className="w-52" aria-label="Filter credentials">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {CREDENTIAL_FILTERS.map((f) => (
                <SelectItem key={f} value={f}>
                  {FILTER_LABEL[f]} ({filterCredentials(items, f).length})
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      )}
      <Card className="py-0">
        <CardContent className="px-0">
          {credentials.isLoading && <div className="p-4"><TableSkeleton rows={4} columns={5} /></div>}
          {credentials.isError && <div className="p-4"><ErrorState error={credentials.error} onRetry={() => credentials.refetch()} /></div>}
          {credentials.data?.items.length === 0 && (
            <EmptyState
              className="m-4"
              icon={KeyRound}
              title="No credentials stored"
              description="Add the SSH keys, kubeconfigs or cloud credentials the platform will use to reach your infrastructure and clusters."
              action={canWrite && <Button variant="outline" size="sm" onClick={() => setCreating(true)}><Plus /> Add credential</Button>}
            />
          )}
          {items.length > 0 && shown.length === 0 && (
            <EmptyState
              className="m-4"
              icon={KeyRound}
              title="No credentials match"
              description={`No credential is "${FILTER_LABEL[filter].toLowerCase()}".`}
              action={<Button variant="outline" size="sm" onClick={() => setFilter("all")}>Show all</Button>}
            />
          )}
          {shown.length > 0 && (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Type</TableHead>
                  <TableHead>Used by</TableHead>
                  <TableHead>Metadata</TableHead>
                  <TableHead>Encryption key</TableHead>
                  <TableHead>Created</TableHead>
                  <TableHead>Last used</TableHead>
                  <TableHead className="w-12" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {shown.map((c) => (
                  <TableRow key={c.id}>
                    <TableCell>
                      <p className="font-medium">{c.name}</p>
                      {c.description && <p className="text-xs text-muted-foreground">{c.description}</p>}
                    </TableCell>
                    <TableCell>
                      <Badge variant="secondary" className="font-normal">{humanize(c.kind)}</Badge>
                    </TableCell>
                    <TableCell>
                      <UsageCell credential={c} onOpen={() => setUsage({ credential: c, mode: "view" })} />
                    </TableCell>
                    <TableCell className="max-w-56">
                      <div className="flex flex-wrap gap-1">
                        {Object.entries(c.public_metadata).map(([k, v]) => (
                          <span key={k} className="rounded bg-muted px-1.5 font-mono text-[11px]">{k}={v}</span>
                        ))}
                        {Object.keys(c.public_metadata).length === 0 && <span className="text-muted-foreground">—</span>}
                      </div>
                    </TableCell>
                    <TableCell className="font-mono text-xs text-muted-foreground">{c.secret_backend}:{c.key_id}</TableCell>
                    <TableCell className="text-sm text-muted-foreground">
                      {formatRelative(c.created_at)}
                      {c.rotated_at && <p className="text-xs">Replaced {formatRelative(c.rotated_at)}</p>}
                    </TableCell>
                    <TableCell className="text-sm text-muted-foreground">{c.last_used_at ? formatRelative(c.last_used_at) : "Never"}</TableCell>
                    <TableCell>
                      <div className="flex">
                        {canWrite && <Button variant="ghost" size="icon" aria-label={`Replace ${c.name}`} onClick={() => setReplacing(c)}><RefreshCw /></Button>}
                        {canWrite && (
                          <Button
                            variant="ghost"
                            size="icon"
                            aria-label={`Delete ${c.name}`}
                            onClick={() => ((c.usage?.total ?? 0) > 0 ? setUsage({ credential: c, mode: "delete" }) : setDeleting(c))}
                          >
                            <Trash2 className="text-red-400" />
                          </Button>
                        )}
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <CreateCredentialDialog open={canWrite && creating} onOpenChange={setCreating} />
      {canWrite && replacing && (
        <ReplaceCredentialDialog
          key={replacing.id}
          credential={replacing}
          onClose={() => setReplacing(null)}
          onReplaced={(updated) => {
            setReplacing(null);
            if ((updated.usage?.total ?? 0) > 0) setUsage({ credential: updated, mode: "replaced" });
          }}
        />
      )}
      {usage && <UsageDialog key={`${usage.credential.id}:${usage.mode}`} credential={usage.credential} mode={usage.mode} onClose={() => setUsage(null)} />}
      <ConfirmDialog
        open={canWrite && deleting !== null}
        onOpenChange={(open) => !open && setDeleting(null)}
        title={`Delete credential "${deleting?.name}"?`}
        description={
          <>
            <p>The encrypted secret is permanently destroyed. Nothing uses it now.</p>
            <p>If something starts using it before you confirm, the delete is refused and names it.</p>
          </>
        }
        confirmText={deleting?.name}
        confirmLabel="Delete credential"
        pending={remove.isPending}
        onConfirm={() =>
          deleting &&
          remove.mutate(
            { id: deleting.id, confirm: deleting.name },
            {
              onSuccess: () => {
                toast.success(`Credential "${deleting.name}" deleted`);
                setDeleting(null);
              },
              onError: (error) => {
                const usedBy = error instanceof ApiError ? (error.details.used_by as string[] | undefined) : undefined;
                toast.error("Could not delete credential", {
                  description: usedBy?.length ? `In use by ${usedBy.join(", ")}` : error.message,
                });
              },
            },
          )
        }
      />
    </div>
  );
}

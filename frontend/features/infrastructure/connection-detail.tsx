"use client";

import { AlertTriangle, ArrowLeft, Lock, Plug, ScanSearch } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { toast } from "sonner";

import { EmptyState, ErrorState } from "@/components/common/page";
import { ImplementationBadge, StatusPill } from "@/components/common/status";
import { useCan } from "@/components/providers/auth";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ApiError } from "@/lib/api/client";
import { useProviders } from "@/lib/api/hooks";
import { useCheckMachines, useConnection } from "@/lib/api/infra";
import type { ProviderConnection } from "@/lib/api/types";
import { formatRelative, humanize } from "@/lib/format";

import { lockedFields } from "./connection-model";
import { ConnectionInventory, TlsBadge, ValidationResult, useConnectionActions } from "./connections";

/** One provider connection: what it is, how it is verified, what it reached, and what it owns. */
export function ConnectionDetail({ id }: { id: string }) {
  const router = useRouter();
  const query = useConnection(id);
  const providers = useProviders();
  // Same actions and rules as the list row; after a delete there is nothing left to show here.
  const actions = useConnectionActions({ onDeleted: () => router.push("/infrastructure/providers") });
  const connection = query.data;
  const notFound = query.error instanceof ApiError && query.error.status === 404;
  const descriptor = providers.data?.find((p) => p.type === connection?.provider_type);

  return (
    <div className="space-y-4">
      <Link className="inline-flex items-center gap-1 text-sm underline-offset-4 hover:underline" href="/infrastructure/providers">
        <ArrowLeft className="size-3.5" /> Providers
      </Link>
      {query.isLoading && <Skeleton className="h-64" />}
      {notFound && (
        <EmptyState
          icon={Plug}
          title="Connection not found"
          description="It was deleted, or it belongs to another organization or project."
        />
      )}
      {query.isError && !notFound && <ErrorState error={query.error} onRetry={() => query.refetch()} />}
      {connection && (
        <>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-1">
              <h1 className="text-xl font-semibold">{connection.name}</h1>
              <div className="flex items-center gap-2 text-sm text-muted-foreground">
                {connection.provider_name}
                <ImplementationBadge status={connection.implementation_status} phase={descriptor?.planned_phase ?? null} />
              </div>
              {connection.implementation_status === "preview" && (
                <p className="max-w-2xl text-xs text-amber-300/90">
                  Preview: implemented against the provider&apos;s documented API and tested with simulated responses, but not
                  yet verified against a live account.
                </p>
              )}
            </div>
            {actions.menu(connection)}
          </div>
          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader><CardTitle className="text-base">Validation</CardTitle></CardHeader>
              <CardContent className="space-y-3 text-sm">
                <ValidationResult connection={connection} explain />
                <IdentityFacts connection={connection} />
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle className="text-base">Access</CardTitle></CardHeader>
              <CardContent>
                <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-2 text-sm">
                  <dt className="text-muted-foreground">Endpoint</dt>
                  <dd className="break-all font-mono text-xs">{connection.endpoint ?? "—"}</dd>
                  <dt className="text-muted-foreground">TLS</dt>
                  <dd className="space-y-1">
                    {connection.tls_mode === "not_applicable" ? "—" : <TlsBadge connection={connection} />}
                    {connection.tls_detail && <p className="break-all text-xs text-muted-foreground">{connection.tls_detail}</p>}
                  </dd>
                  <dt className="text-muted-foreground">Credential</dt>
                  <dd>
                    {connection.credential ? (
                      <Link className="underline underline-offset-4" href="/security/credentials">
                        {connection.credential.name}
                      </Link>
                    ) : (
                      "None"
                    )}
                    {connection.credential && (
                      <span className="text-xs text-muted-foreground"> · {humanize(connection.credential.kind)}</span>
                    )}
                  </dd>
                  <dt className="text-muted-foreground">Created</dt>
                  <dd>{formatRelative(connection.created_at)}</dd>
                </dl>
              </CardContent>
            </Card>
          </div>
          <OwnedMachines connection={connection} />
          {connection.capabilities.includes("discover") && (
            <Card>
              <CardHeader><CardTitle className="text-base">Machines at the provider</CardTitle></CardHeader>
              <CardContent>
                <ConnectionInventory connection={connection} />
              </CardContent>
            </Card>
          )}
          {actions.dialogs}
        </>
      )}
    </div>
  );
}

function IdentityFacts({ connection }: { connection: ProviderConnection }) {
  const locked = lockedFields(connection);
  const reached = Object.entries(connection.validated_identity ?? {});
  return (
    <div className="space-y-1 border-t border-border/60 pt-3 text-xs">
      {reached.length > 0 && (
        <p>
          <span className="text-muted-foreground">Reached: </span>
          {reached.map(([key, value]) => `${humanize(key)} ${value}`).join(" · ")}
        </p>
      )}
      {connection.identity_fields.length > 0 && (
        <p className="flex gap-1.5 text-muted-foreground">
          {locked.length > 0 && <Lock className="mt-0.5 size-3 shrink-0" />}
          {locked.length > 0
            ? `${locked.map(humanize).join(", ")} cannot change while machines belong to this connection.`
            : `${connection.identity_fields.map(humanize).join(", ")} identify where this connection points; changing one needs a new validation.`}
        </p>
      )}
    </div>
  );
}

function OwnedMachines({ connection }: { connection: ProviderConnection }) {
  const router = useRouter();
  const machines = connection.machines ?? [];
  const check = useCheckMachines();
  const canCheck = useCan("infrastructure.write") && connection.capabilities.includes("status") && machines.length > 0;
  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between gap-3">
        <div className="space-y-1">
          <CardTitle className="text-base">Machines that belong to this connection</CardTitle>
          {connection.provider_type === "local" && machines.length > 0 && (
            <p className="text-xs text-muted-foreground">
              Compared with their containers every minute: address, ports and whether they started.
            </p>
          )}
        </div>
        {canCheck && (
          <Button
            size="sm"
            variant="outline"
            disabled={check.isPending}
            onClick={() =>
              check.mutate(connection.id, {
                onSuccess: (op) =>
                  toast.info(`Checking machines on ${connection.name}`, {
                    action: { label: "View", onClick: () => router.push(`/operations/${op.id}`) },
                  }),
                onError: (e) => toast.error("Could not check the machines", { description: e.message }),
              })
            }
          >
            <ScanSearch /> Check machines
          </Button>
        )}
      </CardHeader>
      <CardContent className="px-0">
        {machines.length === 0 ? (
          <p className="px-6 text-sm text-muted-foreground">
            None. A connection without machines can be edited freely or deleted.
          </p>
        ) : (
          <Table containerClassName="scrollbar-visible">
            <TableHeader>
              <TableRow>
                <TableHead className="pl-6">Machine</TableHead>
                <TableHead>State</TableHead>
                <TableHead>SSH</TableHead>
                <TableHead>Lifecycle control</TableHead>
                <TableHead>Provider check</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {machines.map((m) => (
                <TableRow key={m.id}>
                  <TableCell className="pl-6">
                    <Link className="font-medium underline-offset-4 hover:underline" href={`/infrastructure/machines/${m.id}`}>
                      {m.name}
                    </Link>
                  </TableCell>
                  <TableCell className="text-sm">{humanize(m.lifecycle_state)}</TableCell>
                  <TableCell className="text-sm">{humanize(m.connectivity_status)}</TableCell>
                  <TableCell>
                    {m.provisioned ? (
                      <StatusPill tone="success">Platform-created</StatusPill>
                    ) : (
                      <span className="text-xs text-muted-foreground">Imported: inspect and SSH only</span>
                    )}
                  </TableCell>
                  <TableCell className="max-w-96 whitespace-normal" data-provider-check={m.name}>
                    {!m.provider_checked_at ? (
                      <span className="text-xs text-muted-foreground">Not checked yet</span>
                    ) : m.provider_problems?.length ? (
                      <div className="space-y-1">
                        <StatusPill tone="warning" icon={AlertTriangle}>Needs attention</StatusPill>
                        {m.provider_problems.map((p) => (
                          <p key={p.code} className="text-xs text-amber-200">{p.message}</p>
                        ))}
                      </div>
                    ) : (
                      <StatusPill tone="success">Matches the provider</StatusPill>
                    )}
                    {m.provider_checked_at && (
                      <p className="text-xs text-muted-foreground">Checked {formatRelative(m.provider_checked_at)}</p>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}

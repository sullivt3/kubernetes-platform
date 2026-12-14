"use client";
import { useQueryClient } from "@tanstack/react-query";
import { Compass, RefreshCw, Search } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { startTransition, useEffect, useOptimistic, useRef, useState } from "react";
import { toast } from "sonner";

import { EmptyState, ErrorState, PageHeader, TableSkeleton } from "@/components/common/page";
import { YamlEditor } from "@/components/common/yaml-editor";
import { useCan } from "@/components/providers/auth";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { LinkedClusterScope, LiveError } from "@/features/kubernetes/shared";
import { workloadHref } from "@/features/workloads/workspace-state";
import { api, ApiError } from "@/lib/api/client";
import {
  explorerBase, refreshCatalog, useExplorerCatalog, useExplorerDetail, useExplorerList,
  type ExplorerCatalog, type ExplorerDescriptor, type ExplorerResult, type ExplorerReveal,
} from "@/lib/api/explorer";
import { useClusterNamespaces } from "@/lib/api/kube";
import { formatRelative } from "@/lib/format";
import { ChangeExisting, CreatePanel } from "./change-panel";
import {
  CLOSE_TARGET, EXPLORER_TABS, explorerState, filterCatalog, groupVersion, ownerHref, resolveSelection, selectType, updateExplorer,
  type ExplorerTab, type ExplorerUrlState,
} from "./explorer-state";

const PICKER_LIMIT = 400;
const SCHEMA_LABELS: Record<ExplorerDescriptor["schema"], string> = {
  structural: "structural CRD schema", none: "no CRD schema", openapi_v3: "OpenAPI v3 schema", unavailable: "no published schema", unknown: "schema coverage unknown",
};
const REASONS: Record<string, string> = {
  forbidden: "access denied", unauthorized: "credentials rejected", deadline: "time limit reached", too_large: "response too large",
  unavailable: "API unavailable", removed: "not served", error: "request rejected", invalid: "invalid response", truncated: "list truncated",
  request_limit: "request limit reached", byte_limit: "byte limit reached", descriptor_limit: "descriptor limit reached",
};
const reason = (code: string) => REASONS[code] ?? code;

type Update = (values: Record<string, string>, replace?: boolean) => void;

export function ApiExplorerPage() {
  return (
    <div className="space-y-6">
      <PageHeader title="API explorer" description="Discover every API resource the cluster serves, including custom and aggregated types. Lists show identity and conditions; content needs an audited reveal, and changes go through a server-side review." />
      <LinkedClusterScope>{(clusterId) => <Workspace clusterId={clusterId} />}</LinkedClusterScope>
    </div>
  );
}

function Workspace({ clusterId }: { clusterId: string }) {
  const router = useRouter();
  const pathname = usePathname();
  const search = useSearchParams();
  const state = explorerState(new URLSearchParams(search.toString()), clusterId);
  const update: Update = (values, replace = false) => {
    const query = updateExplorer(new URLSearchParams(search.toString()), clusterId, values);
    router[replace ? "replace" : "push"](`${pathname}?${query}`, { scroll: false });
  };
  const catalog = useExplorerCatalog(clusterId);
  const queryClient = useQueryClient();
  const [refreshing, setRefreshing] = useState(false);
  const [refreshError, setRefreshError] = useState<unknown>(null);
  const refresh = async () => {
    setRefreshing(true); setRefreshError(null);
    try { queryClient.setQueryData(["clusters", clusterId, "explorer", "catalog"], await refreshCatalog(clusterId)); }
    catch (e) { setRefreshError(e); }
    finally { setRefreshing(false); }
  };
  if (catalog.isLoading) return <Skeleton className="h-96" />;
  if (catalog.isError && !catalog.data) {
    const denied = catalog.error instanceof ApiError && catalog.error.status === 403;
    return <ErrorState title={denied ? "API discovery denied" : "API discovery unavailable"} error={catalog.error} onRetry={() => catalog.refetch()} />;
  }
  const data = catalog.data!;
  return (
    <div className="space-y-4">
      <CatalogStatus catalog={data} refreshing={refreshing} onRefresh={() => void refresh()} />
      {refreshError !== null && <p role="alert" className="text-sm text-amber-300">Catalog refresh failed; the previous catalog is still shown. {(refreshError as Error).message}</p>}
      {catalog.isError && <p role="status" className="text-sm text-amber-300">The latest catalog read failed; showing the last successful catalog.</p>}
      <div className="grid gap-4 lg:grid-cols-[320px_minmax(0,1fr)]">
        <Picker catalog={data} state={state} update={update} />
        <div className="min-w-0 space-y-4">
          {state.invalid && <p role="alert" className="text-sm text-amber-300">The link&apos;s resource identity is malformed and was ignored.</p>}
          {!state.selection
            ? <EmptyState icon={Compass} title="Choose a resource type" description="Pick a type from the catalog. Built-in, aggregated and custom resources appear here with their scope, verbs, schema coverage and what you may change." />
            : <Selected clusterId={clusterId} catalog={data} state={state} update={update} />}
        </div>
      </div>
    </div>
  );
}

function CatalogStatus({ catalog, refreshing, onRefresh }: { catalog: ExplorerCatalog; refreshing: boolean; onRefresh: () => void }) {
  const { cache } = catalog;
  return (
    <div className="flex flex-wrap items-start justify-between gap-3 rounded-lg border p-3 text-xs text-muted-foreground" role="status" aria-label="Catalog coverage">
      <div className="space-y-1">
        <p className="text-sm text-foreground">{catalog.descriptors.length} resource type{catalog.descriptors.length === 1 ? "" : "s"} discovered{catalog.truncated ? ` (stopped at the ${catalog.limits.descriptors ?? 1024}-type limit)` : ""}</p>
        <p>
          {cache.source === "live" ? "Read live" : cache.source === "cache" ? `Cached ${Math.round(cache.age_seconds)}s ago` : `Stale: refresh failed (${reason(cache.refresh_error ?? "error")}); last success ${Math.round(cache.age_seconds)}s ago`}
          {" · "}{catalog.requests} discovery request{catalog.requests === 1 ? "" : "s"}{catalog.rejected_entries ? ` · ${catalog.rejected_entries} malformed entr${catalog.rejected_entries === 1 ? "y" : "ies"} ignored` : ""}
        </p>
        {catalog.partial.length > 0
          ? <p className="text-amber-300">Partial catalog: {catalog.partial.map((p) => `${p.source} (${reason(p.reason)})`).join(" · ")}. Types from these sources may be missing or unverified.</p>
          : <p>All discovery sources answered.</p>}
      </div>
      <Button size="sm" variant="outline" disabled={refreshing} onClick={onRefresh}><RefreshCw className={refreshing ? "animate-spin" : ""} /> Refresh catalog</Button>
    </div>
  );
}

function Picker({ catalog, state, update }: { catalog: ExplorerCatalog; state: ExplorerUrlState; update: Update }) {
  const [draft, setDraft] = useOptimistic(state.search);
  const matches = filterCatalog(catalog.descriptors, draft, state.allVersions);
  const shown = matches.slice(0, PICKER_LIMIT);
  const selected = state.selection;
  return (
    <div className="space-y-2 rounded-lg border p-3" aria-label="Resource types">
      <div className="relative">
        <Search className="pointer-events-none absolute top-2 left-2 size-4 text-muted-foreground" />
        <Input className="h-8 pl-8" aria-label="Search resource types" placeholder="Kind, resource, group or short name" value={draft}
          onChange={(e) => { const value = e.target.value; startTransition(() => { setDraft(value); update({ q: value }, true); }); }} />
      </div>
      <label className="flex items-center gap-2 text-xs"><input type="checkbox" checked={state.allVersions} onChange={(e) => update({ all: e.target.checked ? "1" : "" }, true)} /> Show every served version</label>
      <p className="text-xs text-muted-foreground">{matches.length} of {catalog.descriptors.length} types{matches.length > PICKER_LIMIT ? `; showing the first ${PICKER_LIMIT}, refine the search` : ""}</p>
      <ul className="max-h-[560px] space-y-0.5 overflow-auto">
        {shown.map((d) => {
          const active = selected?.group === d.group && selected.version === d.version && selected.resource === d.resource;
          return (
            <li key={`${d.group_version}/${d.resource}`}>
              <button type="button" aria-current={active ? "true" : undefined} onClick={() => update(selectType(d, state.namespace))}
                className={`w-full rounded px-2 py-1 text-left text-sm hover:bg-muted ${active ? "bg-muted font-medium" : ""}`}>
                <span>{d.kind}</span> <span className="text-xs text-muted-foreground">{d.group_version}</span>
                <span className="ml-1 inline-flex gap-1">
                  {d.source === "crd" && <Badge variant="outline" className="h-4 px-1 text-[10px]">CRD</Badge>}
                  {d.source === "unverified" && <Badge variant="outline" className="h-4 px-1 text-[10px]">unverified</Badge>}
                  {d.policy.mutations.enabled && <Badge variant="outline" className="h-4 px-1 text-[10px]">editable</Badge>}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
      {!matches.length && <p className="text-sm text-muted-foreground">No types match.</p>}
    </div>
  );
}

function Selected({ clusterId, catalog, state, update }: { clusterId: string; catalog: ExplorerCatalog; state: ExplorerUrlState; update: Update }) {
  const selection = state.selection!;
  const resolution = resolveSelection(catalog, selection);
  if (resolution.state !== "found") {
    const gv = groupVersion(selection);
    return (
      <div className="space-y-3 rounded-lg border border-amber-500/40 p-4" role="alert" aria-label="Selection not in catalog">
        <p className="font-medium">{gv} · {selection.resource}</p>
        <p className="text-sm">{resolution.state === "partial"
          ? `This type was not in the catalog because discovery of ${resolution.source} was incomplete (${reason(resolution.reason)}). The selection is kept; refresh the catalog to retry.`
          : "This cluster does not serve this group, version and resource (it may have been removed). The selection is kept; nothing else was chosen for you."}</p>
        {resolution.alternatives.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 text-sm">Served versions of {selection.resource}:
            {resolution.alternatives.map((d) => <Button key={d.version} size="sm" variant="outline" onClick={() => update(selectType(d, state.namespace))}>{d.group_version}</Button>)}
          </div>
        )}
      </div>
    );
  }
  return <TypeView key={`${resolution.descriptor.group_version}/${resolution.descriptor.resource}`} clusterId={clusterId} d={resolution.descriptor} catalog={catalog} state={state} update={update} />;
}

function DescriptorSummary({ d }: { d: ExplorerDescriptor }) {
  const m = d.policy.mutations;
  return (
    <div className="space-y-2 rounded-lg border p-4" aria-label="Resource type">
      <div className="flex flex-wrap items-baseline gap-2">
        <h2 className="text-lg font-semibold">{d.kind}</h2>
        <span className="font-mono text-sm text-muted-foreground">{d.group_version} · {d.resource}</span>
        {!d.preferred && <Badge variant="outline">not the preferred version ({d.preferred_version})</Badge>}
      </div>
      <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
        <div><dt className="inline text-muted-foreground">Scope: </dt><dd className="inline">{d.namespaced ? "Namespaced" : "Cluster"}</dd></div>
        <div><dt className="inline text-muted-foreground">Source: </dt><dd className="inline">{d.source === "crd" ? `CRD ${d.crd_definition}` : d.source === "unverified" ? "unverified (CRD list unreadable)" : "built-in or aggregated API"}</dd></div>
        <div><dt className="inline text-muted-foreground">Schema: </dt><dd className="inline">{SCHEMA_LABELS[d.schema]}</dd></div>
        <div><dt className="inline text-muted-foreground">Verbs: </dt><dd className="inline font-mono text-xs">{d.verbs.join(", ") || "none"}</dd></div>
        {d.short_names.length > 0 && <div><dt className="inline text-muted-foreground">Short names: </dt><dd className="inline font-mono text-xs">{d.short_names.join(", ")}</dd></div>}
        {d.subresources.length > 0 && <div><dt className="inline text-muted-foreground">Subresources: </dt><dd className="inline font-mono text-xs">{d.subresources.join(", ")} (information only)</dd></div>}
        <div><dt className="inline text-muted-foreground">Content: </dt><dd className="inline">{d.policy.content === "registry" ? "shown (also in its dedicated view)" : d.policy.content === "secret_reveal" ? "Secret values stay in the Secret view" : "withheld until an audited reveal"}</dd></div>
        <div><dt className="inline text-muted-foreground">Changes: </dt><dd className="inline">{m.enabled ? m.actions.map((a) => a.replace("_", " ")).join(", ") : m.reason ?? "none"}</dd></div>
      </dl>
    </div>
  );
}

function TypeView({ clusterId, d, catalog, state, update }: { clusterId: string; d: ExplorerDescriptor; catalog: ExplorerCatalog; state: ExplorerUrlState; update: Update }) {
  const [creating, setCreating] = useState(false);
  const namespaces = useClusterNamespaces(d.namespaced ? clusterId : null);
  const names = (namespaces.data ?? []).map((n) => n.name);
  const namespace = d.namespaced ? state.namespace : "";
  const created = (result: ExplorerResult) => {
    setCreating(false);
    toast.success(`Created ${result.kind} ${result.name}`, { description: "Controllers may still be acting on it; its conditions show progress." });
    update({ obj: result.name, objNs: result.namespace ?? "", uid: result.uid ?? "", tab: "overview" });
  };
  return (
    <div className="space-y-4">
      <DescriptorSummary d={d} />
      <div className="flex flex-wrap items-center gap-3">
        {d.namespaced && (
          <select className="h-8 rounded-md border bg-background px-2 text-sm" aria-label="Namespace" value={namespace} onChange={(e) => update({ ns: e.target.value, filter: "", ...CLOSE_TARGET })}>
            <option value="">All namespaces</option>
            {namespace && !names.includes(namespace) && <option value={namespace}>{namespace} (not returned)</option>}
            {names.map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
        )}
        {d.namespaced && namespaces.isError && <span className="text-xs text-amber-300">Namespace choices could not be read; listing is independent.</span>}
        {d.policy.mutations.actions.includes("create") && !creating && <Button size="sm" onClick={() => setCreating(true)}>Create {d.kind}</Button>}
        {!d.policy.mutations.enabled && d.policy.mutations.reason && <span className="text-xs text-muted-foreground">{d.policy.mutations.reason}</span>}
      </div>
      {creating && <CreatePanel clusterId={clusterId} descriptor={d} namespaces={names} defaultNamespace={namespace} close={() => setCreating(false)} created={created} />}
      {d.policy.list
        ? <ObjectList clusterId={clusterId} d={d} catalog={catalog} namespace={namespace} state={state} update={update} />
        : <EmptyState title="Listing is not available" description="Kubernetes does not advertise the list verb for this resource, so the explorer cannot enumerate it." />}
      {state.target && <DetailDialog key={`${state.target.namespace}/${state.target.name}`} clusterId={clusterId} d={d} catalog={catalog} state={state} update={update} />}
    </div>
  );
}

function conditionText(conditions: { type: string; status: string }[]) {
  if (!conditions.length) return "—";
  const notTrue = conditions.filter((c) => c.status !== "True");
  return notTrue.length ? notTrue.map((c) => `${c.type}=${c.status}`).slice(0, 2).join(", ") : `${conditions.length} true`;
}

function ObjectList({ clusterId, d, catalog, namespace, state, update }: { clusterId: string; d: ExplorerDescriptor; catalog: ExplorerCatalog; namespace: string; state: ExplorerUrlState; update: Update }) {
  const list = useExplorerList(clusterId, { group: d.group, version: d.version, resource: d.resource }, namespace);
  const [filter, setFilter] = useOptimistic(state.filter);
  const pages = list.data?.pages ?? [];
  const items = pages.flatMap((p) => p.items);
  const last = pages[pages.length - 1];
  const needle = filter.trim().toLowerCase();
  const rows = needle ? items.filter((r) => r.name.toLowerCase().includes(needle)) : items;
  const denied = list.error instanceof ApiError && list.error.status === 403;
  return (
    <div className="space-y-3" aria-label={`${d.kind} objects`}>
      <div className="flex flex-wrap items-center gap-3">
        <Input className="h-8 w-56" aria-label="Filter by name" placeholder="Filter loaded names" value={filter}
          onChange={(e) => { const value = e.target.value; startTransition(() => { setFilter(value); update({ filter: value }, true); }); }} />
        {last && (
          <span className="text-xs text-muted-foreground" role="status">
            {items.length} loaded{last.coverage.complete ? " (complete)" : last.coverage.remaining_item_count !== null ? ` · about ${last.coverage.remaining_item_count} more` : " · more available"}
            {last.coverage.truncated ? ` · stopped at the ${last.coverage.logical_limit}-object limit; choose a namespace` : ""} · read {formatRelative(last.observed_at)}
          </span>
        )}
        <Button size="sm" variant="ghost" className="ml-auto" disabled={list.isFetching} onClick={() => list.refetch()}><RefreshCw className={list.isFetching ? "animate-spin" : ""} /> Refresh</Button>
      </div>
      {list.isError && pages.length > 0 && <p role="status" className="text-sm text-amber-300">The latest read failed; showing objects from the last successful read.</p>}
      {list.isLoading && <TableSkeleton rows={5} columns={6} />}
      {list.isError && !pages.length && (denied
        ? <ErrorState title="Kubernetes denied listing this resource" error={list.error} onRetry={() => list.refetch()} />
        : <LiveError error={list.error} clusterId={clusterId} onRetry={() => list.refetch()} />)}
      {pages.length > 0 && rows.length === 0 && (
        <EmptyState title={`No ${d.resource}`} description={needle ? "No loaded names match this filter." : last?.coverage.complete ? (namespace ? `Nothing in namespace ${namespace}.` : "Nothing in this cluster.") : "No objects returned on this page."} />
      )}
      {rows.length > 0 && (
        <div className="rounded-lg border">
          <Table>
            <TableHeader><TableRow><TableHead>Name</TableHead>{d.namespaced && <TableHead>Namespace</TableHead>}<TableHead>Age</TableHead><TableHead>Conditions</TableHead><TableHead>Controller</TableHead><TableHead className="text-right">Finalizers</TableHead></TableRow></TableHeader>
            <TableBody>
              {rows.map((r) => {
                const owner = r.controller ? ownerHref(clusterId, catalog, r.controller, r.namespace) : null;
                return (
                  <TableRow key={r.uid}>
                    <TableCell><button type="button" className="font-mono text-left underline-offset-2 hover:underline" onClick={() => update({ obj: r.name, objNs: r.namespace ?? "", uid: r.uid, tab: "overview" })}>{r.name}</button>{r.deletion_timestamp && <Badge variant="outline" className="ml-2">deleting</Badge>}</TableCell>
                    {d.namespaced && <TableCell className="text-sm">{r.namespace}</TableCell>}
                    <TableCell className="text-sm">{r.created_at ? formatRelative(r.created_at) : "—"}</TableCell>
                    <TableCell className="text-xs">{conditionText(r.conditions)}</TableCell>
                    <TableCell className="text-xs">{r.controller ? (owner ? <Link className="underline" href={owner}>{r.controller.kind}/{r.controller.name}</Link> : `${r.controller.kind}/${r.controller.name}`) : "—"}</TableCell>
                    <TableCell className="text-right text-sm">{r.finalizer_count}</TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </div>
      )}
      {list.hasNextPage && <Button size="sm" variant="outline" disabled={list.isFetchingNextPage} onClick={() => list.fetchNextPage()}>Load next {100} objects</Button>}
    </div>
  );
}

function DetailDialog({ clusterId, d, catalog, state, update }: { clusterId: string; d: ExplorerDescriptor; catalog: ExplorerCatalog; state: ExplorerUrlState; update: Update }) {
  const target = state.target!;
  const namespace = d.namespaced ? target.namespace : null;
  const detail = useExplorerDetail(clusterId, { group: d.group, version: d.version, resource: d.resource, namespace, name: target.name, expected_uid: target.uid });
  const data = detail.data;
  const pinned = useRef(false);
  // Each executed change remounts the change panel on the re-read object, so no later review can
  // carry a resourceVersion (or revealed content) from before that change.
  const [changes, setChanges] = useState(0);
  useEffect(() => {
    // A link without a UID pins the first verified object for this dialog (replace, not a new history entry).
    if (!target.uid && data?.summary.uid && !pinned.current) { pinned.current = true; update({ uid: data.summary.uid }, true); }
  }, [target.uid, data, update]);
  const close = () => update(CLOSE_TARGET);
  const replaced = detail.error instanceof ApiError && detail.error.status === 409;
  const gone = detail.error instanceof ApiError && detail.error.status === 404;
  const tab: ExplorerTab = target.tab;
  const current = data && (!target.uid || data.summary.uid === target.uid) && !detail.isError;
  const done = (result: ExplorerResult) => {
    setChanges((n) => n + 1);
    if (result.action === "delete") { toast.success(`Deletion requested for ${result.name}`, { description: "Finalizers and controllers may delay or undo removal; the list shows what remains." }); close(); }
    else toast.success(`${result.kind} ${result.name} ${result.status}`, { description: "Kubernetes accepted the change; controllers may still act on it." });
  };
  const dedicated = d.policy.registry_key ? workloadHref(clusterId, d.kind, { name: target.name, namespace: namespace ?? "", uid: data?.summary.uid }) : null;
  return (
    <Dialog open onOpenChange={(open) => !open && close()}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-5xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">{d.kind} <span className="font-mono">{target.name}</span></DialogTitle>
          <DialogDescription>{d.group_version} · {namespace ? `namespace ${namespace}` : "cluster-scoped"} · fresh read on open</DialogDescription>
        </DialogHeader>
        {detail.isLoading && <Skeleton className="h-64" />}
        {replaced && <div role="alert" className="space-y-2"><p>This object was deleted and recreated since the link was made, so the controls for the old object are hidden.</p><div className="flex gap-2"><Button size="sm" variant="outline" onClick={() => update({ uid: "" }, true)}>Open the current object</Button><Button size="sm" variant="ghost" onClick={close}>Close</Button></div></div>}
        {gone && <div role="alert" className="space-y-2"><p>This object no longer exists or is not visible to this connection.</p><Button size="sm" variant="outline" onClick={close}>Close</Button></div>}
        {detail.isError && !replaced && !gone && <LiveError error={detail.error} clusterId={clusterId} onRetry={() => detail.refetch()} />}
        {current && data && (
          <div className="space-y-4">
            <div className="flex flex-wrap gap-1" role="tablist" aria-label="Detail views">
              {EXPLORER_TABS.map((t) => <Button key={t} role="tab" aria-selected={tab === t} size="sm" variant={tab === t ? "default" : "outline"} onClick={() => update({ tab: t }, true)}>{t === "change" ? "Change" : t === "content" ? "Content" : "Overview"}</Button>)}
            </div>
            {tab === "overview" && (
              <div className="space-y-3 text-sm">
                <dl className="grid gap-x-6 gap-y-1 sm:grid-cols-2">
                  <div><dt className="inline text-muted-foreground">UID: </dt><dd className="inline font-mono text-xs">{data.summary.uid}</dd></div>
                  <div><dt className="inline text-muted-foreground">Resource version: </dt><dd className="inline font-mono text-xs">{data.summary.resource_version}</dd></div>
                  <div><dt className="inline text-muted-foreground">Created: </dt><dd className="inline">{data.summary.created_at ? formatRelative(data.summary.created_at) : "—"}</dd></div>
                  <div><dt className="inline text-muted-foreground">Generation: </dt><dd className="inline">{data.summary.generation ?? "—"}{data.summary.observed_generation != null ? ` (observed ${data.summary.observed_generation})` : ""}</dd></div>
                  <div><dt className="inline text-muted-foreground">Labels: </dt><dd className="inline">{data.summary.label_count}</dd></div>
                  <div><dt className="inline text-muted-foreground">Finalizers / owners: </dt><dd className="inline">{data.summary.finalizer_count} / {data.summary.owner_count}</dd></div>
                </dl>
                {data.summary.deletion_timestamp && <p className="text-amber-300">Deletion requested {formatRelative(data.summary.deletion_timestamp)}; waiting on finalizers.</p>}
                {data.summary.controller && (() => { const href = ownerHref(clusterId, catalog, data.summary.controller, namespace); return <p>Controlled by {href ? <Link className="underline" href={href}>{data.summary.controller.kind}/{data.summary.controller.name}</Link> : `${data.summary.controller.kind}/${data.summary.controller.name} (no unambiguous view)`}; the controller may revert manual changes.</p>; })()}
                <div><p className="font-medium">Conditions</p>{data.summary.conditions.length ? <ul className="space-y-0.5">{data.summary.conditions.map((c) => <li key={c.type}>{c.type}: <strong>{c.status}</strong>{c.last_transition_time ? ` · ${formatRelative(c.last_transition_time)}` : ""}</li>)}</ul> : <p className="text-muted-foreground">No conditions reported.</p>}</div>
                {dedicated && <Link className="underline" href={dedicated}>Open in the dedicated {d.kind} workspace</Link>}
                <p className="text-xs text-muted-foreground">Read {formatRelative(data.observed_at)}.</p>
              </div>
            )}
            {tab === "content" && <ContentTab clusterId={clusterId} d={d} yaml={data.yaml} notice={data.notice} target={{ namespace, name: target.name, uid: data.summary.uid }} />}
            {tab === "change" && (d.policy.mutations.enabled
              ? <ChangeExisting key={changes} clusterId={clusterId} descriptor={d} summary={data.summary} registryYaml={data.yaml} done={done} />
              : <p className="text-sm text-muted-foreground">{d.policy.mutations.reason ?? "No changes are available for this type."}</p>)}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

function ContentTab({ clusterId, d, yaml, notice, target }: { clusterId: string; d: ExplorerDescriptor; yaml?: string; notice?: string; target: { namespace: string | null; name: string; uid: string } }) {
  const canReveal = useCan("secrets.reveal");
  const [revealed, setRevealed] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const generation = useRef(0);
  useEffect(() => () => { generation.current += 1; }, []);
  if (yaml !== undefined) return <YamlEditor value={yaml} readOnly height="420px" />;
  if (d.policy.content === "secret_reveal") return <p className="text-sm">{notice} <Link className="underline" href={workloadHref(clusterId, "Secret", { name: target.name, namespace: target.namespace ?? "", uid: target.uid }) ?? "/configuration/secrets"}>Open the Secret view</Link></p>;
  const reveal = async () => {
    const id = ++generation.current;
    setBusy(true); setError(null);
    try {
      const data = await api.post<ExplorerReveal>(`${explorerBase(clusterId)}/reveal`, { group: d.group, version: d.version, resource: d.resource, namespace: target.namespace, name: target.name, expected_uid: target.uid });
      if (id === generation.current) setRevealed(data.yaml);
    } catch (e) { if (id === generation.current) setError(e); } finally { if (id === generation.current) setBusy(false); }
  };
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">{notice ?? "Content is withheld."} Revealing it is recorded in the audit log; it is shown only here and is not stored in the browser.</p>
      {revealed === null
        ? (canReveal ? <Button variant="outline" disabled={busy} onClick={() => void reveal()}>Reveal content (audited)</Button> : <p className="text-sm">Revealing content needs the secrets.reveal permission.</p>)
        : <div className="space-y-2"><Button variant="outline" size="sm" onClick={() => { generation.current += 1; setRevealed(null); }}>Hide content</Button><YamlEditor value={revealed} readOnly height="420px" /></div>}
      {error !== null && <ErrorState error={error} />}
    </div>
  );
}

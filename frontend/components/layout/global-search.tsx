"use client";

import { Activity, Boxes, Search } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Command, CommandDialog, CommandGroup, CommandInput, CommandItem, CommandList } from "@/components/ui/command";
import { useAuth } from "@/components/providers/auth";
import { Button } from "@/components/ui/button";
import { useClusters, useOperations } from "@/lib/api/hooks";
import { pagePermission } from "@/lib/api/identity";
import { SEARCH_KINDS, localMatch, resourceGroups, resourceHref, type SearchHit, type SearchKind } from "@/lib/api/resource-search";
import { NAVIGATION } from "@/lib/navigation";
import { useResourceSearch } from "@/features/search/use-resource-search";
import { useSelectedCluster } from "./cluster-context";

const LABELS: Record<SearchKind, string> = { cluster: "Clusters", machine: "Machines", node: "Nodes", pod: "Pods", deployment: "Deployments", namespace: "Namespaces", service: "Services" };

function SearchContent({ go }: { go: (href: string) => void }) {
  const [text, setText] = useState("");
  const [scope, setScope] = useState("selected");
  const [kind, setKind] = useState<SearchKind | "all">("all");
  const [navigationError, setNavigationError] = useState("");
  const auth = useAuth();
  const permissions = auth?.context?.permissions ?? [];
  const clusters = useClusters();
  const operations = useOperations({ limit: 20 });
  const { clusterId, setClusterId } = useSelectedCluster();
  const selected = clusters.data?.find((c) => c.id === clusterId);
  const canRead = permissions.includes("clusters.read");
  const term = text.trim();
  const eligible = canRead && term.length >= 2 && term.length <= 128 && (scope === "all" || Boolean(selected && !clusters.isError));
  const context = JSON.stringify([auth?.user?.subject, auth?.context?.organization_id, auth?.context?.project_id, permissions]);
  const results = useResourceSearch(text, scope === "selected" ? selected?.id : undefined, kind, eligible, context);
  const { groups, limited, count } = resourceGroups(results.data?.items ?? []);
  const sections = NAVIGATION.map((section) => ({ ...section, items: section.items.filter((item) => permissions.includes(pagePermission(item.href)) && localMatch(text, section.title, item.title, ...(item.keywords ?? []))) })).filter((s) => s.items.length);
  const ops = operations.isError ? [] : (operations.data?.items ?? []).filter((op) => localMatch(text, "operation", op.title, op.id, op.status));
  const openResource = (hit: SearchHit) => {
    const href = resourceHref(hit);
    if (!href || hit.cluster_id && (clusters.isError || !clusters.data?.some((c) => c.id === hit.cluster_id))) {
      setNavigationError("This target is no longer available in the current access context. Refresh the search."); return;
    }
    if (hit.cluster_id) setClusterId(hit.cluster_id);
    go(href);
  };
  return <Command shouldFilter={false} loop>
    <CommandInput autoFocus aria-label="Search query" placeholder="Search pages, operations and resources…" value={text} onValueChange={(value) => { setText(value); setNavigationError(""); }} />
    <div className="flex flex-wrap gap-2 border-b p-2" onKeyDown={(event) => event.stopPropagation()}>
      <label className="text-xs">Resource scope<select aria-label="Resource search scope" value={scope} onChange={(e) => { setScope(e.target.value); setNavigationError(""); }} className="mt-1 block h-8 max-w-64 rounded border bg-background px-2 text-xs"><option value="selected">Selected cluster{selected ? `: ${selected.name}` : " (choose in top bar)"}</option><option value="all">All authorized clusters</option></select></label>
      <label className="text-xs">Resource type<select aria-label="Resource search type" value={kind} onChange={(e) => setKind(e.target.value as SearchKind | "all")} className="mt-1 block h-8 rounded border bg-background px-2 text-xs"><option value="all">All types</option>{SEARCH_KINDS.filter((k) => k !== "machine" || permissions.includes("infrastructure.read")).map((k) => <option key={k} value={k}>{LABELS[k]}</option>)}</select></label>
    </div>
    <div className="space-y-1 px-3 py-2 text-xs text-muted-foreground" role="status" aria-live="polite">
      {!canRead ? <p>Resource search requires cluster-read permission.</p> : term.length < 2 ? <p>Type at least 2 characters to search resources. Pages and recent operations are available immediately.</p> : term.length > 128 ? <p>Use at most 128 characters for resource search.</p> : scope === "selected" && !selected ? <p>Choose a cluster in the top bar, or select All authorized clusters.</p> : scope === "selected" && clusters.isError ? <p>Selected-cluster inventory unavailable. Retry after refreshing the cluster list.</p> : results.pending ? <p>Searching resources…</p> : results.error ? <p role="alert">Resource search failed: {results.error.message} <button className="underline" onClick={results.retry}>Retry resource search</button></p> : results.data ? <>
        <p>{count} resource result(s) · {results.data.elapsed_ms} ms. Statuses are saved lifecycle or live API summaries.</p>
        {(results.data.partial || limited) && <p className="text-amber-300">Partial or limited results. Some sources or matches were not returned; refine the query, type or scope.</p>}
        {results.data.clusters_truncated && <p>Only the first {results.data.limits.clusters} authorized registrations were searched.</p>}
        {limited && <p>Showing at most 10 per resource group and 50 overall.</p>}
        {results.data.coverage.some((c) => c.state !== "complete") && <details><summary className="cursor-pointer">Search coverage details</summary><ul className="max-h-24 overflow-auto">{results.data.coverage.filter((c) => c.state !== "complete").map((c, i) => <li key={i}>{c.cluster_id ? clusters.data?.find((row) => row.id === c.cluster_id)?.name ?? c.cluster_id : "Saved inventory"} · {LABELS[c.kind]}: {c.state} · inspected {c.scanned}{c.message && ` · ${c.message}`}</li>)}</ul></details>}
      </> : null}
      {navigationError && <p role="alert">{navigationError}</p>}
      {operations.isError && <p>Recent operations unavailable. Page and resource search remain available.</p>}
    </div>
    <CommandList className="max-h-[45dvh]">
      {!sections.length && !ops.length && !count && <p className="px-3 py-5 text-center text-sm">{results.pending ? "Local search has no matches; resource search is in progress." : results.data?.partial ? "No matches from the searched sources." : results.data ? "No matching pages, recent operations or resources." : "No matching pages or recent operations."}</p>}
      {sections.map((section) => <CommandGroup key={section.title} heading={section.title}>{section.items.map((item) => <CommandItem key={item.href} value={`page:${item.href}`} onSelect={() => go(item.href)}><section.icon /><span>{item.title}</span>{item.phase !== undefined && <span className="ml-auto text-[10px] text-muted-foreground">Phase {item.phase}</span>}</CommandItem>)}</CommandGroup>)}
      {!!ops.length && <CommandGroup heading="Recent operations">{ops.map((op) => <CommandItem key={op.id} value={`operation:${op.id}`} onSelect={() => go(`/operations/${op.id}`)}><Activity /><span className="truncate">{op.title}</span><span className="ml-auto text-xs text-muted-foreground">{op.status}</span></CommandItem>)}</CommandGroup>}
      {groups.filter((g) => g.items.length).map((group) => <CommandGroup key={group.kind} heading={`Resources · ${LABELS[group.kind]}`}>{group.items.map((hit) => <CommandItem key={JSON.stringify([hit.cluster_id, hit.namespace, hit.name, hit.resource_id])} value={JSON.stringify([hit.kind, hit.cluster_id, hit.namespace, hit.name, hit.resource_id])} onSelect={() => openResource(hit)}><Boxes /><span className="min-w-0"><span className="block truncate font-medium">{hit.name}</span><span className="block break-words text-xs text-muted-foreground">{hit.kind} · {hit.cluster_name ?? "Registered infrastructure"} · {hit.namespace ?? "Cluster scoped"}{hit.status && ` · ${hit.status}`}</span></span></CommandItem>)}</CommandGroup>)}
    </CommandList>
  </Command>;
}

export function GlobalSearch() {
  const [open, setOpen] = useState(false);
  const router = useRouter();
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") { event.preventDefault(); setOpen((value) => !value); } };
    window.addEventListener("keydown", onKey); return () => window.removeEventListener("keydown", onKey);
  }, []);
  return <>
    <Button variant="outline" className="h-8 min-w-0 w-8 shrink-0 justify-center px-0 text-muted-foreground sm:w-full sm:max-w-sm sm:justify-start sm:gap-2 sm:px-3" aria-label="Search pages and operations and resources" onClick={() => setOpen(true)}><Search className="size-4 shrink-0" /><span className="hidden min-w-0 flex-1 truncate text-left text-sm sm:inline">Search pages, operations, resources…</span><kbd className="hidden shrink-0 rounded border bg-muted px-1.5 font-mono text-[10px] sm:inline">Ctrl K</kbd></Button>
    <CommandDialog open={open} onOpenChange={setOpen} title="Search" description="Search pages, recent operations and authorized resource metadata" className="top-[8vh] max-h-[84dvh]">
      {open && <SearchContent go={(href) => { setOpen(false); router.push(href); }} />}
    </CommandDialog>
  </>;
}

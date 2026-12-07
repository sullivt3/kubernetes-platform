"use client";

import { BookOpen, ChevronRight, Download, Search, X } from "lucide-react";
import { useMemo, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import guide from "./guide.json";
import { searchExcerpt, searchGuide, searchTerms, type HelpChapter, type HelpPart } from "./search";

const chapters: HelpChapter[] = guide.chapters;

function Highlight({ text, query }: { text: string; query: string }) {
  const terms = searchTerms(query).map((term) => term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (!terms.length) return <>{text}</>;
  const pattern = new RegExp(`(${terms.join("|")})`, "gi");
  return <>{text.split(pattern).map((part, i) => i % 2 ? <mark key={i} className="rounded bg-amber-400/25 px-0.5 text-foreground">{part}</mark> : part)}</>;
}

function Content({ part }: { part: HelpPart }) {
  // Only committed content generated from our trusted PDF source is rendered here.
  // Search/user input is never interpolated into HTML.
  return <div className="help-guide" dangerouslySetInnerHTML={{ __html: part.html }} />;
}

export function HelpPage() {
  const [query, setQuery] = useState("");
  const [activeId, setActiveId] = useState("overview");
  const content = useRef<HTMLDivElement>(null);
  const results = useMemo(() => searchGuide(chapters, query), [query]);
  const searching = query.trim().length > 0;
  const visibleChapters = searching ? results.map((result) => result.chapter) : chapters;
  const selected = chapters.find((chapter) => chapter.id === activeId) ?? chapters[0];
  const sectionCount = results.reduce((sum, result) => sum + result.parts.length, 0);
  const choose = (id: string) => { setActiveId(id); setQuery(""); content.current?.scrollIntoView({ behavior: "smooth", block: "start" }); };
  return <div className="space-y-6">
    <header className="rounded-xl border bg-gradient-to-br from-primary/10 via-card to-card p-6 sm:p-8">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div><div className="mb-2 flex items-center gap-2 text-sm font-medium text-primary"><BookOpen className="size-4" aria-hidden="true" />Project guide</div><h1 className="text-3xl font-semibold tracking-tight">Help &amp; documentation</h1><p className="mt-3 max-w-2xl text-muted-foreground">Learn how to provision clusters, manage workloads, troubleshoot issues and plan for high availability. Browse a topic or search the guide for a specific section.</p></div>
        <Button variant="outline" asChild><a href="/help/kube-platfrom.pdf" download="kube-platfrom.pdf"><Download aria-hidden="true" />Download PDF</a></Button>
      </div>
      <p className="mt-5 text-xs text-muted-foreground">Guide snapshot: {guide.snapshot} · {chapters.length} topics · Based on the project PDF. Implemented features, lab validation and proposed HA designs are distinguished in the guide.</p>
    </header>
    <div className="space-y-2">
      <label htmlFor="help-search" className="text-sm font-medium">Search help</label>
      <div className="relative"><Search className="pointer-events-none absolute left-3 top-3 size-4 text-muted-foreground" aria-hidden="true" /><Input id="help-search" type="search" maxLength={200} placeholder="Try Helm, namespaces, backup recovery or HA…" value={query} onChange={(event) => setQuery(event.target.value)} className="h-10 pl-10 pr-12" />{query && <Button variant="ghost" size="icon" className="absolute right-1 top-1 size-8" aria-label="Clear help search" onClick={() => setQuery("")}><X className="size-4" aria-hidden="true" /></Button>}</div>
      <p className="text-sm text-muted-foreground" role="status" aria-live="polite">{searching ? `${sectionCount} matching ${sectionCount === 1 ? "section" : "sections"} in ${results.length} ${results.length === 1 ? "topic" : "topics"}` : "Browse all topics, or search titles and section contents."}</p>
    </div>
    <div className="grid items-start gap-6 lg:grid-cols-[250px_minmax(0,1fr)]">
      <nav aria-label="Help topics" className="rounded-xl border bg-card p-3 lg:sticky lg:top-20 lg:max-h-[calc(100vh-7rem)] lg:overflow-y-auto">
        <h2 className="px-2 pb-3 pt-1 text-xs font-semibold uppercase tracking-wider text-muted-foreground">{searching ? "Matching topics" : "Browse topics"}</h2>
        <div className="grid gap-1 sm:grid-cols-2 lg:grid-cols-1">{visibleChapters.map((chapter) => <button key={chapter.id} type="button" onClick={() => choose(chapter.id)} aria-current={!searching && chapter.id === activeId ? "page" : undefined} className={`flex items-center justify-between gap-2 rounded-lg px-3 py-2.5 text-left text-sm transition-colors hover:bg-muted focus-visible:outline-2 focus-visible:outline-primary ${!searching && chapter.id === activeId ? "bg-primary/10 font-medium text-primary" : "text-muted-foreground"}`}><span>{chapter.title}</span><ChevronRight className="size-3.5 shrink-0" aria-hidden="true" /></button>)}</div>
        {searching && !results.length && <p className="px-2 py-3 text-sm text-muted-foreground">No topics match this search.</p>}
      </nav>
      <div ref={content} className="min-w-0 scroll-mt-20">
        {searching ? <div className="space-y-5" aria-label="Help search results">
          {!results.length && <div className="rounded-xl border border-dashed p-8 text-center"><Search className="mx-auto mb-3 size-6 text-muted-foreground" aria-hidden="true" /><h2 className="text-lg font-semibold">No matching sections</h2><p className="mt-2 text-sm text-muted-foreground">Try fewer words or a topic such as SSH, Helm, logs, recovery or HA.</p><Button variant="outline" className="mt-4" onClick={() => setQuery("")}>Browse all help topics</Button></div>}
          {results.map(({ chapter, parts }, index) => <article key={chapter.id} className="rounded-xl border bg-card p-5 sm:p-6"><header className="mb-4 flex flex-wrap items-start justify-between gap-3"><div><h2 className="text-xl font-semibold"><Highlight text={chapter.title} query={query} /></h2><p className="mt-1 text-sm text-muted-foreground">{parts.length} matching {parts.length === 1 ? "section" : "sections"}</p></div><Button variant="outline" size="sm" onClick={() => choose(chapter.id)}>Read full topic</Button></header>
            <div className="space-y-4">{parts.map((part, partIndex) => <section key={part.id} className="rounded-lg border p-4"><h3 className="font-semibold"><Highlight text={part.title} query={query} /></h3><p className="mt-2 text-sm leading-6 text-muted-foreground"><Highlight text={searchExcerpt(part.text, query)} query={query} /></p><details key={`${query}-${part.id}`} open={index === 0 && partIndex === 0} className="mt-3"><summary className="cursor-pointer text-sm font-medium text-primary">Read matching section</summary><div className="mt-4"><Content part={part} /></div></details></section>)}</div>
          </article>)}
        </div> : <article className="rounded-xl border bg-card p-5 sm:p-8" aria-label={selected.title}><header className="mb-6 border-b pb-5"><h2 className="text-2xl font-semibold tracking-tight">{selected.title}</h2><p className="mt-2 text-muted-foreground">{selected.subtitle}</p></header><div className="space-y-8">{selected.parts.map((part) => <section key={part.id} id={part.id} className="scroll-mt-20">{part.title !== "Overview" && <h3 className="mb-3 text-lg font-semibold">{part.title}</h3>}<Content part={part} /></section>)}</div></article>}
      </div>
    </div>
  </div>;
}

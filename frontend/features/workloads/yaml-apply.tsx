"use client";

import { CheckCircle2, ChevronRight, Download, FileUp, FlaskConical, Rocket, XCircle } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { applyIntent, currentReview, containsSecret } from "./review-state";
import { StatusPill } from "@/components/common/status";
import { YamlEditor, yamlProblems } from "@/components/common/yaml-editor";
import { useCan } from "@/components/providers/auth";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError } from "@/lib/api/client";
import { useApply, type ApplyResponse, type PlanResult, type ExpectedTarget } from "@/lib/api/workloads";
import { cn } from "@/lib/utils";

function DiffView({ diff }: { diff: string }) {
  if (!diff) return <p className="p-3 text-xs text-muted-foreground">No changes.</p>;
  return (
    <pre className="max-h-96 overflow-auto bg-black/40 p-3 font-mono text-xs leading-relaxed">
      {diff.split("\n").map((line, i) => (
        <div
          key={i}
          className={cn(
            line.startsWith("+") && !line.startsWith("+++") && "bg-emerald-500/10 text-emerald-300",
            line.startsWith("-") && !line.startsWith("---") && "bg-red-500/10 text-red-300",
            line.startsWith("@@") && "text-sky-400",
            (line.startsWith("+++") || line.startsWith("---")) && "text-muted-foreground",
          )}
        >
          {line || " "}
        </div>
      ))}
    </pre>
  );
}

const ACTION_TONE = { create: "info", update: "warning", unchanged: "neutral", error: "danger", skipped: "neutral" } as const;

function ResultRow({ result }: { result: PlanResult }) {
  const [open, setOpen] = useState(result.action === "update" || result.action === "error");
  return (
    <Collapsible open={open} onOpenChange={setOpen} className="border-b border-border/60 last:border-0">
      <CollapsibleTrigger className="group flex w-full items-center gap-3 px-3 py-2 text-left text-sm hover:bg-muted/30">
        <ChevronRight className="size-4 transition-transform group-data-[state=open]:rotate-90" />
        <StatusPill tone={ACTION_TONE[result.action]}>{result.applied ? `${result.action}d` : result.action}</StatusPill>
        <span className="font-medium">{result.kind}</span>
        <span className="font-mono text-xs text-muted-foreground">{result.namespace ? `${result.namespace}/` : ""}{result.name}</span>
        {result.applied && <CheckCircle2 className="ml-auto size-4 text-emerald-400" />}
      </CollapsibleTrigger>
      <CollapsibleContent>
        {result.note && <p className="px-3 pb-2 text-xs text-amber-300">{result.note}</p>}
        {result.error ? (
          <div className="space-y-1 px-3 pb-3 text-xs">
            <p className="text-red-300">{result.error}</p>
            {result.causes?.map((c, i) => (
              <p key={i} className="font-mono text-red-200/80">{c.field}: {c.message}</p>
            ))}
          </div>
        ) : (
          <DiffView diff={result.diff ?? ""} />
        )}
      </CollapsibleContent>
    </Collapsible>
  );
}

export function PlanResults({ response }: { response: ApplyResponse }) {
  const counts = response.results.reduce<Record<string, number>>((acc, r) => ({ ...acc, [r.action]: (acc[r.action] ?? 0) + 1 }), {});
  return (
    <div className="space-y-2">
      <p className="flex items-center gap-2 text-sm">
        {response.ok ? <CheckCircle2 className="size-4 text-emerald-400" /> : <XCircle className="size-4 text-red-400" />}
        {response.dry_run ? "Server dry run" : "Execution results"}:{" "}
        {Object.entries(counts).map(([action, n]) => `${n} ${action}`).join(", ")}
      </p>
      <div className="rounded-md border border-border">{response.results.map((r, i) => <ResultRow key={i} result={r} />)}</div>
    </div>
  );
}

/**
 * Edit → server dry run (diff + validation) → apply. Apply is only enabled after a
 * unexpired server-bound review of the exact text, namespace, options and target.
 */
export function YamlApplyPanel({
  clusterId,
  initial,
  defaultNamespace = "default",
  allowNamespace = true,
  allowFiles = true,
  height,
  onApplied,
  expectedTarget,
  editMode = "apply",
}: {
  clusterId: string;
  expectedTarget?: ExpectedTarget;
  /** "replace": a guarded full replace of one existing ConfigMap/Secret at its reviewed version (no ownership override). */
  editMode?: "apply" | "replace";
  initial: string;
  defaultNamespace?: string;
  allowNamespace?: boolean;
  allowFiles?: boolean;
  height?: string;
  onApplied?: (response: ApplyResponse) => void;
}) {
  const canWrite = useCan("clusters.write");
  const [text, setText] = useState(initial);
  const [namespace, setNamespace] = useState(defaultNamespace);
  const [planned, setPlanned] = useState<{ intent: string; response: ApplyResponse } | null>(null);
  const [applied, setApplied] = useState<ApplyResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [force, setForce] = useState(false);
  const [forceConfirmation, setForceConfirmation] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [now, setNow] = useState(0);
  useEffect(() => { const tick = () => setNow(Date.now()); tick(); const timer = setInterval(tick, 1000); return () => clearInterval(timer); }, []);
  const apply = useApply(clusterId);
  const syntax = useMemo(() => yamlProblems(text).filter((p) => p.severity === "error"), [text]);
  const intent = applyIntent(clusterId, text, namespace, force, expectedTarget, editMode);
  const planIsCurrent = currentReview(planned, intent, now) && (!force || forceConfirmation === "TAKE OWNERSHIP");
  const sensitive = useMemo(() => containsSecret(text), [text]);

  const run = (dryRun: boolean) => {
    if (!canWrite) return;
    if (!dryRun && !planIsCurrent) { setError("The review changed or expired. Run a fresh dry run."); setConfirming(false); return; }
    const submittedIntent = intent;
    setConfirming(false);
    setError(null);
    apply.mutate(
      { manifest: text, namespace, dry_run: dryRun, review_id: dryRun ? undefined : planned?.response.review_id, confirm: dryRun ? undefined : "APPLY", force_conflicts: force, force_confirmation: forceConfirmation, expected_target: expectedTarget, ...(editMode === "replace" ? { edit_mode: "replace" as const } : {}) },
      {
        onSuccess: (response) => {
          if (dryRun) {
            setPlanned({ intent: submittedIntent, response });
            setApplied(null);
          } else {
            setApplied(response);
            setPlanned(null);
            if (response.ok) toast.success("Applied to the cluster");
            else toast.error("Apply stopped at the first error");
            onApplied?.(response);
          }
        },
        onError: (e) => { setPlanned(null); setError(e instanceof ApiError ? `${e.message}${Array.isArray(e.details.fields) && e.details.fields.length ? ` Fields: ${e.details.fields.join(", ")}` : ""}` : "The request failed. Inspect current state before retrying."); },
        onSettled: () => apply.reset(),
      },
    );
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        {canWrite && allowNamespace && (
          <div className="space-y-1">
            <Label htmlFor="apply-ns" className="text-xs text-muted-foreground">Default namespace</Label>
            <Input id="apply-ns" value={namespace} onChange={(e) => setNamespace(e.target.value)} className="h-8 w-44 font-mono" />
          </div>
        )}
        {canWrite && allowFiles && (
          <>
            <label className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-md border border-border px-2.5 text-sm hover:bg-muted/40">
              <FileUp className="size-4" /> Import file
              <input
                type="file"
                accept=".yaml,.yml,.json"
                className="sr-only"
                onChange={async (e) => {
                  const file = e.target.files?.[0];
                  if (file && file.size > 2 * 1024 * 1024) { setError("Manifest files must be at most 2 MiB."); return; }
                  if (file) setText(await file.text());
                }}
              />
            </label>
            <Button
              variant="outline"
              size="sm"
              disabled={sensitive}
              title={sensitive ? "Secret manifests are not exported here" : "Export the YAML you entered"}
              onClick={() => {
                const url = URL.createObjectURL(new Blob([text], { type: "application/yaml" }));
                const a = Object.assign(document.createElement("a"), { href: url, download: "manifest.yaml" });
                a.click();
                URL.revokeObjectURL(url);
              }}
            >
              <Download /> Export
            </Button>
          </>
        )}
        {canWrite && <div className="ml-auto flex gap-2">
          <Button variant="outline" size="sm" disabled={syntax.length > 0 || !text.trim() || apply.isPending || (force && forceConfirmation !== "TAKE OWNERSHIP")} onClick={() => run(true)}>
            <FlaskConical /> {apply.isPending && !planIsCurrent ? "Checking…" : "Dry run & diff"}
          </Button>
          <Button size="sm" disabled={!planIsCurrent || apply.isPending} onClick={() => setConfirming(true)} title={planIsCurrent ? "" : "Run a successful dry run of this exact YAML first"}>
            <Rocket /> {apply.isPending && planIsCurrent ? "Applying…" : "Apply"}
          </Button>
        </div>}
      </div>
      {canWrite && editMode === "replace" && <p className="text-xs text-muted-foreground">This edit replaces the whole object at the version you reviewed: keys you removed are deleted whichever tool created them, and the apply is refused if anyone changed the object in the meantime.</p>}
      {canWrite && editMode !== "replace" && <div className="space-y-2 rounded-md border p-3 text-sm">
        <label className="flex items-center gap-2"><input type="checkbox" checked={force} onChange={(e) => { setForce(e.target.checked); setForceConfirmation(""); }} /> Explicitly take conflicting field ownership</label>
        <p className="text-xs text-muted-foreground">Ownership conflicts are rejected by default. Taking ownership can override another manager; review the field paths and your YAML carefully.</p>
        {force && <Input aria-label="Field ownership confirmation" value={forceConfirmation} onChange={(e) => setForceConfirmation(e.target.value)} placeholder="Type TAKE OWNERSHIP" autoComplete="off" />}
      </div>}
      <YamlEditor value={text} onChange={setText} readOnly={!canWrite} height={height} />
      {syntax.length > 0 && (
        <p className="text-xs text-red-300">YAML syntax: {syntax[0].message} {syntax.length > 1 ? `(+${syntax.length - 1} more)` : ""}</p>
      )}
      {error && <p role="alert" className="rounded border border-red-500/30 bg-red-500/5 p-2 text-sm text-red-300">{error}</p>}
      {planned && !planIsCurrent && <p role="status" className="text-xs text-amber-300">The manifest, namespace, options or target changed, or the review expired. Run a fresh dry run.</p>}
      {planned?.response.expires_at && <p className="text-xs text-muted-foreground">Review expires {new Date(planned.response.expires_at).toLocaleTimeString()}. Kubernetes UID/version and admission are checked again before execution.</p>}
      {planned && <PlanResults response={planned.response} />}
      {applied && <PlanResults response={applied} />}
      <ConfirmDialog open={confirming && planIsCurrent} onOpenChange={setConfirming} destructive={false} title="Apply reviewed YAML?" description={<p>Execute the exact server-reviewed manifest in this cluster. {force && "You explicitly requested field-ownership takeover. "}Objects are applied sequentially; an error stops later objects and does not roll back prior changes.</p>} confirmText="APPLY" confirmLabel="Apply reviewed changes" pending={apply.isPending} onConfirm={() => run(false)} />
    </div>
  );
}

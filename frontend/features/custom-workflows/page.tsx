"use client";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { PageHeader, ErrorState, EmptyState } from "@/components/common/page";
import { SearchableChoice } from "@/components/common/searchable-choice";
import { YamlEditor } from "@/components/common/yaml-editor";
import { useCan } from "@/components/providers/auth";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ClusterScope } from "@/features/kubernetes/shared";
import { api } from "@/lib/api/client";
import { defaultInputs, reviewInputs, type DraftInputs, type InputSchema } from "./inputs";
import { JobRunSource, JOB_TEMPLATE } from "./job-run";
import { ImageUpdateTarget, IMAGE_TEMPLATE } from "./image-update";
import { RolloutUndoHistory, UNDO_TEMPLATE } from "./rollout-undo";
import { WorkflowSchedule } from "./schedule";
import { RunInputs } from "./run-inputs";
import { BRANCH_TEMPLATE, conditionText, executionLabel, type Condition, type Execution } from "./branches";

type Workflow = { id: string; name: string; generation: number; step_count: number };
type Review = { branching?: boolean; possible_paths?: number; input_names?: string[]; id: string; name: string; expires_at: string; steps: { step_id?: string; when?: Condition | null; branch_preview?: "will_run" | "will_skip" | "runtime"; position: number; action: string; kind: string; namespace: string; name: string; replicas?: number; revision?: number | null; container?: string | null; image?: string | null; image_changes?: { container: string; before_image: string | null; after_image: string }[]; job_runs?: { job_name: string; namespace: string }[]; timeout_seconds: number }[] };
type History = { summary?: { scheduled?: boolean; steps?: { job_runs?: { job_name: string; namespace: string }[] }[] }; id: string; created_at: string; operation_id?: string | null; execution?: Execution | null };
const TEMPLATE = `steps:
  - action: cluster.check
# Other supported actions:
# - action: resource.scale
#   kind: Deployment
#   namespace: default
#   name: my-app
#   replicas: 2
# - action: resource.restart
#   kind: Deployment
#   namespace: default
#   name: my-app
# - action: resource.wait
#   kind: Deployment
#   namespace: default
#   name: my-app
#   timeout_seconds: 120
`;

const VARIABLE_TEMPLATE = `variables:
  namespace:
    type: string
    default: default
    min_length: 1
    max_length: 63
  target:
    type: string
    label: Deployment name
    required: true
    min_length: 1
  replicas:
    type: integer
    default: 1
    minimum: 0
    maximum: 10
steps:
  - action: cluster.check
  - action: resource.scale
    kind: Deployment
    namespace: "\${{ inputs.namespace }}"
    name: "\${{ inputs.target }}"
    replicas: "\${{ inputs.replicas }}"
  - action: resource.wait
    kind: Deployment
    namespace: "\${{ inputs.namespace }}"
    name: "\${{ inputs.target }}"
    timeout_seconds: 120
`;

function Editor({ base, row, initial, close, done }: { base: string; row?: Workflow; initial: string; close: () => void; done: (row: Workflow) => void }) {
  const [name, setName] = useState(row?.name ?? ""); const [text, setText] = useState(initial); const [busy, setBusy] = useState(false); const [error, setError] = useState<unknown>(null);
  const epoch = useRef(0); useEffect(() => () => { epoch.current += 1; }, []);
  const save = async () => { const request = epoch.current; setBusy(true); setError(null); try { const data = { name, document: text, generation: row?.generation }; const value = row ? await api.put<Workflow>(base + "/" + row.id, data) : await api.post<Workflow>(base, data); if (request === epoch.current) done(value); } catch (e) { if (request === epoch.current) setError(e); } finally { if (request === epoch.current) setBusy(false); } };
  return <section className="space-y-3 rounded border p-4"><h2 className="font-semibold">{row ? "Edit workflow" : "Create workflow"}</h2><Input aria-label="Workflow name" value={name} disabled={busy} onChange={(e) => setName(e.target.value)} placeholder="Workflow name" />{!row && <div className="flex flex-wrap gap-2"><Button variant="outline" disabled={busy} onClick={() => setText(VARIABLE_TEMPLATE)}>Use variable example</Button><Button variant="outline" disabled={busy} onClick={() => setText(BRANCH_TEMPLATE)}>Use branch example</Button><Button variant="outline" disabled={busy} onClick={() => setText(UNDO_TEMPLATE)}>Use rollout undo example</Button><Button variant="outline" disabled={busy} onClick={() => setText(IMAGE_TEMPLATE)}>Use image update example</Button><Button variant="outline" disabled={busy} onClick={() => setText(JOB_TEMPLATE)}>Use Job run example</Button></div>}<div aria-label="Workflow YAML editor"><YamlEditor value={text} readOnly={busy} onChange={setText} height="360px" /></div><p className="text-sm text-muted-foreground">Up to 20 ordered steps. Scale supports Deployments and StatefulSets; restart supports Deployments; readiness waits support Pods, Jobs, Deployments, StatefulSets and DaemonSets. Deployment rollout undo selects an explicit retained previous revision and verifies readiness. Image updates change one named regular Deployment container and verify readiness. Job runs use an existing CronJob template and wait for completion. Declare up to 32 typed non-secret variables; use <code>{"${{ inputs.name }}"}</code> in namespace, name, replica count, rollback revision, container, image or timeout. Optional step IDs and when conditions can branch on frozen inputs or earlier results. Cycles and failure fallbacks are not supported. Changing a workflow revokes pending reviews and stops further actions in active runs.</p><div className="flex gap-2"><Button disabled={busy || !name || text.length > 131072} onClick={() => void save()}>Save workflow</Button><Button variant="ghost" disabled={busy} onClick={close}>Close workflow editor</Button></div>{error !== null && <ErrorState error={error} />}</section>;
}

function WorkflowDetail({ base, row, changed }: { base: string; row: Workflow; changed: (row?: Workflow) => void }) {
  const manage = useCan("organization.manage"); const write = useCan("clusters.write"); const canReveal = useCan("secrets.reveal");
  const [raw, setRaw] = useState<string | null>(null); const [editing, setEditing] = useState(false); const [review, setReview] = useState<Review | null>(null); const [operation, setOperation] = useState<string | null>(null); const [confirm, setConfirm] = useState<"run" | "forget" | null>(null); const [busy, setBusy] = useState(false); const [error, setError] = useState<unknown>(null);
  const epoch = useRef(0); useEffect(() => () => { epoch.current += 1; }, []);
  const [schema, setSchema] = useState<InputSchema | null>(null);
  const [draft, setDraft] = useState<DraftInputs>({});
  const [inputError, setInputError] = useState<unknown>(null);
  const [inputEpoch, setInputEpoch] = useState(0);
  useEffect(() => {
    if (!write) return;
    let active = true;
    void api.post<InputSchema>(base + "/" + row.id + "/inputs").then((result) => {
      if (!active) return;
      if (result.generation !== row.generation) { setInputError(new Error("Workflow changed. Refresh workflows and select it again.")); return; }
      setSchema(result); setDraft(defaultInputs(result));
    }).catch((e) => { if (active) setInputError(e); });
    return () => { active = false; };
  }, [base, row.id, row.generation, write, inputEpoch]);
  const updateInputs = (values: DraftInputs) => { setDraft(values); setReview(null); setConfirm(null); setError(null); };
  const history = useQuery({ queryKey: ["custom-workflow-history", row.id], queryFn: () => api.get<History[]>(base + "/" + row.id + "/history"), refetchInterval: 5000 });
  const act = async (action: "reveal" | "review" | "run" | "forget") => { const request = epoch.current; setBusy(true); setError(null); try {
    const path = base + "/" + row.id + "/" + action;
    if (action === "reveal") { const value = await api.post<{ yaml: string }>(path); if (request === epoch.current) setRaw(value.yaml); }
    if (action === "review") { setReview(null); setConfirm(null); if (!schema) throw new Error("Load current workflow inputs before reviewing."); const value = await api.post<Review>(path, { generation: schema.generation, inputs: reviewInputs(schema, draft) }); if (request === epoch.current) setReview(value); }
    if (action === "run") { const value = await api.post<{ id: string }>(path, { review_id: review?.id, confirm: row.name }); if (request === epoch.current) { setOperation(value.id); setReview(null); setConfirm(null); void history.refetch(); } }
    if (action === "forget") { await api.post(path, { confirm: row.name }); if (request === epoch.current) changed(); }
  } catch (e) { if (request === epoch.current) setError(e); } finally { if (request === epoch.current) setBusy(false); } };
  return <section className="space-y-3 rounded border p-4"><h2 className="font-semibold">Workflow: {row.name}</h2><p className="text-sm">Generation {row.generation} · {row.step_count} steps. Manual runs require a fresh target review and confirmation; administrators can approve recurring schedules.</p>
    <div className="flex flex-wrap gap-2">{canReveal && !raw && <Button variant="outline" disabled={busy} onClick={() => void act("reveal")}>Reveal workflow YAML</Button>}{canReveal && raw && <Button variant="outline" onClick={() => { setRaw(null); setEditing(false); }}>Hide workflow YAML</Button>}{manage && canReveal && raw && <Button variant="outline" onClick={() => setEditing(true)}>Edit workflow</Button>}{write && <Button disabled={busy || !schema} onClick={() => void act("review")}>Review workflow run</Button>}{manage && <Button variant="outline" disabled={busy} onClick={() => setConfirm("forget")}>Delete workflow</Button>}</div>
    {write && !schema && inputError === null && <p className="text-sm">Loading run inputs…</p>}{inputError !== null && <ErrorState error={inputError} onRetry={() => { setInputError(null); setSchema(null); setReview(null); setConfirm(null); setInputEpoch((v) => v + 1); }} />}
    {write && schema && <RunInputs schema={schema} draft={draft} disabled={busy} change={updateInputs} />}
    {write && schema?.actions?.includes("resource.rollout_undo") && schema.variables.namespace?.type === "string" && schema.variables.target?.type === "string" && schema.variables.revision?.type === "integer" && <RolloutUndoHistory base={base} draft={draft} disabled={busy} change={updateInputs} />}
    {write && schema?.actions?.includes("resource.set_image") && schema.variables.namespace?.type === "string" && schema.variables.target?.type === "string" && schema.variables.container?.type === "string" && schema.variables.image?.type === "string" && <ImageUpdateTarget base={base} draft={draft} disabled={busy} change={updateInputs} />}
    {write && schema?.actions?.includes("resource.run_job") && schema.variables.namespace?.type === "string" && schema.variables.target?.type === "string" && <JobRunSource base={base} draft={draft} disabled={busy} change={updateInputs} />}
    {raw && canReveal && !editing && <YamlEditor value={raw} readOnly height="300px" />}{editing && manage && canReveal && raw && <Editor base={base} row={row} initial={raw} close={() => setEditing(false)} done={changed} />}
    {review && <div className="space-y-2 rounded border p-3"><h3 className="font-medium">Reviewed workflow run</h3><p className="text-xs">Expires {new Date(review.expires_at).toLocaleTimeString()}. Inputs are frozen in this review. Targets are bound by UID and mutation content; controller status remains separate.</p>{review.branching && <p className="text-sm">Reviewed {review.possible_paths} possible execution {review.possible_paths === 1 ? "path" : "paths"}. Runtime conditions may select any reviewed action. False conditions skip the action; a failed action stops the run.</p>}<ol className="list-decimal space-y-2 pl-5 text-sm">{review.steps.map((step) => <li key={step.position}>{step.step_id ? `${step.step_id} · ` : ""}{step.action}{step.action !== "cluster.check" ? ` · ${step.kind} ${step.namespace}/${step.name}` : ""}{step.action === "resource.scale" ? ` → ${step.replicas} replicas` : ""}{step.action === "resource.rollout_undo" ? ` → restore revision ${step.revision}; verify readiness within ${step.timeout_seconds}s` : ""}{step.action === "resource.set_image" && <div className="space-y-1 pl-2"><p>Container {step.container} → {step.image}; verify readiness within {step.timeout_seconds}s</p>{step.image_changes?.map((change, index) => <p key={index} className="break-all text-xs">{change.before_image ?? "Current reference withheld"} → {change.after_image}{change.before_image === change.after_image ? " · Already matches; verify readiness" : ""}</p>)}</div>}{step.action === "resource.run_job" && <div className="space-y-1 pl-2 text-xs"><p>Wait up to {step.timeout_seconds}s for the Job to complete.</p>{step.job_runs?.map((job) => <p key={job.job_name} className="break-all">New Job: {job.namespace}/{job.job_name}</p>)}</div>}{step.branch_preview && <span className="ml-2 rounded bg-muted px-2 py-0.5 text-xs">{step.branch_preview === "will_run" ? "Will run" : step.branch_preview === "will_skip" ? "Will skip" : "Decided at runtime"}</span>}{step.when && <p className="break-words text-xs text-muted-foreground">When {conditionText(step.when)}</p>}</li>)}</ol><Button disabled={busy} onClick={() => setConfirm("run")}>Confirm workflow run</Button></div>}
    {operation && <p role="status" className="text-sm">Workflow queued. <Link className="underline" href={`/operations/${operation}`}>View run progress</Link></p>}{error !== null && <ErrorState error={error} />}
    <WorkflowSchedule path={base + "/" + row.id + "/schedule"} name={row.name} reviewId={review?.id ?? null} consumed={() => { setReview(null); setConfirm(null); void history.refetch(); }} />
    <h3 className="font-medium">Run history</h3>{history.isError && <ErrorState error={history.error} />}{history.data?.map((item) => <div key={item.id} className="space-y-2 border-t pt-2 text-sm"><p>{new Date(item.created_at).toLocaleString()} · {item.summary?.scheduled ? "Scheduled run · " : ""}{item.operation_id ? <Link className="underline" href={`/operations/${item.operation_id}`}>View workflow operation</Link> : "Reviewed; not submitted"}</p>{item.summary?.steps?.flatMap((step) => step.job_runs ?? []).map((job) => <p key={job.job_name} className="break-all text-xs">Planned Job: {job.namespace}/{job.job_name} · <Link className="underline" href="/workloads/jobs">Inspect Jobs</Link></p>)}{item.execution && <ol aria-label="Branch execution" className="space-y-1 pl-3">{item.execution.steps.map((step) => <li key={step.position}><span className="font-medium">{step.id}</span> · {executionLabel(step.state, item.execution?.operation_status ?? null)}{step.result && Object.keys(step.result).some((k) => k !== "status") && <span className="text-xs text-muted-foreground"> · {Object.entries(step.result).filter(([k]) => k !== "status").map(([k, v]) => `${k}: ${v}`).join(" · ")}</span>}</li>)}</ol>}</div>)}
    <ConfirmDialog key={`${confirm}:${review?.id}`} open={confirm !== null} onOpenChange={(open) => { if (!open) setConfirm(null); }} title={confirm === "forget" ? "Delete workflow" : "Run reviewed workflow"} description={confirm === "forget" ? "Remove this reusable definition and revoke further actions in active runs. Changes already accepted by Kubernetes remain." : "Execute the reviewed actions and conditional paths. Job runs execute the existing CronJob template, including its commands and service account. Retry never creates a second Job for the same step; cancellation retains accepted Jobs. Image updates change only the reviewed container image and wait for readiness. Deployment rollback restores only the reviewed historical pod template and waits for readiness. Branch decisions are recorded before work and retained on retry. Runs expose progress, cancellation and retry through Operations. Completed actions remain if a later step fails or is cancelled; there is no automatic rollback."} confirmText={row.name} confirmLabel={confirm === "forget" ? "Delete workflow definition" : "Execute workflow"} pending={busy} onConfirm={() => void act(confirm === "forget" ? "forget" : "run")} />
  </section>;
}

function ClusterWorkflows({ id }: { id: string }) {
  const client = useQueryClient(); const manage = useCan("organization.manage"); const canReveal = useCan("secrets.reveal"); const write = useCan("clusters.write"); const [selected, setSelected] = useState(""); const [creating, setCreating] = useState(false); const base = `/clusters/${id}/custom-workflows`;
  const list = useQuery({ queryKey: ["custom-workflows", id], queryFn: () => api.get<Workflow[]>(base) }); const row = list.data?.find((r) => r.id === selected);
  const changed = (value?: Workflow) => { setCreating(false); setSelected(value?.id ?? ""); void client.invalidateQueries({ queryKey: ["custom-workflows", id] }); };
  return <div className="space-y-4"><div className="flex flex-wrap items-end gap-3"><SearchableChoice label="Custom workflow" value={selected} options={list.data?.map((r) => ({ value: r.id, label: r.name })) ?? []} change={(value) => { setSelected(value); setCreating(false); }} /><Button variant="outline" onClick={() => list.refetch()}>Refresh workflows</Button>{manage && <Button onClick={() => { setCreating(true); setSelected(""); }}>Create workflow</Button>}</div>{list.isPending && <p>Loading workflows…</p>}{list.isError && <ErrorState error={list.error} />}{list.data?.length === 0 && !creating && <EmptyState title="No custom workflows" description="Administrators can create reusable Kubernetes action sequences." />}{creating && manage && <Editor base={base} initial={TEMPLATE} close={() => setCreating(false)} done={changed} />}{row && <WorkflowDetail key={`${row.id}:${row.generation}:${manage}:${canReveal}:${write}`} base={base} row={row} changed={changed} />}</div>;
}

export function CustomWorkflowsPage() { return <div className="space-y-5"><PageHeader eyebrow="Operations" title="Custom workflows" description="Review and run reusable Kubernetes action sequences with progress, cancellation and checkpoints." /><ClusterScope>{(id) => <ClusterWorkflows key={id} id={id} />}</ClusterScope></div>; }

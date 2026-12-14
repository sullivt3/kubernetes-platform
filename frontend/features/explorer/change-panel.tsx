"use client";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { ErrorState } from "@/components/common/page";
import { SearchableChoice } from "@/components/common/searchable-choice";
import { YamlEditor } from "@/components/common/yaml-editor";
import { useCan } from "@/components/providers/auth";
import { Button } from "@/components/ui/button";
import { useHealthClock } from "@/features/clusters/health-clock";
import { api, ApiError } from "@/lib/api/client";
import { explorerBase, type ExplorerAction, type ExplorerDescriptor, type ExplorerResult, type ExplorerReview, type ExplorerReveal, type ExplorerRow, type ExplorerSchema } from "@/lib/api/explorer";
import { IssueSummary, SchemaForm } from "./schema-form";
import {
  UNSUPPORTED_LABELS, documentToYaml, newDocument, setAt, undescribedFields, unsupportedValues, validate, yamlToDocument,
  type Json, type JsonObject, type Path, type Schema,
} from "./schema-model";

const TEXT_LIMIT = 2_000_000; // the server's manifest/patch ceiling (2 MiB / 2,000,000 characters)
const ACTION_LABELS: Record<ExplorerAction, string> = { create: "create", update: "edit (replace)", merge_patch: "merge patch", delete: "delete" };

function useSchema(clusterId: string, d: ExplorerDescriptor, enabled: boolean) {
  return useQuery({
    queryKey: ["clusters", clusterId, "explorer", "schema", d.group, d.version, d.resource],
    queryFn: () => api.post<ExplorerSchema>(`${explorerBase(clusterId)}/schema`, { group: d.group, version: d.version, resource: d.resource }),
    enabled,
    retry: false,
    staleTime: 5 * 60_000,
  });
}

/**
 * Generated form with an explicit, reviewed YAML fallback. The YAML text is the value sent for
 * review; the form edits a parsed copy and writes YAML back. Switching to the form is refused
 * (with the reason) whenever conversion could change the manifest's meaning.
 */
export function ManifestEditor({ clusterId, descriptor, text, setText, locked, onInvalidChange }: { clusterId: string; descriptor: ExplorerDescriptor; text: string; setText: (text: string) => void; locked: Path[]; onInvalidChange: (invalid: boolean) => void }) {
  const canReveal = useCan("secrets.reveal");
  const [requested, setRequested] = useState(false);
  const [mode, setMode] = useState<"yaml" | "form">("yaml");
  const [doc, setDoc] = useState<JsonObject | null>(null);
  const [notes, setNotes] = useState<string[]>([]);
  const [refusal, setRefusal] = useState("");
  const [formKey, setFormKey] = useState(0);
  const schema = useSchema(clusterId, descriptor, requested && canReveal);
  const available = schema.data?.status === "available" && schema.data.schema ? (schema.data.schema as Schema) : null;
  const formActive = mode === "form" && available !== null && doc !== null;
  const toForm = () => {
    setRequested(true);
    const converted = yamlToDocument(text);
    if (!converted.ok) { setRefusal(converted.reason); return; }
    setRefusal(""); setDoc(converted.doc); setNotes(converted.notes); setFormKey((k) => k + 1); setMode("form");
  };
  const toYaml = () => { setMode("yaml"); onInvalidChange(false); };
  const change = (next: Json) => { setDoc(next as JsonObject); setText(documentToYaml(next)); };
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Editor mode">
        <Button type="button" size="sm" variant={formActive ? "default" : "outline"} disabled={!canReveal || schema.isFetching} onClick={toForm}>Generated form</Button>
        <Button type="button" size="sm" variant={formActive ? "outline" : "default"} onClick={toYaml}>Reviewed YAML</Button>
        {!canReveal && <span className="text-xs text-muted-foreground">Generated forms need the audited schema reveal (secrets.reveal); edit the YAML instead.</span>}
        {canReveal && !requested && <span className="text-xs text-muted-foreground">Opening the form reads the type&apos;s schema through an audited reveal.</span>}
      </div>
      {schema.isFetching && <p className="text-sm text-muted-foreground">Reading the schema…</p>}
      {schema.isError && <ErrorState title="Schema could not be read" error={schema.error} onRetry={() => schema.refetch()} />}
      {schema.data && <SchemaStatus schema={schema.data} />}
      {refusal && <p role="alert" className="text-sm text-amber-300">Staying in YAML: {refusal}</p>}
      {formActive ? (
        <div className="space-y-3">
          {notes.map((note) => <p key={note} className="text-xs text-amber-300">{note}</p>)}
          <FormCoverage schema={available} doc={doc} />
          <div className="max-h-[560px] overflow-auto rounded border p-3">
            <SchemaForm key={formKey} schema={available} doc={doc} onChange={change} locked={locked} onInvalidChange={onInvalidChange} />
          </div>
        </div>
      ) : (
        <div aria-label="Manifest YAML editor"><YamlEditor value={text} onChange={(value) => { setText(value); setRefusal(""); }} height="380px" /></div>
      )}
      {text.length > TEXT_LIMIT && <p className="text-sm text-destructive">The manifest exceeds the 2,000,000-character review limit.</p>}
    </div>
  );
}

function SchemaStatus({ schema }: { schema: ExplorerSchema }) {
  if (schema.status !== "available") {
    return <p role="status" className="text-sm text-amber-300">{schema.status === "missing" ? "No schema is published for this type" : "The schema is unavailable"}: {schema.reason}. A generated form would look complete without knowing the fields, so only the reviewed YAML editor is offered; Kubernetes validates it during review.</p>;
  }
  const { defaults, examples, validation_rules: rules } = schema.withheld;
  return (
    <div className="space-y-1 text-xs text-muted-foreground" role="status">
      <p>Form generated from the {schema.source === "crd" ? "CRD definition" : "cluster's OpenAPI v3"} schema. {schema.unsupported.length ? `${schema.unsupported.length}${schema.unsupported.length >= 200 ? "+" : ""} schema construct${schema.unsupported.length === 1 ? "" : "s"} stay YAML-only.` : "Every declared construct has a control."}</p>
      {(defaults > 0 || examples > 0 || rules > 0) && <p>Withheld from the form: {defaults} default{defaults === 1 ? "" : "s"} and {examples} example{examples === 1 ? "" : "s"} (nothing is pre-filled); {rules} server validation rule{rules === 1 ? "" : "s"} run during review.</p>}
      {schema.unsupported.length > 0 && <details><summary className="cursor-pointer">YAML-only schema paths</summary><ul className="max-h-32 overflow-auto font-mono">{schema.unsupported.map((u) => <li key={u.path}>{u.path} · {UNSUPPORTED_LABELS[u.reason] ?? u.reason}</li>)}</ul></details>}
    </div>
  );
}

function FormCoverage({ schema, doc }: { schema: Schema; doc: Json }) {
  const issues = validate(schema, doc);
  const extra = undescribedFields(schema, doc);
  const kept = unsupportedValues(schema, doc);
  return (
    <div className="space-y-2">
      <IssueSummary issues={issues} />
      {(extra.length > 0 || kept.length > 0) && (
        <p className="text-xs text-muted-foreground" role="status">
          Kept unchanged: {[...kept.map((k) => k.path), ...extra].slice(0, 12).join(", ")}{kept.length + extra.length > 12 ? "…" : ""} ({kept.length} YAML-only value{kept.length === 1 ? "" : "s"}, {extra.length} field{extra.length === 1 ? "" : "s"} not in the schema; Kubernetes decides whether to keep or prune them).
        </p>
      )}
    </div>
  );
}

export interface ReviewRequest {
  group: string; version: string; resource: string; namespace: string | null; name: string; action: ExplorerAction;
  expected_uid?: string; expected_resource_version?: string; manifest?: string; patch?: string;
}

/** Review → confirm → execute, bound to the exact request; any edit invalidates the review. */
export function ReviewFlow({ clusterId, action, request, blocked, controller, onDone }: { clusterId: string; action: ExplorerAction; request: ReviewRequest | null; blocked?: string; controller: { kind: string; name: string } | null; onDone: (result: ExplorerResult) => void }) {
  const queryClient = useQueryClient();
  const now = useHealthClock();
  const [ack, setAck] = useState(false);
  const [needsAck, setNeedsAck] = useState<{ kind: string; name: string } | null>(controller);
  const [review, setReview] = useState<{ intent: string; data: ExplorerReview } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [confirm, setConfirm] = useState(false);
  const generation = useRef(0);
  useEffect(() => () => { generation.current += 1; }, []);
  const intent = JSON.stringify([request, ack]);
  const current = review !== null && review.intent === intent && (now === 0 || Date.parse(review.data.expires_at) > now);
  const run = async () => {
    if (!request) return;
    const id = ++generation.current;
    setBusy(true); setError(null); setReview(null);
    try {
      const data = await api.post<ExplorerReview>(`${explorerBase(clusterId)}/reviews`, { ...request, acknowledge_controller: ack });
      if (id === generation.current) setReview({ intent, data });
    } catch (e) {
      if (id !== generation.current) return;
      const owner = e instanceof ApiError && e.status === 428 ? (e.details.controller as { kind: string; name: string } | undefined) : undefined;
      if (owner) setNeedsAck(owner);
      setError(e);
    } finally { if (id === generation.current) setBusy(false); }
  };
  const execute = async () => {
    if (!review) return;
    const id = generation.current;
    setBusy(true); setError(null);
    try {
      const result = await api.post<ExplorerResult>(`${explorerBase(clusterId)}/execute`, { review_id: review.data.id, confirm: review.data.confirm });
      if (id !== generation.current) return;
      setConfirm(false); setReview(null);
      await queryClient.invalidateQueries({ queryKey: ["clusters", clusterId, "explorer"] });
      onDone(result);
    } catch (e) { if (id === generation.current) { setError(e); setConfirm(false); } } finally { if (id === generation.current) setBusy(false); }
  };
  return (
    <div className="space-y-3">
      {needsAck && (
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-1" checked={ack} onChange={(e) => setAck(e.target.checked)} />
          <span>This object is managed by {needsAck.kind} {needsAck.name}, which may revert or recreate it. I understand the controller may undo this change.</span>
        </label>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" variant="outline" disabled={busy || !request || Boolean(blocked)} onClick={() => void run()}>Review {ACTION_LABELS[action]}</Button>
        {blocked && <span className="text-xs text-muted-foreground">{blocked}</span>}
      </div>
      {error !== null && <ErrorState title="Kubernetes did not accept this review" error={error} />}
      {review && !current && <p role="status" className="text-sm text-amber-300">{review.intent !== intent ? "Changed since the review; review again." : "The review expired; review again."}</p>}
      {review && current && (
        <div className="space-y-2 rounded border p-3" aria-label="Reviewed change">
          <h4 className="font-medium">Reviewed {ACTION_LABELS[review.data.action]}</h4>
          <p className="text-sm">{review.data.kind} · {review.data.group_version} · {review.data.namespace ?? "(cluster)"}/{review.data.name}</p>
          <p className="text-xs text-muted-foreground">Expires {new Date(review.data.expires_at).toLocaleTimeString()}. {review.data.notice}</p>
          {review.data.action === "delete"
            ? <p className="text-sm">Deletion is requested with background propagation; finalizers and controllers may delay or undo it.</p>
            : review.data.fields.length ? <ul className="max-h-40 overflow-auto font-mono text-xs">{review.data.fields.map((field) => <li key={field}>{field}</li>)}</ul> : <p className="text-sm">No field changes after admission.</p>}
          <Button type="button" variant={review.data.action === "delete" ? "destructive" : "default"} disabled={busy} onClick={() => setConfirm(true)}>Confirm reviewed {ACTION_LABELS[review.data.action]}</Button>
        </div>
      )}
      <ConfirmDialog key={`${confirm}:${review?.data.id ?? "none"}`} open={confirm && current} onOpenChange={setConfirm} destructive={action === "delete"}
        title={`Confirm ${ACTION_LABELS[action]}`}
        description={action === "delete" ? "Request deletion of this object. Dependents are deleted in the background; finalizers can delay removal and controllers may recreate it." : "Send the reviewed change to Kubernetes. The object, its type and admission result are checked again first; controllers may act on the change."}
        confirmLabel={`Execute ${ACTION_LABELS[action]}`} confirmText={review?.data.confirm} pending={busy} onConfirm={() => void execute()} />
    </div>
  );
}

function nameOf(text: string): string {
  const converted = yamlToDocument(text);
  if (!converted.ok) return "";
  const meta = converted.doc.metadata;
  return meta && typeof meta === "object" && !Array.isArray(meta) && typeof meta.name === "string" ? meta.name : "";
}

export function CreatePanel({ clusterId, descriptor, namespaces, defaultNamespace, close, created }: { clusterId: string; descriptor: ExplorerDescriptor; namespaces: string[]; defaultNamespace: string; close: () => void; created: (result: ExplorerResult) => void }) {
  const initialNamespace = descriptor.namespaced ? defaultNamespace || (namespaces.includes("default") ? "default" : namespaces[0] ?? "") : "";
  const [namespace, setNamespace] = useState(initialNamespace);
  const [text, setText] = useState(() => documentToYaml(newDocument(descriptor.group_version, descriptor.kind, descriptor.namespaced ? initialNamespace || null : null)));
  const [invalid, setInvalid] = useState(false);
  const [namespaceNote, setNamespaceNote] = useState("");
  const [editorKey, setEditorKey] = useState(0);
  const name = nameOf(text);
  const chooseNamespace = (value: string) => {
    setNamespace(value);
    const converted = yamlToDocument(text);
    if (converted.ok) { setText(documentToYaml(setAt(converted.doc, ["metadata", "namespace"], value))); setNamespaceNote(""); setEditorKey((k) => k + 1); }
    else setNamespaceNote("Set metadata.namespace in the YAML to match the chosen namespace.");
  };
  const request: ReviewRequest | null = name && (!descriptor.namespaced || namespace) && text.length <= TEXT_LIMIT
    ? { group: descriptor.group, version: descriptor.version, resource: descriptor.resource, namespace: descriptor.namespaced ? namespace : null, name, action: "create", manifest: text }
    : null;
  const options = [...new Set([...(namespace ? [namespace] : []), ...namespaces])].map((ns) => ({ value: ns, label: namespaces.includes(ns) ? ns : `${ns} (not returned)` }));
  return (
    <section className="space-y-3 rounded-lg border p-4" aria-label={`Create ${descriptor.kind}`}>
      <div className="flex items-center justify-between"><h3 className="font-semibold">Create {descriptor.kind}</h3><Button variant="ghost" size="sm" onClick={close}>Close</Button></div>
      <p className="text-sm text-muted-foreground">{descriptor.group_version} · {descriptor.namespaced ? "namespaced" : "cluster-scoped"}. Only identity is pre-filled; nothing else is set unless you set it. Status is never written.</p>
      {descriptor.namespaced && <SearchableChoice label="Destination namespace" value={namespace} options={options} change={chooseNamespace} />}
      {namespaceNote && <p className="text-xs text-amber-300">{namespaceNote}</p>}
      <ManifestEditor key={editorKey} clusterId={clusterId} descriptor={descriptor} text={text} setText={setText} locked={[["metadata", "namespace"]]} onInvalidChange={setInvalid} />
      <ReviewFlow clusterId={clusterId} action="create" request={request} controller={null} blocked={invalid ? "Fix the inputs marked “Not applied” first." : !name ? "Set metadata.name." : undefined}
        onDone={(result) => { created(result); }} />
    </section>
  );
}

export function ChangeExisting({ clusterId, descriptor, summary, registryYaml, done }: { clusterId: string; descriptor: ExplorerDescriptor; summary: ExplorerRow; registryYaml?: string; done: (result: ExplorerResult) => void }) {
  const canReveal = useCan("secrets.reveal");
  const actions = descriptor.policy.mutations.actions.filter((a) => a !== "create");
  const [action, setAction] = useState<ExplorerAction>(actions[0] ?? "delete");
  const [revealed, setRevealed] = useState<ExplorerReveal | null>(null);
  const [text, setText] = useState(registryYaml ?? "");
  const [patch, setPatch] = useState("");
  const [invalid, setInvalid] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const generation = useRef(0);
  useEffect(() => () => { generation.current += 1; }, []);
  const base = { group: descriptor.group, version: descriptor.version, resource: descriptor.resource, namespace: descriptor.namespaced ? summary.namespace : null, name: summary.name };
  const loadContent = async () => {
    const id = ++generation.current;
    setBusy(true); setError(null);
    try {
      const data = await api.post<ExplorerReveal>(`${explorerBase(clusterId)}/reveal`, { ...base, expected_uid: summary.uid });
      if (id === generation.current) { setRevealed(data); setText(data.edit_yaml); }
    } catch (e) { if (id === generation.current) setError(e); } finally { if (id === generation.current) setBusy(false); }
  };
  const content = registryYaml !== undefined || revealed !== null;
  const version = revealed?.resource_version ?? summary.resource_version;
  const expected = { expected_uid: summary.uid, expected_resource_version: version };
  let request: ReviewRequest | null = null;
  if (action === "update" && content && text.trim() && text.length <= TEXT_LIMIT) request = { ...base, ...expected, action, manifest: text };
  if (action === "merge_patch" && patch.trim() && patch.length <= TEXT_LIMIT) request = { ...base, ...expected, action, patch };
  if (action === "delete") request = { ...base, ...expected, action };
  if (!actions.length) return <p className="text-sm text-muted-foreground">{descriptor.policy.mutations.reason ?? "No changes are available for this object."}</p>;
  return (
    <div className="space-y-3">
      <label className="flex items-center gap-2 text-sm">Change
        <select className="h-8 rounded-md border bg-background px-2 text-sm" value={action} onChange={(e) => setAction(e.target.value as ExplorerAction)} aria-label="Change type">
          {actions.map((a) => <option key={a} value={a}>{ACTION_LABELS[a]}</option>)}
        </select>
      </label>
      {summary.deletion_timestamp && <p className="text-sm text-amber-300">This object is already being deleted; Kubernetes will refuse changes.</p>}
      {action === "update" && !content && (
        <div className="space-y-2">
          <p className="text-sm text-muted-foreground">This type&apos;s content is withheld. Editing loads the current object through an audited reveal; status and server fields are left out.</p>
          {canReveal ? <Button type="button" variant="outline" disabled={busy} onClick={() => void loadContent()}>Load content for editing (audited)</Button> : <p className="text-sm">Editing needs the secrets.reveal permission; use a merge patch instead.</p>}
          {error !== null && <ErrorState error={error} />}
        </div>
      )}
      {action === "update" && content && (
        <ManifestEditor clusterId={clusterId} descriptor={descriptor} text={text} setText={setText} locked={[["metadata", "name"], ["metadata", "namespace"]]} onInvalidChange={setInvalid} />
      )}
      {action === "merge_patch" && (
        <div className="space-y-2">
          <p className="text-sm text-muted-foreground">A JSON merge patch (YAML or JSON): set a field to change it, set it to null to remove it. Status, apiVersion/kind, ownership markers and metadata other than labels and annotations are refused.</p>
          <div aria-label="Merge patch editor"><YamlEditor value={patch} onChange={setPatch} height="200px" /></div>
        </div>
      )}
      {action === "delete" && <p className="text-sm">Deletes {descriptor.kind} {summary.name}. The review is a server dry run; nothing is deleted until you confirm.</p>}
      <ReviewFlow key={action} clusterId={clusterId} action={action} request={request} controller={summary.controller}
        blocked={action === "update" && invalid ? "Fix the inputs marked “Not applied” first." : undefined} onDone={done} />
    </div>
  );
}

"use client";

import { ArrowLeft, FileUp, FlaskConical, Plus, Rocket, Trash2 } from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { stringify } from "yaml";

import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { PageHeader, Section } from "@/components/common/page";
import { YamlEditor } from "@/components/common/yaml-editor";
import { useCan } from "@/components/providers/auth";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { ClusterScope } from "@/features/kubernetes/shared";
import { ApiError } from "@/lib/api/client";
import { useClusterNamespaces } from "@/lib/api/kube";
import { useApply, type ApplyResponse, type ExpectedTarget } from "@/lib/api/workloads";
import { cn } from "@/lib/utils";
import {
  base64Size, buildConfigMap, buildSecret, bytesToBase64, newConfigMap, newRow, newSecret, parseConfigMap, parseSecret,
  secretRows, SECRET_TYPES, validateConfigMap, validateSecret,
  type BuiltSecret, type ConfigMapInput, type DataRow, type KeyMode, type RegistryInput, type SecretInput, type SecretType,
} from "./config-manifest";
import { Choice, Field, KVEditor } from "./deployment-form";
import { applyIntent, currentReview } from "./review-state";
import { workloadHref } from "./workspace-state";
import { PlanResults, YamlApplyPanel } from "./yaml-apply";

const mono = "font-mono text-xs";
const FILE_LIMIT = 1024 * 1024;

export interface ConfigEdit {
  /** Cleaned live object from the detail endpoint (a Secret's values are redaction markers). */
  base: Record<string, unknown>;
  expectedTarget?: ExpectedTarget;
}

function NamespaceField({ clusterId, value, editing, onChange }: { clusterId: string; value: string; editing: boolean; onChange: (v: string) => void }) {
  const namespaces = useClusterNamespaces(editing ? null : clusterId);
  return (
    <Field label="Namespace">
      {editing ? <Input aria-label="Namespace" value={value} disabled /> : (
        <Select value={value} onValueChange={onChange}>
          <SelectTrigger className="w-full" aria-label="Namespace"><SelectValue /></SelectTrigger>
          <SelectContent>{(namespaces.data ?? [{ name: value }]).map((n) => <SelectItem key={n.name} value={n.name}>{n.name}</SelectItem>)}</SelectContent>
        </Select>
      )}
    </Field>
  );
}

/** Read a chosen file as UTF-8 text when it is text, otherwise as base64 binary. */
async function readFile(file: File): Promise<Pick<DataRow, "value" | "binary"> | string> {
  if (file.size > FILE_LIMIT) return "Files must be at most 1 MiB (the Kubernetes limit for the whole object).";
  const bytes = new Uint8Array(await file.arrayBuffer());
  try {
    const text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    if (!text.includes("\u0000")) return { value: text, binary: false };
  } catch { /* not UTF-8: keep the exact bytes */ }
  return { value: bytesToBase64(bytes), binary: true };
}

const MODE_TEXT: Record<KeyMode, string> = { new: "New", keep: "Keep unchanged", replace: "Replace value", delete: "Delete key" };

/**
 * One editor for ConfigMap and Secret data. Existing keys need an explicit choice: keep,
 * replace or delete. Secret values are never shown: a kept key stays on the server.
 */
function DataRows({ rows, onChange, secret, locked, masked }: { rows: DataRow[]; onChange: (rows: DataRow[]) => void; secret: boolean; locked: boolean; masked: (row: DataRow) => boolean }) {
  const [fileError, setFileError] = useState<string | null>(null);
  const update = (i: number, patch: Partial<DataRow>) => onChange(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <div className="space-y-3">
      {rows.map((row, i) => {
        const existing = row.mode !== "new";
        const editingValue = row.mode === "new" || row.mode === "replace";
        return (
          <div key={i} className={cn("space-y-2 rounded-md border border-border p-3", row.mode === "delete" && "border-red-500/40 bg-red-500/5")} data-testid="data-row">
            <div className="flex flex-wrap items-center gap-2">
              <Input aria-label="Key" value={row.key} disabled={existing || row.required || locked} onChange={(e) => update(i, { key: e.target.value })} placeholder="key" className={cn(mono, "w-64")} />
              {existing ? (
                <Choice label={`Change for ${row.key}`} className="w-48" disabled={locked} value={row.mode}
                  onChange={(mode) => update(i, mode === "replace" ? { mode, value: secret ? "" : row.original ?? "", binary: secret ? false : row.binary } : { mode, value: secret ? "" : row.original ?? "" })}
                  options={(["keep", "replace", "delete"] as KeyMode[]).filter((m) => m !== "delete" || !row.required).map((m) => [m, MODE_TEXT[m]])} />
              ) : (
                <span className="text-xs text-muted-foreground">New key</span>
              )}
              {row.binary && editingValue && <span className="text-xs text-muted-foreground">binary, {base64Size(row.value).toLocaleString()} bytes</span>}
              {editingValue && !locked && (
                <label className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-md border border-border px-2.5 text-xs hover:bg-muted/40">
                  <FileUp className="size-3.5" /> From file
                  <input type="file" className="sr-only" aria-label={`Load ${row.key || "value"} from a file`} onChange={async (e) => {
                    const file = e.target.files?.[0];
                    e.target.value = "";
                    if (!file) return;
                    const loaded = await readFile(file);
                    if (typeof loaded === "string") { setFileError(loaded); return; }
                    setFileError(null);
                    update(i, loaded);
                  }} />
                </label>
              )}
              {!existing && !row.required && !locked && <Button variant="ghost" size="icon" aria-label={`Remove ${row.key || "new entry"}`} onClick={() => onChange(rows.filter((_, j) => j !== i))}><Trash2 /></Button>}
            </div>
            {row.mode === "keep" && (secret
              ? <p className="text-xs text-muted-foreground">The current value stays on the server and is not sent to your browser.</p>
              : <pre className="max-h-32 overflow-auto rounded bg-muted/40 p-2 text-xs whitespace-pre-wrap break-all">{row.binary ? `(binary, ${base64Size(row.original ?? "").toLocaleString()} bytes)` : row.original || "(empty)"}</pre>)}
            {row.mode === "delete" && <p className="text-xs text-red-300">This key is removed when the reviewed change is applied.</p>}
            {editingValue && !row.binary && !masked(row) && (
              secret && !row.value.includes("\n") && !/^tls\./.test(row.key)
                ? <Input type="password" aria-label={`Value for ${row.key || "new key"}`} autoComplete="new-password" spellCheck={false} value={row.value} onChange={(e) => update(i, { value: e.target.value })} placeholder={row.mode === "replace" ? "new value" : "value"} className={mono} />
                : <textarea aria-label={`Value for ${row.key || "new key"}`} autoComplete="off" spellCheck={false} value={row.value} onChange={(e) => update(i, { value: e.target.value })} placeholder={/^tls\.crt$/.test(row.key) ? "-----BEGIN CERTIFICATE-----" : /^tls\.key$/.test(row.key) ? "-----BEGIN PRIVATE KEY-----" : "value"} className={cn(mono, "min-h-20 w-full rounded-md border border-input bg-transparent p-2")} />
            )}
            {editingValue && row.binary && <Button variant="ghost" size="sm" onClick={() => update(i, { binary: false, value: "" })}>Use text instead</Button>}
          </div>
        );
      })}
      {!locked && <Button variant="outline" size="sm" onClick={() => onChange([...rows, newRow()])}><Plus /> Add key</Button>}
      {fileError && <p role="alert" className="text-xs text-red-300">{fileError}</p>}
    </div>
  );
}

function Errors({ errors }: { errors: string[] }) {
  return errors.length > 0 ? <ul role="alert" className="space-y-1 text-sm text-amber-300/90">{errors.map((e) => <li key={e}>• {e}</li>)}</ul> : null;
}

// --------------------------------------------------------------------------- ConfigMaps

export function ConfigMapForm({ clusterId, edit, compact = false, onApplied }: { clusterId: string; edit?: ConfigEdit; compact?: boolean; onApplied?: (response: ApplyResponse) => void }) {
  const editing = Boolean(edit);
  const parsed = useMemo(() => (edit ? parseConfigMap(edit.base) : null), [edit]);
  const [c, setC] = useState<ConfigMapInput>(() => parsed?.input ?? newConfigMap());
  const [review, setReview] = useState<string | null>(null);
  const [accepted, setAccepted] = useState<ApplyResponse | null>(null);
  const set = (patch: Partial<ConfigMapInput>) => setC((prev) => ({ ...prev, ...patch }));
  const locked = parsed?.locked ?? false;
  const manifest = useMemo(() => stringify(buildConfigMap(c, edit?.base)), [c, edit]);
  const errors = validateConfigMap(c, editing, locked);

  if (review !== null) {
    const href = workloadHref(clusterId, "ConfigMap", { namespace: c.namespace, name: c.name.trim(), tab: "data" });
    return (
      <Section title="Review and apply" description="Run a dry run to validate against the cluster, then apply.">
        <Button variant="ghost" size="sm" className="-ml-2" onClick={() => { setReview(null); setAccepted(null); }}><ArrowLeft /> Back to the form</Button>
        {accepted?.ok && <p role="status" className="rounded border border-emerald-500/30 bg-emerald-500/5 p-2 text-sm">Kubernetes accepted the ConfigMap. Pods that use it as environment variables see the change only after they restart; mounted files update after a short delay (not with subPath). {!editing && href && <Link className="underline" href={href}>Open it</Link>}</p>}
        <YamlApplyPanel clusterId={clusterId} initial={review} defaultNamespace={c.namespace} allowNamespace={false} expectedTarget={edit?.expectedTarget} editMode={editing ? "replace" : "apply"} onApplied={(response) => { setAccepted(response); onApplied?.(response); }} />
      </Section>
    );
  }

  return (
    <div className={cn("grid gap-6", !compact && "xl:grid-cols-[1fr_28rem]")}>
      <Card>
        <CardContent className="space-y-6">
          {locked && <p role="note" className="rounded border border-sky-500/30 bg-sky-500/5 p-2 text-sm">This ConfigMap is immutable: Kubernetes refuses changes to its data. Labels and annotations can still change; for new data, create a new ConfigMap and point consumers at it.</p>}
          <div className="grid gap-4 md:grid-cols-2">
            <Field label="Name"><Input aria-label="Name" value={c.name} disabled={editing} onChange={(e) => set({ name: e.target.value })} placeholder="app-config" /></Field>
            <NamespaceField clusterId={clusterId} value={c.namespace} editing={editing} onChange={(namespace) => set({ namespace })} />
          </div>
          <Field label="Data">
            <DataRows rows={c.rows} onChange={(rows) => set({ rows })} secret={false} locked={locked} masked={() => false} />
            <p className="text-xs text-muted-foreground">Text values go in data; files that are not UTF-8 text go in binaryData as base64. The whole ConfigMap is limited to 1 MiB.</p>
          </Field>
          <div className="grid gap-4 md:grid-cols-2">
            <Field label="Labels"><KVEditor items={c.labels} onChange={(labels) => set({ labels })} placeholder={["label", "value"]} add="Add label" /></Field>
            <Field label="Annotations"><KVEditor items={c.annotations} onChange={(annotations) => set({ annotations })} placeholder={["annotation", "value"]} add="Add annotation" /></Field>
          </div>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={c.immutable} disabled={locked} onChange={(e) => set({ immutable: e.target.checked })} /> Immutable (data can never change afterwards; cannot be undone)</label>
          <Errors errors={errors} />
          <div className="flex items-center justify-end gap-3 border-t border-border/60 pt-4">
            <Button disabled={errors.length > 0} onClick={() => setReview(manifest)}>Review YAML</Button>
          </div>
        </CardContent>
      </Card>
      {!compact && <div className="space-y-2"><p className="text-sm font-medium">Generated manifest</p><YamlEditor value={manifest} readOnly height="560px" /></div>}
    </div>
  );
}

// --------------------------------------------------------------------------- Secrets

/**
 * Review for a Secret built by the form. The real values are submitted but never displayed:
 * the preview hides every value, and there is no editable YAML, export or file download.
 */
function SecretReview({ clusterId, built, namespace, expectedTarget, onBack, onApplied }: { clusterId: string; built: BuiltSecret; namespace: string; expectedTarget?: ExpectedTarget; onBack: () => void; onApplied: (response: ApplyResponse) => void }) {
  const canWrite = useCan("clusters.write");
  const apply = useApply(clusterId);
  const manifest = useMemo(() => JSON.stringify(built.object), [built]);
  const editMode = built.secretKeys ? "replace" as const : "apply" as const;
  const intent = applyIntent(clusterId, `${manifest}\n${JSON.stringify(built.secretKeys)}`, namespace, false, expectedTarget, editMode);
  const [planned, setPlanned] = useState<{ intent: string; response: ApplyResponse } | null>(null);
  const [applied, setApplied] = useState<ApplyResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [now, setNow] = useState(0);
  useEffect(() => { const tick = () => setNow(Date.now()); tick(); const timer = setInterval(tick, 1000); return () => clearInterval(timer); }, []);
  const planIsCurrent = currentReview(planned, intent, now);

  const run = (dryRun: boolean) => {
    if (!canWrite || (!dryRun && !planIsCurrent)) return;
    setConfirming(false);
    setError(null);
    apply.mutate(
      { manifest, namespace, dry_run: dryRun, review_id: dryRun ? undefined : planned?.response.review_id, confirm: dryRun ? undefined : "APPLY", expected_target: expectedTarget, ...(built.secretKeys ? { secret_keys: built.secretKeys, edit_mode: editMode } : {}) },
      {
        onSuccess: (response) => {
          if (dryRun) { setPlanned({ intent, response }); setApplied(null); return; }
          setApplied(response);
          setPlanned(null);
          onApplied(response);
        },
        onError: (e) => { setPlanned(null); setError(e instanceof ApiError ? `${e.message}${Array.isArray(e.details.fields) && e.details.fields.length ? ` Fields: ${e.details.fields.join(", ")}` : ""}` : "The request failed. Inspect current state before retrying."); },
        onSettled: () => apply.reset(),
      },
    );
  };

  return (
    <Section title="Review and apply" description="Values are hidden here and in the server's review; the dry run reports changed keys only.">
      <Button variant="ghost" size="sm" className="-ml-2" onClick={onBack}><ArrowLeft /> Back to the form</Button>
      <div className="space-y-1 text-sm">
        {built.kept.length > 0 && <p>Kept unchanged on the server: <span className={mono}>{built.kept.join(", ")}</span></p>}
        {built.removed.length > 0 && <p className="text-red-300">Deleted on apply: <span className={mono}>{built.removed.join(", ")}</span></p>}
      </div>
      <pre aria-label="Secret preview (values hidden)" className="max-h-80 overflow-auto rounded-lg border bg-muted/40 p-3 text-xs">{stringify(built.preview)}</pre>
      {canWrite && <div className="flex gap-2">
        <Button variant="outline" size="sm" disabled={apply.isPending} onClick={() => run(true)}><FlaskConical /> {apply.isPending && !planIsCurrent ? "Checking…" : "Dry run"}</Button>
        <Button size="sm" disabled={!planIsCurrent || apply.isPending} onClick={() => setConfirming(true)}><Rocket /> {apply.isPending && planIsCurrent ? "Applying…" : "Apply"}</Button>
      </div>}
      {error && <p role="alert" className="rounded border border-red-500/30 bg-red-500/5 p-2 text-sm text-red-300">{error}</p>}
      {planned && !planIsCurrent && <p role="status" className="text-xs text-amber-300">The review expired. Run a fresh dry run.</p>}
      {planned?.response.expires_at && <p className="text-xs text-muted-foreground">Review expires {new Date(planned.response.expires_at).toLocaleTimeString()}. Kubernetes UID/version and admission are checked again before execution.</p>}
      {planned && <PlanResults response={planned.response} />}
      {applied && <PlanResults response={applied} />}
      <ConfirmDialog open={confirming && planIsCurrent} onOpenChange={setConfirming} destructive={built.removed.length > 0} title="Apply the reviewed Secret?"
        description={<p>Apply the exact server-reviewed Secret.{built.removed.length > 0 && ` Keys deleted: ${built.removed.join(", ")}.`} Pods that read it as environment variables see the change only after they restart.</p>}
        confirmText="APPLY" confirmLabel="Apply reviewed changes" pending={apply.isPending} onConfirm={() => run(false)} />
    </Section>
  );
}

function RegistryFields({ value, onChange }: { value: RegistryInput; onChange: (v: RegistryInput) => void }) {
  const set = (patch: Partial<RegistryInput>) => onChange({ ...value, ...patch });
  return (
    <div className="grid gap-3 rounded-md border border-border p-3 md:grid-cols-2">
      <Field label="Registry server"><Input aria-label="Registry server" value={value.server} onChange={(e) => set({ server: e.target.value })} placeholder="registry.example.com" className={mono} /></Field>
      <Field label="Username"><Input aria-label="Registry username" autoComplete="off" value={value.username} onChange={(e) => set({ username: e.target.value })} className={mono} /></Field>
      <Field label="Password or token"><Input type="password" aria-label="Registry password" autoComplete="new-password" value={value.password} onChange={(e) => set({ password: e.target.value })} className={mono} /></Field>
      <Field label="Email (optional)"><Input aria-label="Registry email" autoComplete="off" value={value.email} onChange={(e) => set({ email: e.target.value })} className={mono} /></Field>
      <p className="text-xs text-muted-foreground md:col-span-2">These build the .dockerconfigjson value. Accepting the Secret does not log in to the registry or check these credentials; image pulls that use it show the result.</p>
    </div>
  );
}

export function SecretForm({ clusterId, edit, compact = false, onApplied }: { clusterId: string; edit?: ConfigEdit; compact?: boolean; onApplied?: (response: ApplyResponse) => void }) {
  const editing = Boolean(edit);
  const parsed = useMemo(() => (edit ? parseSecret(edit.base) : null), [edit]);
  const [s, setS] = useState<SecretInput>(() => parsed?.input ?? newSecret());
  const [review, setReview] = useState<BuiltSecret | null>(null);
  const [accepted, setAccepted] = useState<{ name: string; namespace: string } | null>(null);
  const set = (patch: Partial<SecretInput>) => setS((prev) => ({ ...prev, ...patch }));
  const locked = parsed?.locked ?? false;
  const errors = validateSecret(s, editing, locked, edit?.base);
  const registryRow = s.type === "kubernetes.io/dockerconfigjson" ? s.rows.find((r) => r.key === ".dockerconfigjson") : undefined;
  const registryEditing = Boolean(registryRow && (registryRow.mode === "new" || registryRow.mode === "replace"));

  if (parsed?.unsupported) return <p role="note" className="rounded border border-sky-500/30 bg-sky-500/5 p-2 text-sm">{parsed.unsupported} Use the YAML tab.</p>;

  if (review) {
    return (
      <SecretReview clusterId={clusterId} built={review} namespace={s.namespace} expectedTarget={edit?.expectedTarget} onBack={() => setReview(null)}
        onApplied={(response) => {
          onApplied?.(response);
          if (!response.ok) return;
          // Entered values leave memory once applied.
          setReview(null);
          setAccepted({ name: s.name.trim(), namespace: s.namespace });
          if (!editing) setS(newSecret(s.namespace));
        }} />
    );
  }

  const href = accepted && workloadHref(clusterId, "Secret", { namespace: accepted.namespace, name: accepted.name, tab: "data" });
  return (
    <div className={cn("grid gap-6", !compact && "xl:grid-cols-[1fr_24rem]")}>
      <Card>
        <CardContent className="space-y-6">
          {accepted && <p role="status" className="rounded border border-emerald-500/30 bg-emerald-500/5 p-2 text-sm">Kubernetes accepted Secret {accepted.name}; the values you entered were cleared from this form. {!editing && href && <Link className="underline" href={href}>Open it</Link>}</p>}
          {locked && <p role="note" className="rounded border border-sky-500/30 bg-sky-500/5 p-2 text-sm">This Secret is immutable: Kubernetes refuses changes to its data. Labels and annotations can still change; for new values, create a new Secret and point consumers at it.</p>}
          <div className="grid gap-4 md:grid-cols-3">
            <Field label="Name"><Input aria-label="Name" value={s.name} disabled={editing} onChange={(e) => set({ name: e.target.value })} placeholder="app-credentials" /></Field>
            <NamespaceField clusterId={clusterId} value={s.namespace} editing={editing} onChange={(namespace) => set({ namespace })} />
            <Field label={editing ? "Type (immutable)" : "Type"}><Choice label="Secret type" value={s.type} disabled={editing} onChange={(type: SecretType) => set({ type, rows: secretRows(type, s.rows) })} options={SECRET_TYPES} /></Field>
          </div>
          <Field label="Data">
            {editing && <p className="text-xs text-muted-foreground">Choose for every existing key whether to keep it, replace its value or delete it. Current values are never loaded here; reveal them on the Data tab if you have permission (audited).</p>}
            <DataRows rows={s.rows} onChange={(rows) => set({ rows })} secret locked={locked} masked={(row) => row.key === ".dockerconfigjson" && s.type === "kubernetes.io/dockerconfigjson"} />
            {registryEditing && <RegistryFields value={s.registry} onChange={(registry) => set({ registry })} />}
            {s.type === "kubernetes.io/tls" && <p className="text-xs text-muted-foreground">Paste or load PEM files for tls.crt (certificate chain) and tls.key (private key). The platform does not issue, renew or check certificates.</p>}
          </Field>
          <div className="grid gap-4 md:grid-cols-2">
            <Field label="Labels"><KVEditor items={s.labels} onChange={(labels) => set({ labels })} placeholder={["label", "value"]} add="Add label" /></Field>
            <Field label="Annotations"><KVEditor items={s.annotations} onChange={(annotations) => set({ annotations })} placeholder={["annotation", "value"]} add="Add annotation" /></Field>
          </div>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={s.immutable} disabled={locked} onChange={(e) => set({ immutable: e.target.checked })} /> Immutable (data can never change afterwards; cannot be undone)</label>
          <p className="text-xs text-muted-foreground">Values stay in this page&apos;s memory only: they are not saved in the browser, exported or shown in the review. Other Secret types (service account tokens, basic or SSH auth and others) are edited in YAML.</p>
          <Errors errors={errors} />
          <div className="flex items-center justify-end gap-3 border-t border-border/60 pt-4">
            <Button disabled={errors.length > 0} onClick={() => setReview(buildSecret(s, edit?.base))}>Review</Button>
          </div>
        </CardContent>
      </Card>
      {!compact && (
        <div className="space-y-2 text-sm text-muted-foreground">
          <p className="font-medium text-foreground">How values are handled</p>
          <p>New and replaced values are sent once, encrypted in the server&apos;s five-minute review, and applied with your typed confirmation.</p>
          <p>Kept keys are copied from the live Secret on the server, so their values never reach the browser.</p>
          <p>An edit replaces the whole Secret at the version you reviewed, so deleted keys are removed whichever tool created them, and the apply is refused if the Secret changed in the meantime.</p>
        </div>
      )}
    </div>
  );
}

export function NewConfigMapPage() {
  return (
    <div className="space-y-6">
      <Button asChild variant="ghost" size="sm" className="-ml-2"><Link href="/configuration/configmaps"><ArrowLeft /> ConfigMaps</Link></Button>
      <PageHeader eyebrow="Configuration" title="New ConfigMap" description="Store non-secret configuration as keys and values or files. The platform generates the manifest, validates it with a server dry run and applies it." />
      <ClusterScope>{(id) => <ConfigMapForm key={id} clusterId={id} />}</ClusterScope>
    </div>
  );
}

export function NewSecretPage() {
  return (
    <div className="space-y-6">
      <Button asChild variant="ghost" size="sm" className="-ml-2"><Link href="/configuration/secrets"><ArrowLeft /> Secrets</Link></Button>
      <PageHeader eyebrow="Configuration" title="New Secret" description="Store credentials, registry logins or TLS certificates. Values are hidden in the review and never saved in the browser." />
      <ClusterScope>{(id) => <SecretForm key={id} clusterId={id} />}</ClusterScope>
    </div>
  );
}

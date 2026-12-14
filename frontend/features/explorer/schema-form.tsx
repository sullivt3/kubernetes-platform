"use client";
import { ArrowDown, ArrowUp, Plus, X } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  UNSUPPORTED_LABELS, controlFor, emptyContainer, getAt, isObject, moveItem, parseScalar, pathLabel, removeAt, setAt,
  validate, type Issue, type Json, type Path, type Schema,
} from "./schema-model";

// Generated controls for a resolved explorer schema. The document is edited in place: keys the
// schema does not describe are never removed, and an unset optional field stays absent.

interface FormContext {
  doc: Json;
  change: (next: Json) => void;
  issues: Map<string, string[]>;
  locked: Set<string>;
  report: (key: string, invalid: boolean) => void;
}
const Ctx = createContext<FormContext | null>(null);
const useForm = () => useContext(Ctx)!;
const keyOf = (path: Path) => JSON.stringify(path);
const SELECT = "h-8 rounded-md border bg-background px-2 text-sm";

export function SchemaForm({ schema, doc, onChange, locked = [], onInvalidChange }: { schema: Schema; doc: Json; onChange: (next: Json) => void; locked?: Path[]; onInvalidChange?: (invalid: boolean) => void }) {
  const invalid = useRef(new Set<string>());
  const notify = useRef(onInvalidChange);
  useEffect(() => { notify.current = onInvalidChange; }, [onInvalidChange]);
  const report = useCallback((key: string, bad: boolean) => {
    const had = invalid.current.size > 0;
    if (bad) invalid.current.add(key); else invalid.current.delete(key);
    if (had !== invalid.current.size > 0) notify.current?.(invalid.current.size > 0);
  }, []);
  const issues = useMemo(() => {
    const map = new Map<string, string[]>();
    for (const issue of validate(schema, doc)) map.set(issue.path, [...(map.get(issue.path) ?? []), issue.message]);
    return map;
  }, [schema, doc]);
  const lockedKeys = useMemo(() => new Set(locked.map(keyOf)), [locked]);
  const context: FormContext = {
    doc, change: onChange, issues, locked: lockedKeys, report,
  };
  const props = schema.properties ?? {};
  const required = new Set(schema.required ?? []);
  return (
    <Ctx.Provider value={context}>
      <div className="space-y-3" aria-label="Generated resource form">
        {Object.entries(props).map(([name, child]) => <Field key={name} name={name} schema={child} path={[name]} required={required.has(name)} depth={1} />)}
        <Undescribed schema={schema} path={[]} />
      </div>
    </Ctx.Provider>
  );
}

function Undescribed({ schema, path }: { schema: Schema; path: Path }) {
  const { doc } = useForm();
  const value = getAt(doc, path);
  if (!isObject(value) || schema.additionalProperties) return null;
  const extra = Object.keys(value).filter((key) => !schema.properties?.[key]);
  if (!extra.length) return null;
  return <p className="text-xs text-amber-300" role="status">Kept as-is (not described by the schema; edit in YAML): {extra.join(", ")}</p>;
}

function Header({ name, schema, path, required, value, actions }: { name: string; schema: Schema; path: Path; required: boolean; value: Json | undefined; actions?: ReactNode }) {
  const { issues, change, doc, locked } = useForm();
  const messages = issues.get(pathLabel(path)) ?? [];
  const control = controlFor(schema);
  const isLocked = locked.has(keyOf(path)) || control === "fixed"; // identity is never unset or nulled
  const rules = schema["x-kplatform-validation-rules"];
  return (
    <div className="space-y-0.5">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="font-mono text-xs font-medium">{name}</span>
        {required && <Badge variant="outline" className="h-4 px-1 text-[10px]">required</Badge>}
        {schema.nullable && <Badge variant="outline" className="h-4 px-1 text-[10px]">nullable</Badge>}
        <span className="text-[10px] text-muted-foreground">{control === "int-or-string" ? "integer or string" : control === "scalar-union" ? schema["x-kplatform-scalar-union"]?.join(" | ") : control === "map" ? "map" : schema.type ?? ""}{schema.format ? ` · ${schema.format}` : ""}</span>
        {rules ? <span className="text-[10px] text-muted-foreground">· {rules} server rule{rules === 1 ? "" : "s"}</span> : null}
        {value === undefined && <span className="text-[10px] text-muted-foreground">· not set</span>}
        <span className="ml-auto flex gap-1">
          {actions}
          {!isLocked && schema.nullable && value !== null && <Button type="button" size="sm" variant="ghost" className="h-6 px-1.5 text-xs" onClick={() => change(setAt(doc, path, null))}>Set null</Button>}
          {!isLocked && value !== undefined && !required && typeof path[path.length - 1] === "string" && <Button type="button" size="sm" variant="ghost" className="h-6 px-1.5 text-xs" aria-label={`Unset ${name}`} onClick={() => change(removeAt(doc, path))}>Unset</Button>}
        </span>
      </div>
      {schema.description && <p className="line-clamp-2 text-[11px] text-muted-foreground" title={schema.description}>{schema.description}</p>}
      {messages.map((m) => <p key={m} className="text-xs text-destructive">{m}</p>)}
    </div>
  );
}

function Field({ name, schema, path, required, depth, actions }: { name: string; schema: Schema; path: Path; required: boolean; depth: number; actions?: ReactNode }) {
  const { doc, locked } = useForm();
  const value = getAt(doc, path);
  const control = controlFor(schema);
  const header = <Header name={name} schema={schema} path={path} required={required} value={value} actions={actions} />;
  if (control === "fixed" || locked.has(keyOf(path))) {
    return <div className="space-y-1">{header}<p className="font-mono text-xs">{value === undefined ? "—" : String(value)}</p></div>;
  }
  if (control === "unsupported") {
    const reason = schema["x-kplatform-unsupported"] ?? "untyped";
    return <div className="space-y-1 rounded border border-dashed p-2">{header}<p className="text-xs text-muted-foreground">Not editable in the form ({UNSUPPORTED_LABELS[reason] ?? reason}). {value === undefined ? "Set it in YAML if needed." : "Its current value is kept as-is; edit it in YAML."}</p></div>;
  }
  if (value === null) return <div className="space-y-1">{header}<p className="font-mono text-xs">null</p></div>;
  if (control === "object" || control === "map") return <ObjectField name={name} schema={schema} path={path} value={value} header={header} depth={depth} />;
  if (control === "array") return <ArrayField name={name} schema={schema} path={path} value={value} header={header} depth={depth} />;
  return <div className="space-y-1">{header}<ScalarControl name={name} schema={schema} path={path} value={value} required={required} /></div>;
}

function Wrong({ value, expected }: { value: Json; expected: string }) {
  return <p className="text-xs text-amber-300">The current value is not {expected} ({Array.isArray(value) ? "a list" : typeof value}); it is kept until you change it in YAML.</p>;
}

function ObjectField({ name, schema, path, value, header, depth }: { name: string; schema: Schema; path: Path; value: Json | undefined; header: ReactNode; depth: number }) {
  const { doc, change } = useForm();
  const [open, setOpen] = useState(depth <= 2);
  if (value === undefined) return <div className="space-y-1">{header}<Button type="button" size="sm" variant="outline" className="h-7" onClick={() => change(setAt(doc, path, {}))}><Plus /> Add {name}</Button></div>;
  if (!isObject(value)) return <div className="space-y-1">{header}<Wrong value={value} expected="an object" /></div>;
  const required = new Set(schema.required ?? []);
  const extra = schema.additionalProperties ? Object.keys(value).filter((key) => !schema.properties?.[key]) : [];
  return (
    <div className="space-y-1">
      {header}
      <details open={open} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)} className="rounded border-l-2 pl-3">
        <summary className="cursor-pointer text-xs text-muted-foreground">{open ? "Hide" : "Show"} {Object.keys(value).length} set field{Object.keys(value).length === 1 ? "" : "s"}</summary>
        {open && (
          <div className="mt-2 space-y-3">
            {Object.entries(schema.properties ?? {}).map(([key, child]) => <Field key={key} name={key} schema={child} path={[...path, key]} required={required.has(key)} depth={depth + 1} />)}
            {schema.additionalProperties && (
              <MapEntries schema={schema.additionalProperties} path={path} keys={extra} depth={depth} />
            )}
            <Undescribed schema={schema} path={path} />
          </div>
        )}
      </details>
    </div>
  );
}

function MapEntries({ schema, path, keys, depth }: { schema: Schema; path: Path; keys: string[]; depth: number }) {
  const { doc, change } = useForm();
  const [key, setKey] = useState("");
  const parent = getAt(doc, path);
  const taken = isObject(parent) && Object.prototype.hasOwnProperty.call(parent, key);
  return (
    <div className="space-y-2">
      {keys.map((entry) => (
        <Field key={entry} name={entry} schema={schema} path={[...path, entry]} required={false} depth={depth + 1}
          actions={<Button type="button" size="sm" variant="ghost" className="h-6 px-1.5" aria-label={`Remove entry ${entry}`} onClick={() => change(removeAt(doc, [...path, entry]))}><X /></Button>} />
      ))}
      <AddValue schema={schema} label="entry" disabled={!key || taken} prefix={<Input className="h-8 w-44" aria-label="New entry key" placeholder="key" value={key} onChange={(e) => setKey(e.target.value)} />}
        add={(item) => { change(setAt(doc, [...path, key], item)); setKey(""); }} />
      {taken && <p className="text-xs text-destructive">That key already exists.</p>}
    </div>
  );
}

function ArrayField({ name, schema, path, value, header, depth }: { name: string; schema: Schema; path: Path; value: Json | undefined; header: ReactNode; depth: number }) {
  const { doc, change } = useForm();
  const [open, setOpen] = useState(depth <= 2);
  const items = schema.items ?? {};
  if (value === undefined) return <div className="space-y-1">{header}<Button type="button" size="sm" variant="outline" className="h-7" onClick={() => change(setAt(doc, path, []))}><Plus /> Add {name} list</Button></div>;
  if (!Array.isArray(value)) return <div className="space-y-1">{header}<Wrong value={value} expected="a list" /></div>;
  return (
    <div className="space-y-1">
      {header}
      <details open={open} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)} className="rounded border-l-2 pl-3">
        <summary className="cursor-pointer text-xs text-muted-foreground">{value.length} item{value.length === 1 ? "" : "s"}</summary>
        {open && (
          <div className="mt-2 space-y-3">
            {value.map((_, i) => (
              <Field key={i} name={`${name}[${i}]`} schema={items} path={[...path, i]} required={false} depth={depth + 1}
                actions={<>
                  <Button type="button" size="sm" variant="ghost" className="h-6 px-1.5" aria-label={`Move ${name} item ${i + 1} up`} disabled={i === 0} onClick={() => change(moveItem(doc, path, i, i - 1))}><ArrowUp /></Button>
                  <Button type="button" size="sm" variant="ghost" className="h-6 px-1.5" aria-label={`Move ${name} item ${i + 1} down`} disabled={i === value.length - 1} onClick={() => change(moveItem(doc, path, i, i + 1))}><ArrowDown /></Button>
                  <Button type="button" size="sm" variant="ghost" className="h-6 px-1.5" aria-label={`Remove ${name} item ${i + 1}`} onClick={() => change(removeAt(doc, [...path, i]))}><X /></Button>
                </>} />
            ))}
            {controlFor(items) === "unsupported"
              ? <p className="text-xs text-muted-foreground">Items use an unsupported schema; add them in YAML.</p>
              : <AddValue schema={items} label="item" add={(item) => change(setAt(doc, [...path, value.length], item))} />}
          </div>
        )}
      </details>
    </div>
  );
}

/** Adds a list item or map entry: containers start empty; scalars need a typed value first. */
function AddValue({ schema, label, add, prefix, disabled }: { schema: Schema; label: string; add: (value: Json) => void; prefix?: ReactNode; disabled?: boolean }) {
  const container = emptyContainer(schema);
  const [text, setText] = useState("");
  const control = controlFor(schema);
  const parsed = control === "enum" ? (text === "" ? null : { ok: true as const, value: schema.enum![Number(text)] as Json }) : parseScalar(schema, text);
  const ok = container !== undefined || (parsed !== null && parsed.ok);
  return (
    <div className="flex flex-wrap items-center gap-2">
      {prefix}
      {container === undefined && control === "enum" && <select className={SELECT} aria-label={`New ${label} value`} value={text} onChange={(e) => setText(e.target.value)}><option value="">Choose…</option>{schema.enum!.map((v, i) => <option key={i} value={String(i)}>{String(v)}</option>)}</select>}
      {container === undefined && control === "boolean" && <select className={SELECT} aria-label={`New ${label} value`} value={text} onChange={(e) => setText(e.target.value)}><option value="">Choose…</option><option>true</option><option>false</option></select>}
      {container === undefined && control !== "enum" && control !== "boolean" && <Input className="h-8 w-56" aria-label={`New ${label} value`} placeholder="value" value={text} onChange={(e) => setText(e.target.value)} />}
      <Button type="button" size="sm" variant="outline" className="h-8" disabled={disabled || !ok} onClick={() => { const next = container ?? (parsed && parsed.ok ? parsed.value : undefined); if (next !== undefined) { add(structuredClone(next)); setText(""); } }}><Plus /> Add {label}</Button>
    </div>
  );
}

const display = (value: Json | undefined) => (value === undefined || value === null ? "" : String(value));

function ScalarControl({ name, schema, path, value, required }: { name: string; schema: Schema; path: Path; value: Json | undefined; required: boolean }) {
  const { doc, change, report } = useForm();
  const control = controlFor(schema);
  const key = keyOf(path);
  const [draft, setDraft] = useState(() => display(value));
  const [seen, setSeen] = useState(value);
  const [error, setError] = useState("");
  if (seen !== value) {
    // An outside edit (list reorder, unset) replaced the value: follow it unless the draft already means it.
    setSeen(value);
    const current = parseScalar(schema, draft);
    if (!(current.ok && current.value === value) && !(value === undefined && draft === "")) { setDraft(display(value)); setError(""); }
  }
  useEffect(() => () => report(key, false), [key, report]);
  const wrongType = value !== undefined && value !== null && (typeof value === "object" || (control === "string" && typeof value !== "string") || (control === "boolean" && typeof value !== "boolean"));
  if (wrongType) return <Wrong value={value} expected={control === "integer" || control === "number" ? "a number" : `a ${control}`} />;
  if (control === "enum") {
    const choices = schema.enum ?? [];
    const index = value === undefined ? "" : String(choices.findIndex((v) => v === value));
    return (
      <select className={SELECT} aria-label={name} value={index} onChange={(e) => change(e.target.value === "" ? removeAt(doc, path) : setAt(doc, path, choices[Number(e.target.value)] as Json))}>
        <option value="">{required ? "Choose a value" : "Not set"}</option>
        {index === "-1" && <option value="-1" disabled>{String(value)} (not allowed)</option>}
        {choices.map((v, i) => <option key={i} value={String(i)}>{v === null ? "null" : String(v)}</option>)}
      </select>
    );
  }
  if (control === "boolean") {
    return (
      <select className={SELECT} aria-label={name} value={value === undefined ? "" : String(value)} onChange={(e) => change(e.target.value === "" ? removeAt(doc, path) : setAt(doc, path, e.target.value === "true"))}>
        <option value="">{required ? "Choose a value" : "Not set"}</option><option>true</option><option>false</option>
      </select>
    );
  }
  const apply = (text: string) => {
    setDraft(text);
    if (text === "" && control !== "string") {
      setError(""); report(key, false);
      if (value !== undefined) change(removeAt(doc, path)); // an emptied number is unset, never 0
      return;
    }
    if (text === "" && control === "string" && value === undefined) { setError(""); report(key, false); return; }
    const parsed = parseScalar(schema, text);
    if (parsed.ok) { setError(""); report(key, false); change(setAt(doc, path, parsed.value)); }
    else { setError(parsed.message); report(key, true); }
  };
  return (
    <div className="space-y-1">
      <Input className="h-8" aria-label={name} value={draft} inputMode={control === "integer" || control === "number" ? "decimal" : undefined}
        placeholder={value === undefined ? "Not set" : ""} onChange={(e) => apply(e.target.value)} />
      {error && <p className="text-xs text-destructive">Not applied: {error}</p>}
    </div>
  );
}

export function IssueSummary({ issues }: { issues: Issue[] }) {
  if (!issues.length) return <p className="text-xs text-muted-foreground">No declared-constraint problems found. Kubernetes validates everything again during review.</p>;
  return (
    <div className="space-y-1 rounded border border-amber-500/40 p-2" role="status">
      <p className="text-xs font-medium text-amber-300">{issues.length >= 200 ? "200+" : issues.length} declared-constraint problem{issues.length === 1 ? "" : "s"} (advisory; Kubernetes decides during review)</p>
      <ul className="max-h-32 overflow-auto font-mono text-[11px]">{issues.map((i) => <li key={i.path + i.message}>{i.path}: {i.message}</li>)}</ul>
    </div>
  );
}

"use client";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { DraftInputs, InputSchema } from "./inputs";

export function RunInputs({ schema, draft, disabled, change }: { schema: InputSchema; draft: DraftInputs; disabled: boolean; change: (draft: DraftInputs) => void }) {
  if (Object.keys(schema.variables).length === 0) return null;
  return <div className="space-y-3 rounded border p-3"><h3 className="font-medium">Run inputs</h3>
    <p className="text-xs text-muted-foreground">Use non-secret values. Resolved target parameters appear in reviews and history. Editing an input clears the current review; execution uses the values frozen in that review.</p>
    <div className="grid gap-3 sm:grid-cols-2">{Object.entries(schema.variables).map(([name, variable]) => {
      const id = `workflow-input-${name}`;
      const value = Object.hasOwn(draft, name) ? draft[name] : "";
      const choices = variable.enum ?? [true, false];
      return <div key={name} className="space-y-1 text-sm"><label htmlFor={id}>{variable.label ?? name}{variable.required ? " (required)" : " (optional)"}</label>
        {variable.enum || variable.type === "boolean" ? <select id={id} className="h-9 w-full rounded border bg-background px-2" disabled={disabled} value={Object.hasOwn(draft, name) ? String(choices.findIndex((v) => String(v) === value) + 1) : ""} onChange={(e) => { const next = { ...draft }; if (e.target.value === "") delete next[name]; else next[name] = String(choices[Number(e.target.value) - 1]); change(next); }}><option value="">{variable.required ? "Choose a value" : "Use default"}</option>{choices.map((option, index) => <option key={`${typeof option}:${option}`} value={String(index + 1)}>{String(option)}</option>)}</select> : <Input id={id} disabled={disabled} type={variable.type === "integer" ? "number" : "text"} step={variable.type === "integer" ? 1 : undefined} min={variable.minimum} max={variable.maximum} minLength={variable.min_length} maxLength={variable.max_length ?? 253} autoComplete="off" value={value} placeholder={variable.required ? "Required value" : "Use default"} onChange={(e) => change({ ...draft, [name]: e.target.value })} />}
        {variable.description && <p className="text-xs text-muted-foreground">{variable.description}</p>}
        {variable.default !== undefined && <Button type="button" size="sm" variant="ghost" disabled={disabled} onClick={() => change({ ...draft, [name]: String(variable.default) })}>Reset {variable.label ?? name} to default</Button>}
      </div>;
    })}</div>
  </div>;
}

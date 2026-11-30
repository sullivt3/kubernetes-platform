export type InputValue = string | number | boolean;
export type Variable = {
  type: "string" | "integer" | "boolean";
  label?: string;
  description?: string;
  required: boolean;
  default?: InputValue;
  enum?: InputValue[];
  minimum?: number;
  maximum?: number;
  min_length?: number;
  max_length?: number;
};
export type InputSchema = { actions?: string[]; generation: number; variables: Record<string, Variable> };
export type DraftInputs = Record<string, string>;

export function defaultInputs(schema: InputSchema): DraftInputs {
  return Object.fromEntries(Object.entries(schema.variables).filter(([, v]) => v.default !== undefined).map(([name, v]) => [name, String(v.default)]));
}

export function reviewInputs(schema: InputSchema, draft: DraftInputs): Record<string, InputValue> {
  const result: Record<string, InputValue> = {};
  for (const [name, variable] of Object.entries(schema.variables)) {
    const raw = Object.hasOwn(draft, name) ? draft[name] : undefined;
    if (raw === undefined || (raw === "" && variable.type !== "string")) {
      if (variable.required) throw new Error(`Enter ${variable.label ?? name}.`);
      continue;
    }
    let value: InputValue;
    if (variable.type === "integer") {
      if (!/^-?\d+$/.test(raw) || !Number.isSafeInteger(Number(raw)) || Math.abs(Number(raw)) > 1_000_000_000) throw new Error(`Enter a bounded whole number for ${variable.label ?? name}.`);
      value = Number(raw);
      if (value < (variable.minimum ?? -1_000_000_000) || value > (variable.maximum ?? 1_000_000_000)) throw new Error(`Check the range for ${variable.label ?? name}.`);
    } else if (variable.type === "boolean") {
      if (raw !== "true" && raw !== "false") throw new Error(`Choose true or false for ${variable.label ?? name}.`);
      value = raw === "true";
    } else {
      value = raw;
      if (raw.length < (variable.min_length ?? 0) || raw.length > (variable.max_length ?? 253)) throw new Error(`Check the length of ${variable.label ?? name}.`);
    }
    if (variable.enum && !variable.enum.some((option) => option === value)) throw new Error(`Choose an allowed value for ${variable.label ?? name}.`);
    result[name] = value;
  }
  return result;
}

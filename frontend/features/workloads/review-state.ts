import { parseAllDocuments } from "yaml";
import type { ApplyResponse, ExpectedTarget } from "@/lib/api/workloads";

export function applyIntent(clusterId: string, text: string, namespace: string, force: boolean, expected?: ExpectedTarget, editMode: "apply" | "replace" = "apply") {
  return JSON.stringify([clusterId, text, namespace, force, expected?.uid ?? null, expected?.resource_version ?? null, editMode]);
}
export function currentReview(planned: { intent: string; response: ApplyResponse } | null, intent: string, now: number) {
  return Boolean(planned && planned.intent === intent && planned.response.ok && planned.response.review_id && planned.response.expires_at && Date.parse(planned.response.expires_at) > now);
}
export function containsSecret(text: string) {
  try {
    const seen = new WeakSet<object>();
    const inspect = (value: unknown, depth = 0): boolean => {
      if (!value || typeof value !== "object") return false;
      if (depth > 32 || seen.has(value)) return true;
      seen.add(value);
      const object = value as { kind?: string; items?: unknown[] };
      return object.kind === "Secret" || (Array.isArray(object.items) && object.items.some((item) => inspect(item, depth + 1)));
    };
    return parseAllDocuments(text).some((document) => document.errors.length > 0 || inspect(document.toJS()));
  } catch { return true; } // No raw export for a manifest we could not classify.
}

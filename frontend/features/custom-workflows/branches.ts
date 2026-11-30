import type { InputValue } from "./inputs";

export type Predicate = { input?: string; step?: string; field?: string; operator: "eq" | "ne" | "gt" | "gte" | "lt" | "lte"; value: InputValue };
export type Condition = Predicate | { all: Predicate[] } | { any: Predicate[] };
export type Execution = { operation_status: string | null; steps: { id: string; position: number; state: "not_started" | "pending" | "completed" | "skipped"; decision: boolean | null; result: Record<string, InputValue> | null }[] };

export function conditionText(condition: Condition): string {
  if ("all" in condition) return condition.all.map(conditionText).join(" AND ");
  if ("any" in condition) return condition.any.map(conditionText).join(" OR ");
  const operators = { eq: "equals", ne: "does not equal", gt: "is greater than", gte: "is at least", lt: "is less than", lte: "is at most" };
  return `${condition.input !== undefined ? `input ${condition.input}` : `${condition.step}.${condition.field}`} ${operators[condition.operator]} ${JSON.stringify(condition.value)}`;
}

export function executionLabel(state: Execution["steps"][number]["state"], status: string | null): string {
  if (state === "completed") return "Completed";
  if (state === "skipped") return "Skipped · condition false";
  if (status === "cancelled") return state === "pending" ? "Cancelled before completion" : "Not reached · cancelled";
  if (status === "failed") return state === "pending" ? "Failed or interrupted" : "Not reached · earlier failure";
  return state === "pending" ? "Decision recorded · action pending" : "Not started";
}

export const BRANCH_TEMPLATE = `variables:
  deploy:
    type: boolean
    default: true
  namespace:
    type: string
    default: default
  target:
    type: string
    label: Deployment name
    required: true
  replicas:
    type: integer
    default: 1
    minimum: 0
    maximum: 10
steps:
  - id: health
    action: cluster.check
  - id: deploy
    action: resource.scale
    kind: Deployment
    namespace: "\${{ inputs.namespace }}"
    name: "\${{ inputs.target }}"
    replicas: "\${{ inputs.replicas }}"
    when:
      all:
        - input: deploy
          value: true
        - step: health
          field: ready_nodes
          operator: gte
          value: 2
  - id: ready
    action: resource.wait
    namespace: "\${{ inputs.namespace }}"
    name: "\${{ inputs.target }}"
    when:
      step: deploy
      field: status
      value: completed
  - id: unchanged
    action: cluster.check
    when:
      step: deploy
      field: status
      value: skipped
`;

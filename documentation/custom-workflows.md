# Custom workflows

Open **Operations → Custom workflows** and select a cluster. Organization
administrators can create, edit and delete reusable definitions. Cluster writers
can review and run them; readers can inspect the inventory and operation history.
Apply migration `0015` and restart API/worker when deploying this feature.

A definition is bounded YAML with 1–20 ordered steps. For example:

```yaml
steps:
  - action: cluster.check
  - action: resource.scale
    kind: Deployment
    namespace: default
    name: my-app
    replicas: 2
  - action: resource.restart
    kind: Deployment
    namespace: default
    name: my-app
  - action: resource.wait
    kind: Deployment
    namespace: default
    name: my-app
    timeout_seconds: 120
```

`cluster.check` requires a ready API and Ready nodes. Scaling supports Deployments
and StatefulSets, with 0–1,000 replicas. Restart supports Deployments. Readiness
waits support Deployments, StatefulSets, DaemonSets, Pods and Jobs, using observed
generation/replica readiness, Pod readiness/completion or Job completion as
appropriate. Waits accept 1–600 seconds and retain their original start time
across retry. Definition YAML is capped at 128 KiB. Shell commands, scripts,
credentials, arbitrary API paths, expressions, branching, scheduling and arbitrary
manifest execution remain outside the action catalog. Typed parameter variables
are supported as described below.

Definitions and immutable run payloads are encrypted with platform secret keys.
Full definition YAML requires explicit audited reveal; it stays outside shared
query caches. Inventory exposes name, generation and step count. Reviews expose
only the supported action parameters, never arbitrary workload YAML. Saving a
new generation or deleting a definition invalidates pending reviews and stops
further actions by an active run. Already accepted changes remain.

A run review dry-runs mutations and binds definition generation, target UID and
mutation content. Admission that changes fields beyond the bounded action is
refused; a changed admission outcome at execution stops later steps while retaining
the write already accepted. Status-only controller changes are tolerated; other changes
require a new review. Multiple steps against the same object are planned in
sequence. Confirmation requires typing the workflow name. Reviews expire after
15 minutes before starting; an approved started operation retains its approval
for recovery while permissions and target state are rechecked.

Runs use the existing operation engine with one checkpoint per step, cluster
exclusivity, cancellation, retry and live operation history. The worker resolves
the original user's current database memberships before each action and wait
iteration. Disabled users, permission loss, template edits and identity changes
stop further work. Mutations use resource versions and per-step markers to
recognize an interrupted accepted write when its reviewed content still matches.
Controller content changes can make recovery fail closed, requiring a fresh review.

This is a sequence, not a transaction: failed/cancelled runs retain completed
changes and never automatically undo earlier steps. Cancellation cannot retract
requests already accepted by Kubernetes. Workload acceptance is distinct from
readiness; include a wait step when that is required.

Local tests exercise the real operation executor with a simulated Kubernetes API.
The current project handoff records the separate Fedora/browser validation and
its limits. Third-party workloads and providers require their own validation.

## Typed run variables

The workflow editor offers **Use variable example** when creating a definition.
Declare variables alongside `steps`, then use `${{ inputs.name }}` in supported
parameters. For example:

```yaml
variables:
  namespace:
    type: string
    default: default
    enum: [default, staging]
  target:
    type: string
    label: Deployment name
    required: true
    min_length: 1
    max_length: 253
  replicas:
    type: integer
    default: 2
    minimum: 0
    maximum: 10
  wait_seconds:
    type: integer
    default: 120
    minimum: 1
    maximum: 600
steps:
  - action: resource.scale
    kind: Deployment
    namespace: "${{ inputs.namespace }}"
    name: "${{ inputs.target }}"
    replicas: "${{ inputs.replicas }}"
  - action: resource.wait
    kind: Deployment
    namespace: "${{ inputs.namespace }}"
    name: "${{ inputs.target }}"
    timeout_seconds: "${{ inputs.wait_seconds }}"
```

Variables support strict `string`, `integer` and `boolean` types. Declare up to 32,
with lowercase names beginning with a letter and containing letters, digits or
underscores, at most 32 characters. Every declaration must be referenced. Labels
and descriptions are optional. Integers accept `minimum`/`maximum`; strings accept
`min_length`/`max_length`; all types accept a distinct, same-type `enum` of up to
32 choices. Input strings are capped at 253 characters; integers at ±1,000,000,000.
Action-specific limits still apply: replicas 0–1,000 and timeouts 1–600 seconds.
Duplicate YAML keys, null values, objects, lists and implicit type coercion are refused.

A declaration without a default is required.
A default makes an input optional; explicit `required: true` cannot have a default,
and explicit `required: false` needs a default. Defaults must satisfy declared
constraints and their step parameters. `0`, `false` and an allowed empty string
remain real defaults, not missing values. Omitted optional inputs use their saved
defaults. Empty strings are supplied string values and must pass length/naming checks.

Only `namespace`, `name`, `replicas` and `timeout_seconds` accept references.
Actions and resource kinds remain fixed. References can fill only parameters that
the chosen action actually uses; a restart cannot declare a replica-count input. Whole-value references preserve their
primitive type: a replica count must reference an integer, not a numeric string or
boolean. Embedded references are supported in resource names/namespaces; booleans
render as lowercase `true`/`false` and integers as decimal text. For example,
`name: "api-${{ inputs.canary }}"` with a boolean `canary` input selects `api-true`
or `api-false`. The resulting name must still satisfy Kubernetes naming rules.

Substitution is a single bounded data operation. Expressions, field access beyond
`inputs.name`, filters, calls, recursion, environment lookups and shell expansion
are not supported. There is no new command or arbitrary API execution capability.
**Inputs are non-secret:** the current actions do not consume credentials, so secret
input types/flags are refused. Do not place tokens/passwords in labels, defaults,
input values or workflow definitions. Resolved target names and numeric action
parameters appear in reviews and run history. Adding credential-bearing actions
requires a separately designed encrypted secret-input/reference mechanism.

Selecting a workflow as a writer loads its input schema through an audited,
no-store `POST /clusters/{cluster_id}/custom-workflows/{workflow_id}/inputs`.
The dynamic form supplies defaults, enums, boolean choices and numeric/string
constraints. Input schemas and draft values stay in component state, outside
shared query caches and browser storage. Readers see inventory/history without
loading schemas or mutation controls. Full YAML retains its explicit reveal gate.

For API callers, send the loaded generation with review inputs:

```json
{"generation": 3, "inputs": {"target": "my-app", "replicas": 2}}
```

`POST .../{workflow_id}/review` validates inputs and resolves concrete steps before
planning targets and dry-running mutations. The encrypted immutable payload stores
both the resolved input map and the resolved steps. Public reviews/history contain
only input names and the existing bounded step summaries. A changed generation
requires loading the schema again. Workflow runs accept only the review ID and
typed confirmation; supplying replacement inputs at `/run` is rejected.

Changing any form input clears the displayed review/confirmation. Edits after a
run is queued do not affect that operation. Worker execution and retries use the
encrypted resolved plan, never resolve new values or read updated defaults. Existing
identity/content guards, step checkpoints, permission revocation, cancellation and
sequence recovery still apply. Workflows without variables remain compatible with
empty-body review requests. No database migration beyond `0019` is needed; restart
API/worker and refresh the frontend when deploying.

Branching, scheduling, additional actions and secret inputs are separate extensions.

## Typed-variable validation — 2026-11-30

The combined input/workflow/Command Center/schema suite passed 124 checks. A final
34-case input run passed after tightening references to action-used parameters.
Coverage includes strict types/bounds/enums, malformed/unknown/injected references,
zero/false defaults and encrypted JSON roundtrips, missing/default/generation
handling, immutable resolved plans, run override rejection, recovery without
re-resolving inputs, no repeated accepted writes and queued permission revocation.

All 40 frontend tests, type/lint checks, backend Ruff/format, full Mypy (186 files)
and strict changed-module checks (5 files) passed. Both production Docker builds
passed, and packaged workflow source hashes matched the final checkout.

A real Keycloak/browser test created a parameterized workflow and exercised form
defaults, integer validation, boolean target selection, input-edit review invalidation,
typed confirmation and all three worker steps on disposable Fedora Deployments.
Changing a draft to two replicas after submission left the reviewed target at one;
the unselected Deployment stayed at zero. Viewer schema requests returned 403 and
run controls were hidden. Test definitions and the dedicated namespace were removed
with normal UID-guarded deletion. Both Fedora nodes and all 17 original active pods
remained Ready. No finalizers, user workloads or host settings were changed.

This is bounded local integration evidence; broader workflows, HA deployments and
future actions need their own validation. Implementation was validated locally
before the user authorized publication.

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

`cluster.check` requires a ready API and Ready nodes. Reviewed `resource.rollout_undo`
restores an explicit previous Deployment revision and verifies its rollout (see below).
Reviewed `resource.set_image` updates one regular Deployment container and verifies
readiness. Scaling supports Deployments
and StatefulSets, with 0–1,000 replicas. Restart supports Deployments. Readiness
waits support Deployments, StatefulSets, DaemonSets, Pods and Jobs, using observed
generation/replica readiness, Pod readiness/completion or Job completion as
appropriate. Waits accept 1–600 seconds and retain their original start time
across retry. Definition YAML is capped at 128 KiB. Shell commands, scripts,
credentials, arbitrary API paths, expressions and arbitrary
manifest execution remain outside the action catalog. Typed parameter variables
and conditional branches are supported as described below. Administrators can also
approve recurring daily/weekly schedules.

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

Only `namespace`, `name`, `replicas`, `revision`, `container`, `image` and
`timeout_seconds` accept references.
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

Additional actions and secret inputs remain separate extensions.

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

## Conditional branches

The editor offers **Use branch example**. Steps still run in document order, but
an optional `when` selects whether an action runs. Explicit IDs let later conditions
reference results; omitted IDs become `step-1`, `step-2`, and so on. IDs are unique,
begin with a lowercase letter and contain lowercase letters, digits, underscores
or hyphens, up to 32 characters. References must point strictly backwards: forward
references, self-references, cycles and loops are refused.

```yaml
variables:
  deploy:
    type: boolean
    default: true
steps:
  - id: health
    action: cluster.check
  - id: primary
    action: resource.scale
    namespace: default
    name: my-app
    replicas: 2
    when:
      all:
        - input: deploy
          value: true
        - step: health
          field: ready_nodes
          operator: gte
          value: 2
  - id: alternative
    action: cluster.check
    when:
      step: primary
      field: status
      value: skipped
  - id: ready
    action: resource.wait
    namespace: default
    name: my-app
    timeout_seconds: 120
    when:
      step: primary
      field: status
      value: completed
```

A predicate has exactly one `input` or `step` source and a literal `value`.
Step sources require `field`; input sources do not take one. `operator` defaults
to `eq`; `ne` is also supported for every scalar type. Integer sources additionally
support `gt`, `gte`, `lt` and `lte`. Constants must have the source's exact type:
booleans are not integers and numeric strings are not numbers. Conditions accept a
single predicate or a flat `all`/`any` list of 1–8 predicates. Nested combinations,
expressions, scripts, calls, interpolation and access to arbitrary object fields
are refused. A declared input used only in a condition still counts as referenced.
All inputs and resolved action parameters are validated before review, including
parameters of actions that will be skipped.

Successful actions expose only these results:

| Source action | Fields |
|---|---|
| Every step | `status`: `completed` or `skipped` |
| `cluster.check` | `ready_nodes`: positive integer; the API and every observed node must be Ready |
| `resource.scale`, `resource.restart` | `accepted`: boolean `true`; this does not imply workload readiness |
| `resource.wait` | `ready`: boolean `true` |
| `resource.rollout_undo`, `resource.set_image` | `accepted` and `ready`: boolean `true`, only after rollout verification |

A skipped producer exposes only `status`. Comparing one of its missing result
fields evaluates false, including `ne`; use `status == skipped` for an else path.
A failed action stops the operation. There is no catch-failure branch or automatic
rollback. Cancellation also stops further work, while already accepted writes
remain. Later unconditional steps form a join of the earlier conditional paths.

### Review and recovery

Review freezes inputs and conditions and dry-runs every reachable mutation variant,
including alternative paths and joins that touch the same resource. Runtime node
counts can change between review and execution, so review covers both feasible
outcomes rather than assuming the current count. Repeated/complementary conditions
over the same result retain their correlations; impossible combinations are not
presented as execution paths. Input-only conditions are resolved at review.
An action that is definitely skipped does not require its target to exist.

The review UI shows the number of possible paths, each predicate and whether a
step will run, will skip or depends on runtime results. Typed confirmation approves
those reviewed paths. Unreviewed paths fail closed. Existing target UID/content,
admission, definition generation and current permission checks still apply.

Before an action starts, its chosen branch is durably journaled. Completed and
skipped results are journaled too. Retry uses that decision and the original
successful results without reevaluating a changed input or node count. Skipped
steps are real operation checkpoints, remain skipped during retry and contribute
to progress. Interrupted accepted writes use the existing per-step marker/content
recovery guards. History displays decisions, completed/skipped results and
failed/interrupted or unreached steps. Final counts distinguish completed actions
from skipped steps, including recovery after the final checkpoint.

The existing 20-step/128 KiB definition limits apply. Review allows at most 32
possible execution paths, 128 symbolic condition regions, 128 mutation dry runs
and a 4 MiB cleartext plan before encryption. Planning has a 30-second budget
checked between operations; an in-flight API call retains its own timeout.
Exceeding a limit requires simplifying the workflow. Branching does not add
parallel execution or loosen the action catalog.

Conditions, their literal constants and allowlisted results appear in reviews and
history and must be non-secret. Full definitions, frozen input maps and mutation
payloads remain encrypted. Readers retain scoped history access; loading schemas
and running workflows still require write access. No new database migration is
needed; head remains `0019`. Restart API/worker and update the frontend to deploy.

## Branching validation — 2026-11-30

The combined branching/input/workflow/Command Center/orchestration/migration suite
passed 178 checks, including 28 branching/recovery cases. Coverage includes strict
condition validation, skipped-source comparisons, both runtime outcomes, correlated
conditions, alternate mutations and joins, bounded plans, target drift, definition
changes, cancellation, durable decisions, accepted-write recovery, skipped checkpoint
retry and final-result recovery. All 43 frontend tests, frontend type/lint,
backend Ruff/format, full Mypy (188 files) and strict changed-module checks
(10 files) passed. Both production Docker builds passed and packaged source matched.

Real Keycloak/browser/Fedora validation reviewed two node-count paths, executed the
primary path, recorded the skipped alternative, deliberately failed a fixture's
readiness wait and completed it on retry after repairing only the fixture probe.
Earlier checkpoint timestamps and attempt counts stayed unchanged. A second run
selected the else path and common join; changing the form after submission did not
change the frozen input or selected branch. Viewer history/results were readable,
while input-schema requests returned 403 and run controls stayed hidden.

Test definitions and the UID-bound namespace were removed normally. Both Fedora
nodes and all 17 original active pods remained Ready. No host configuration or user
workloads were changed. Evidence is local integration coverage, not certification
of broader providers, HA deployments or future actions. Scheduling was implemented subsequently as described below; additional actions
have not started. Both milestones were validated locally before publication was authorized.

## Recurring schedules

In **Operations → Custom workflows**, select a workflow and choose the inputs for
its recurring runs. Click **Review workflow run** to inspect all reachable actions
and branches. In **Recurring schedule**, choose a local run time, IANA timezone and
one or more weekdays (all seven for daily runs). Acknowledge recurring mutation
authority, click **Review recurring schedule**, and type the workflow name to
**Enable recurring schedule**. Only current organization administrators with
cluster write access can approve or replace schedules. Readers can inspect schedule
state; operators cannot approve, replace or pause schedules.

Each workflow has one schedule. Approval binds the current definition generation,
frozen input values and the exact UIDs of all reachable resource targets. This is
explicit ongoing authority, separate from the original 15-minute manual review.
The original review must be fresh, unused and authored by the approving administrator;
a review already used for scheduling cannot approve another schedule. Input changes
after approval do not change future runs. A new review and typed approval are
required to replace settings, change inputs or resume after pausing.

At each occurrence, a tracked operation first rechecks the approving user's current
database membership, administrator/write permissions, account status, workflow
generation and cluster availability. It resolves the frozen inputs against that
same generation, builds a fresh plan and dry-runs every reachable mutation. Current
resource content may have changed since approval: this policy deliberately allows
the same bounded actions against the same target identities after fresh dry runs.
A deleted/recreated target is refused even if its name is unchanged. All manual
mutation UID/content/admission checks apply within the newly reviewed run.

The immutable per-occurrence review and branch journal support normal operation
recovery. Retry reuses that run's reviewed content and decisions; it does not start
another occurrence or resolve new inputs. Recovery of a prepared occurrence retains
the original review, including a crash between persisting it and checkpointing the
preparation step. Existing identity checks, cancellation and accepted-write guards
still apply. Permissions and schedule revision/enabled state are checked before
actions and during waits. Disabled accounts or revoked administrator authority stop
further actions. Changes already accepted remain; this is not a transaction.

**Pause schedule** revokes further actions for the current revision and clears the
next occurrence. Replacing/reapproving also invalidates operations using the old
revision. Editing a workflow stops further actions and requires schedule reapproval;
deleting it removes the schedule. The scheduler marks invalid approvals as requiring
reapproval when it next observes them. A failed or cancelled occurrence remains
visible in Operations; otherwise-valid recurring authority remains enabled for later
slots. Inspect failures and pause the schedule before troubleshooting if further
recurring actions are unwanted. A replaced target needs a new reviewed approval.

### Time, missed runs and concurrency

- Schedules use an explicit IANA timezone and ISO weekdays (Monday = 1 through
  Sunday = 7). The UI offers searchable timezone choices. Timezone data is packaged
  with the backend for hosts without an operating-system timezone database.
- Spring-forward local times that do not exist are skipped. Autumn repeated local
  times run only at their first occurrence, never twice.
- Celery beat requests a scan every 30 seconds. A durable UTC next-occurrence cursor,
  row locks and occurrence idempotency keys prevent duplicate submission. Cluster
  operation exclusivity is also enforced by the database.
- An occurrence more than two minutes late is skipped. Queued operations without
  a prepared run review also refuse to start outside that two-minute window.
  Already prepared runs can recover under their original reviewed authority.
- A slot occupied by another active cluster operation is skipped. No overlap,
  backlog, catch-up burst or deferred retry of a busy slot is scheduled. After an
  outage the cursor advances to the next future occurrence.
- A broker failure leaves an already committed operation available for normal
  recovery. It does not create a second occurrence. Its unprepared start deadline
  still applies. A failed run's retry is explicit through Operations.

The section shows the next run in the browser's local timezone, the configured
schedule timezone, observation and last operation/status. Run history identifies
scheduled runs and displays the same safe branch results as manual runs. Rule and
status metadata are public to scoped readers; frozen inputs and approved target
bindings are encrypted and never returned by the schedule endpoint.

Apply migration **0020**, install backend dependencies (including `tzdata`), restart
API, Celery worker and beat, and update the frontend. The periodic task is
`workflows.schedule`. Every worker and API process must run matching code. No
external scheduler or new infrastructure service is required.

API endpoints under `/clusters/{cluster_id}/custom-workflows/{workflow_id}`:

- `GET /schedule`: scoped schedule metadata or `null`.
- `POST /schedule`: fresh `review_id`, expected `revision` (0 when absent),
  `rule: {timezone, time, weekdays}`, typed `confirm`, and explicit
  `acknowledge_recurring_mutations: true`.
- `POST /schedule/pause`: expected `revision`. Concurrent stale settings are
  refused; reload before approving or pausing again.

This slice supports daily/weekly wall-clock schedules. Arbitrary cron expressions,
sub-minute intervals, catch-up policies, parallel runs, additional actions and
secret inputs are outside its supported scope.

## Scheduling validation — 2026-11-30

All 31 final scheduling/schema checks passed. They cover DST gaps/folds, non-hour
UTC offsets, weekday selection, strict rules, fresh recurring authority independent
of expired manual reviews, frozen encrypted inputs/target identities, per-occurrence
planning, concurrent duplicate ticks, busy/missed slots, queued start deadlines,
broker recovery, pause/reapproval, edits/deletion, target replacement, disabled
accounts, administrator revocation and retry across a persisted-review/checkpoint
gap. The combined run also passed all 178 shared workflow/input/branching/Command
Center/orchestration/schema regression cases. Frontend type/lint and all 43 tests
passed; backend Ruff/format, full Mypy (189 files) and scheduling Mypy with untyped bodies
checked passed. Both production Docker builds passed and packaged source matched
the checkout.

A real Keycloak/browser/Fedora drill approved a UTC daily schedule through the UI
and waited for the actual Celery beat occurrence. The worker prepared a fresh
review, completed the selected scale/readiness path and recorded the skipped else
branch. Changing the form after approval left the scheduled replica count frozen
at one. Pause cleared the next occurrence; resuming required a fresh review and
explicit typed approval. Viewer/operator sessions could inspect schedule state but
had no approval controls and received 403 when attempting to pause. Test definitions
and their schedule were removed; the dedicated namespace used UID-guarded normal
deletion. Both Fedora nodes and all 17 original active pods remained Ready. The final local
API/worker/beat and UI run matching code. No user workloads or host configuration
were changed.

Evidence remains in ignored `.tools/scheduling-validation/`. These checks cover
this local supported configuration; broader provider/HA certification remains
separate. The user authorized committing and pushing branching and scheduling
after this validation.

## Reviewed Deployment rollout undo

Use **Use rollout undo example** when creating a workflow. It declares namespace,
Deployment name, explicit revision and readiness timeout inputs. In the run form,
**Choose a retained Deployment revision** provides searchable namespace, Deployment
and revision lists. Click **Load Deployment revisions** after selecting the target;
choose a distinct older revision. The numeric input also accepts an explicit
revision. Changing inputs clears the review. Review the target and revision, then
type the workflow name to execute.

```yaml
steps:
  - id: restore
    action: resource.rollout_undo
    kind: Deployment
    namespace: default
    name: my-app
    revision: 2
    timeout_seconds: 120
```

The action supports Deployments only. `revision` is required, strictly an integer
from 1 to 1,000,000,000, and may use a whole integer input reference. There is no
implicit latest/previous revision and revision zero is refused. Timeout is 1–600
seconds and also supports an integer input reference. `replicas` overrides are
refused for this action. The target must be unpaused and have a controller-recorded
current revision greater than the requested one.

Review reads retained ReplicaSets controlled by that exact Deployment UID. It
rejects missing/deleting history, duplicate revision numbers, foreign ownership,
a current/future revision or a template already matching the Deployment. The
namespace ReplicaSet list is bounded at 1,000 objects; a partial/paginated inventory
is refused rather than selecting from incomplete history. History lookup exposes
revision numbers, ReplicaSet names and eligibility, never raw pod templates,
container environments, change-cause annotations or workload YAML. It requires
cluster write access and is audited; viewers cannot use it.

The encrypted review binds Deployment UID/content, source ReplicaSet UID,
controller ownership, exact revision and normalized pod-template hash. The desired
change replaces `.spec.template` with the reviewed historical template, removing
the controller's `pod-template-hash` label. Replica count, selector, strategy and
other Deployment fields remain as reviewed. Normal server-side dry run/admission
checks run during review and again before the conditional write. Source history
is rechecked before acceptance. Recreated or edited history requires a new review.
Raw templates, including any literal environment values, remain encrypted.

New workflow mutation plans use fingerprint version 3, which tolerates only the
Deployment controller's top-level revision annotation in addition to existing
server-managed noise. Execution preserves its current value instead of overwriting
it with the reviewed counter. All other content and UID guards remain. Existing
version-2 plans retain their original validation; unversioned older plans still
require a fresh review. Shared reviewed Command Center mutations use the same
helper and compatibility rules.

Acceptance is followed by mandatory rollout verification in the same workflow
step. The controller must observe the accepted generation; failure conditions
from the previous generation are ignored while waiting for that observation.
The desired replicas must be updated and available, with old replicas terminated.
An observed progress-deadline failure, pause, content drift, deletion/replacement
or timeout fails the action. Permission, definition and schedule guards continue
during the wait. The wait's original start time persists across retry.

A timeout or cancellation after acceptance leaves the restored template in place.
Retry recognizes the exact accepted marker/content and resumes verification rather
than selecting history or writing another undo. This matters because Kubernetes
can renumber the source ReplicaSet to a new current revision during rollback.
See the [Kubernetes revision annotation reference](https://kubernetes.io/docs/reference/labels-annotations-taints/#deployment-kubernetes-io-revision)
and [rollout undo reference](https://kubernetes.io/docs/reference/kubectl/generated/kubectl_rollout/kubectl_rollout_undo/).
A retry can report success once the reviewed rollout is Ready; it cannot overwrite
a concurrent edit. Branches can use `restore.accepted`, `restore.ready` or its
completed/skipped status. Failed rollback actions stop the run and do not select
a catch-failure branch. A static false branch does not fetch history.

Scheduling uses the same action under existing explicit recurring approval. Its
approved bindings include the source ReplicaSet UID and template hash as well as
the Deployment UID. A future occurrence must not silently follow a different
ReplicaSet/template under the same revision number. Since rollback advances history,
the original revision may no longer exist afterward: such a future run fails and
needs a new reviewed approval. Schedules do not continuously pin a Deployment to
an old revision; coordinate with external workload controllers before approving.

No database migration is needed; head stays `0020`. Restart API/worker and update
the frontend. The bounded catalog adds this one action; other workflow actions and
additional remediation runbooks still require separate selection.

The history helper uses audited, no-store
`POST /clusters/{cluster_id}/custom-workflows/deployment-history` with
`{namespace, name}`. Input-schema responses also include the action names so the
UI can offer this helper without revealing full workflow YAML.

## Rollout undo validation — 2026-11-30

The final rollback/schema suite passed 37 checks. It covers strict revisions and
typed references, private review/history data, foreign/missing/ambiguous/deleting
history, UID/owner/revision/template drift, admission refusal, target content drift,
partial history, readiness/old replica termination, progress failure, stale previous
generation failures, cancellation after acceptance, retry through controller revision
renumbering, branch joins/static skips, recurring source bindings and current roles.
The combined run also passed 250 shared workflow/branching/input/scheduling/Command
Center mutation/orchestration/schema regressions (schema coverage overlaps).
All 43 frontend tests, frontend type/lint, backend Ruff/format, full Mypy (190 files)
and final rollout-module checks with untyped bodies checked passed. Both production
images built and packaged source hashes matched the checkout.

Real Keycloak/browser/Fedora validation created two healthy revisions of an owned
Deployment, selected revision 1 through searchable lists, reviewed the exact target
and required typed confirmation. A deliberate one-second readiness timeout failed
after the historical template was accepted. Once its pods became Ready, retry
completed without changing the accepted marker/content or issuing a second undo.
Kubernetes had renumbered that source ReplicaSet and Deployment to revision 3;
replicas remained one. The history picker refreshed to the new current revision.
Viewer lookup returned 403 with run controls hidden; an operator could inspect
safe history and see the writer controls.

Definitions and the UID-owned namespace were deleted normally. Both Fedora nodes
and all 17 original active pods remained Ready; local API/worker/beat/UI and data
services were healthy afterward. No user workloads or host settings were changed.
Ignored evidence is in `.tools/rollout-undo-validation/`. This is local integration
evidence, not provider/HA certification. The user authorized committing and pushing
this feature after validation; later roadmap items have not started.

## Reviewed Deployment image updates

Select **Use image update example** when creating a custom workflow. Set the target
through the searchable namespace and Deployment lists, click **Load Deployment
containers**, and choose one regular container. Enter **New container image** in
Run inputs. Review the before/after image reference and readiness timeout, then type
the workflow name to execute. Editing any run input invalidates the review. Form
changes after submission cannot change an approved run.

```yaml
steps:
  - id: update
    action: resource.set_image
    kind: Deployment
    namespace: default
    name: my-app
    container: api
    image: registry.example.com/team/api:v2
    timeout_seconds: 120
```

The action supports Deployments and exactly one named regular container in
`.spec.template.spec.containers`. It refuses missing/ambiguous names, wildcard
selection, init/ephemeral containers, other workload kinds, replica/revision overrides
and paused Deployments. `container` is a lowercase Kubernetes label name (max 63).
`image` is a bounded ASCII reference (max 253) with an explicit tag and/or lowercase
SHA-256 digest. Examples:

```text
busybox:1.37.0
registry.example.com:5000/team/api:release-2
registry.example.com/team/api@sha256:<64 lowercase hex characters>
registry.example.com/team/api:v2@sha256:<64 lowercase hex characters>
```

Registry hostnames, IPv4 and bracketed IPv6 addresses with optional ports 1–65535
are supported. Repository components are lowercase; tags may contain letters,
digits, underscores, periods and hyphens, up to 128 characters. Registry hostnames
may use uppercase DNS letters. IPv6 zone identifiers, URLs, embedded credentials,
whitespace, shell/expressions, implicit untagged `latest`, other digest algorithms
and malformed digests are refused. `container`, `image` and the 1–600 second timeout
support typed input references, with resolved values checked before review.

Review copies the current Deployment and changes only the selected container's
`image`, plus the existing operation tracking marker. Server-side dry runs bind
admission behavior, Deployment UID and content. Before execution, current identity,
permissions, definition generation and target content are rechecked; resourceVersion
protects the write. Sidecars, init containers, arguments, environment, replicas,
selectors, strategy, service account, pull policy and pull-secret references remain
as reviewed. The review displays safe before/after references for every reachable
branch variant; full templates and literal environment values stay encrypted.

The existing rollout verifier then waits for the controller to observe the new
generation, desired replicas to be updated/available and old replicas to terminate.
Old-generation failure conditions do not immediately fail the new rollout. Observed
rollout failure, content drift, deletion/replacement, timeout, permission loss and
cancellation stop the action, retaining accepted changes. The original wait timer
and accepted marker/content are reused on retry; retry never re-resolves image
inputs or repeats an accepted write. Branches can inspect `accepted`, `ready` and
completed/skipped status. There is no automatic rollback or failure-catching branch.

A matching image reference is safe to rerun: it verifies readiness without changing
the pod template or forcing a new rollout. The normal review/dry run and tracking
marker still apply. This also makes repeated scheduled runs safe. Ongoing schedule
authority freezes the generation, target identity, container and image inputs;
future runs still recheck current administrator authority and create fresh plans.
Schedules never follow a newly edited default image.

The management app does not fetch a registry, prove an image exists or add registry
credentials. Kubernetes pulls images using the Deployment's existing configuration.
A successful dry run is distinct from a successful pull/rollout; inspect workload
pods/events for pull or startup failures. A zero-replica Deployment has no image-pull
proof. Tags can change in the registry and a matching tag does not force a repull;
use a digest when the exact image content must be stable. See the official
[Kubernetes image reference and pull-policy guidance](https://kubernetes.io/docs/concepts/containers/images/).
Changing an image retains the existing pull policy; it does not reset Kubernetes
defaulting based on the new tag.

Writers use audited, no-store
`POST /clusters/{cluster_id}/custom-workflows/deployment-containers` with
`{namespace, name}` to inspect regular container names and bounded current image
references. References outside this supported format are withheld. It returns no
environment, arguments, raw template, init-container inventory or credential values.
Viewers cannot use the lookup or run controls; existing scoped history remains.
Image identifiers and container names are non-secret and appear in reviews/history.

No database migration is needed; head remains `0020`. Restart API/worker and update
the frontend. Later workflow actions, automatic rollback/remediation and other
roadmap capabilities still require separate selection.

## Image-update validation — 2026-11-30

The combined image/workflow/rollback/branching/input/scheduling/Command Center
mutation/orchestration/schema suite passed **345 checks**. Coverage includes explicit
reference formats and strict types, invalid/credential-bearing/expression inputs,
required image substitution, single-container mutation scope, safe before/after
reviews, sidecar/init/pull-setting preservation, missing/ambiguous/paused targets,
UID/content drift, admission refusal, accepted-write timeout/retry, cancellation,
conditional paths/joins, matching-image readiness, repeated schedules and current
role revocation. An initial focused run also passed 57 checks before the final
idempotence/cancellation cases were added.

All 43 frontend tests, frontend type/lint, backend Ruff/format, full Mypy (191 files)
and image/rollout-module checks with untyped bodies checked (2 files) passed.
Production backend/frontend images built and packaged source hashes matched.

Real Keycloak/browser/Fedora validation created a healthy two-container Deployment,
selected namespace/Deployment/container through searchable lists and rejected an
implicit untagged input. The review showed its before/after image references and
was invalidated by a form edit; typed confirmation was required. Updating `api`
from its existing tag to the already cached SHA-256 reference preserved `sidecar`
and every other Deployment spec field. A deliberate one-second wait failed after
acceptance; retry succeeded when the new pod was Ready with the accepted marker,
content and rollout revision unchanged. A post-submission draft edit did not change
the approved image. A second matching-image run passed readiness without creating
a new rollout revision. Viewer lookup returned 403 with writer controls hidden;
operator safe lookup/controls were available.

The definition and UID-owned namespace were removed normally. Both Fedora nodes
and all 17 original active pods remained Ready. Local API/worker/beat/UI and data
services remained healthy. No user workloads or host settings were changed.
Evidence remains in ignored `.tools/image-update-validation/`. This is supported
local integration coverage, not broader provider/HA certification. The user authorized
committing and pushing this milestone after validation; later roadmap items have
not started.

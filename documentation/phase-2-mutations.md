# Phase 2 reviewed edits and mutation safeguards

**Step 3 complete:** P2-02a–02d verified against baseline `3971ea6`. Step 2 was committed and
pushed before this work. Thomas subsequently authorized committing and publishing Step 3; see Git history for the milestone commit. Guided forms, generic
explorer delivery and live workload qualification retain their later plan steps.

## Two mutation contracts

**YAML is an approved proposal.** A server dry run issues a five-minute, actor-bound
review. Execution requires that review, the exact intent and typed `APPLY`.
**Short actions are direct authenticated requests.** Scale, restart, rollback,
CronJob trigger/suspend and delete retain their existing API routes and synchronous
auditing; they now require the observed target UID/resourceVersion. Their UI
confirmations are intent prompts, not stored grants or claims of a Kubernetes dry
run. Long-running infrastructure/workflow operations keep their existing engine.

All paths still enforce platform membership/project permissions, Kubernetes RBAC,
admission and reserved-runtime restrictions. A discovery verb is not authority.
Viewers cannot mutate/reveal/exec. UI disabling supplements independent server
checks; it cannot replace them.

## YAML usage and wire contract

1. Edit/import YAML and select the default namespace. File imports are limited to
   2 MiB; the server also enforces 2,000,000 characters, UTF-8 bytes, 50 documents/
   expanded objects, bounded nesting/expansion and duplicate-target rejection.
2. Choose **Dry run & diff**. The API validates every supported object before issuing
   a review. The preview lists add/change/remove **field paths**, not scalar values
   or raw admission errors. Read the intended values in your editor.
3. Resolve validation, immutable-field, permission and ownership conflicts. Force
   defaults off. An explicit ownership override requires selecting it, typing
   `TAKE OWNERSHIP` and obtaining a new review; it cannot bypass identity/RBAC checks.
4. Choose **Apply**, inspect the confirmation and type `APPLY`. Every new opening
   starts with empty confirmation input, including after success or expiry.
5. Inspect per-object execution results. They distinguish applied, unchanged,
   rejected, unknown outcome and skipped; never assume a batch is atomic.

`POST /api/v1/clusters/{id}/apply` retains its path. Review example:

```json
{
  "manifest": "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: demo\ndata:\n  mode: example\n",
  "namespace": "default",
  "dry_run": true,
  "force_conflicts": false
}
```

A successful response adds `review_id` and `expires_at` to `dry_run`, `ok` and
`results`. To execute, send the **same** manifest/default namespace/force flag and
optional editor `expected_target`, plus `dry_run: false`, that `review_id` and
`confirm: "APPLY"`. To request force during review, add
`force_confirmation: "TAKE OWNERSHIP"`. An existing-object editor supplies:

```json
{"expected_target": {"uid": "observed-object-uid", "resource_version": "observed-version"}}
```

Do not invent versions: obtain them from detail `object.metadata.uid` and
`object.metadata.resourceVersion`. The browser invalidates its proposal on text,
namespace, cluster, force or live editor-identity/version changes, or expiry.
Restoring exactly the original intent is only usable while its original review is
unexpired; the backend always repeats target/admission checks.

**Compatibility tightening:** unreviewed execution returns 428. Old clients must
obtain a review and confirm it; the server does not silently manufacture approval.
Missing required action bodies can return 422. Stale/mismatched/used/expired reviews
return 409 (inaccessible or wrong-category/actor/context IDs return 404). Roll out
the matching UI and API together. No migration is needed: the existing encrypted
`custom_resource_reviews` table is reused under category `workload.apply`, isolated
from CRD/Helm/workflow review contracts; Alembic head remains `0023`.

## Server guarantees and limits

Reviews bind subject, organization, selected project context, effective resource
project, registration, connection/credential configuration, exact text, default
namespace, force option and optional editor identity. Payloads are sealed with the
existing key-ID secret store. SQL row locking and a committed attempted receipt
claim the review **before** remote writes. An API crash/timeout cannot replay that
review: inspect live state and obtain a new one.

Every target is read and dry-run again before the first write. Expiry and connection/
project binding are checked again before claiming and before each later write.
Existing objects carry UID/resourceVersion into the server-side apply request;
new objects use create-only POST so a racing object is never adopted. The drift
re-check compares the new dry run with the reviewed one after normalizing only values
each dry run regenerates: the name of an admission-added `kube-api-access-<5>`
service-account token volume (and its mounts) on a Pod, and the object's own dry-run
UID (which a Job also copies into its selector and template labels). Every other
difference still refuses the review. Admission
cannot silently rename/rescope the reviewed target; unexpected identity in a write
response is reported as uncertain. New write
dispatch stops when the review expires or its dispatch budget is exhausted. Already
in-flight remote requests cannot be cancelled retroactively.

There is a 30-second remote-dispatch budget per review/execution/action; each
request's read timeout is limited to the remaining budget and at most ten seconds.
This is a client dispatch bound, not a real-time completion SLA. Split large/slow
batches and review the remainder. A budget rejection before dispatch is a known
non-write; a transport/unsupported-success response after dispatch is uncertain.

Existing-object updates use SSA manager `kubernetes-platform` with force off by
default. A declared override is bound into the review and value-free audit. No
automatic manager migration is performed. Create-only POST and other managers'
Update/Apply entries can require explicit ownership resolution on later edits.
Unchanged declarative values are reported without a write; a dry run does not itself
transfer ownership. Trusted installer `apply_objects` retains its prior explicit
force behavior; it is not a public user-approval bypass. See the upstream
[SSA ownership contract](https://kubernetes.io/docs/reference/using-api/server-side-apply/).

Status and managedFields cannot be supplied as user desired state. Omitted metadata
finalizers/owners are retained; explicit changes remain visible in the proposal.
Full YAML retains unrepresented fields. Declarative omission can remove fields
previously owned by the platform; this is shown as field-path removal, not a lossy
form conversion. Other managers' unmentioned fields follow Kubernetes SSA rules.
There is no hidden delete/recreate for immutable fields. Namespace-dependent batches
that cannot pass a real dry run are refused; create the namespace first rather than
pretending its dependent objects were validated.

The fixed registry's writable workload/network/storage kinds (including the existing
Gateway API types), Namespace, HPA and PodDisruptionBudget are classified for this
path. Inspect-only/security kinds, CRD definitions and **unclassified** custom or
built-in kinds cannot use it. Existing guarded CRD workflows retain their own
schema/reveal/review policies.

**Step 9 explorer (third contract, same rules).** `/clusters/{id}/explorer` reviews create,
guarded replace, JSON merge patch and delete for one object. Only this path's writable set
(not Secrets or Namespaces) and served, established CRD instances are eligible, and only
for the verbs discovery advertises. Workload kinds go through this path's manifest policy
(`reviews.parse`); CRD instances go through the same parser without the fixed-kind check,
plus the CRD rules (metadata limited to name, namespace, labels and annotations; the review
marker reserved; the definition stamp bound to the review). Update, patch and delete carry
the reviewed uid/resourceVersion. Integration ownership markers cannot be changed. Changing
a controller-owned object needs an explicit acknowledgement. Reviews last five minutes,
are encrypted and bound to the author, cluster, connection and target. Execution rechecks
live discovery and the dry-run result, then writes once. A Kubernetes 401/403, or a refusal
by the reserved-runtime guard, is reported as a definite denial, never as an unknown
outcome. Everything else stays inspect-only with a reason; there is no unrestricted proxy.
**Rule for every dry-run delete:** put `dryRun: ["All"]` inside the `DeleteOptions` body.
When a body is sent, Kubernetes takes its options from the body and ignores the `dryRun`
query parameter, so a query-only "dry run" really deletes. The Step 9 live dry run found
this in the explorer's delete review, where it deleted only the driver's own fixture.
The CRD and definition services already followed the rule, and the test fake now enforces
it.
See [api.md](api.md#generic-api-resource-explorer-phase-2-steps-910).

**Step 10 explorer UI.** The browser sends review requests and confirmations exactly as above. A review is bound to
the exact request body and controller acknowledgement: any later edit, or expiry, marks it stale and the confirm
button disappears until a new review. The generated form writes YAML 1.1 so the server's PyYAML reads the same
values, and it never fills in defaults.

## Direct action preconditions

| Route | New required proof / confirmation |
|---|---|
| Scale, restart, rollback, CronJob trigger/suspend | JSON `expected_target: {uid, resource_version}` alongside existing action parameters. Restart/trigger now require a JSON body. |
| Resource delete | Existing query `confirm=<resource name>` plus `expected_uid` and `expected_resource_version`. |
| Set/update Deployment scaling policy | JSON `expected_target` for the Deployment and `related_target` for the observed platform HPA (null for expected absence). |
| Delete scaling policy | JSON `expected_target`, HPA `related_target` and `confirm: <Deployment name>`; UI requires typing that name. |

The request adapter verifies primary/related identities, then attaches UID/version
preconditions to patches and deletes; rollback JSON patches start with identity/
version tests. PUT policy updates preserve unrepresented metadata/spec/status fields.
The policy integration refuses an HPA managed elsewhere or targeting another
workload. A mismatch fails rather than replacing/adopting it. Direct actions require
current proof even if the browser previously showed a confirmation.

These are API-server object concurrency guards, not a cross-object transaction.
For example, a CronJob can change after its checked read while a separate Job POST
is in flight. Accepted mutation is not convergence.

Step 11 (December 14, 2026) added outcome and conflict handling on top of these guards:

- Scale, restart and rollback return the new object `generation`; the detail view shows
  "accepted" until the controller's `observedGeneration` reaches it, then the rollout
  state. A refused or failed request never shows as accepted.
- Direct scaling is refused (409) while any HorizontalPodAutoscaler targets the workload,
  or when HPAs cannot be read; the detail lists every targeting HPA. A second HPA for one
  Deployment is refused.
- Retrying with the same stale proof after a success is refused (409) before any write,
  so a retry cannot repeat a restart, scale or rollback. "Run now" sends a client
  `run_token`: the Job is named from it, and a retry with the same token returns the Job
  already created (`repeated: true`) rather than starting a second run.
- Run now and Suspend/Resume now ask for confirmation in the UI, like every other action.
- Kubernetes rejections name each failing field and a value-free reason (for example
  `spec.ports[0].nodePort: outside the cluster's valid node port range (30000-32767)`),
  in direct actions, reviews and executed apply results. Submitted values and Kubernetes'
  free-text messages stay withheld; see `kubernetes/rejections.py`. The implementation follows Kubernetes' documented
[conditional write semantics](https://kubernetes.io/docs/reference/using-api/api-concepts/).

## Sensitive data and partial failure

Parser/admission errors expose fixed classifications and allowlisted field paths,
never supplied values. Immutable errors explain that explicit replacement is
needed. Plan/receipt/audit summaries contain identifiers, actions and outcomes.
Review values are encrypted at rest; attempted/expired-on-use payloads are wiped.
Unused encrypted proposals follow the existing review-table retention/backups;
expiry is an authority deadline, not a claim of immediate physical deletion from
all backups. No new global retention certification is claimed.

Entered YAML stays transient in browser memory. Mutation variables are released
with zero cache retention/reset after settlement; no local/session storage is used.
Raw Secret export is disabled, including nested Lists and unclassifiable malformed
YAML. Placeholder Secret values cannot be applied. Other supported YAML exports
are explicitly user-requested drafts, not automatic Secret downloads.

The Step 8 Secret form never loads existing values. On edit it sends new or
replaced values in `data` and `secret_keys` `{keep, remove}` for every other existing
key; the server copies kept values from the live Secret into the sealed review and
refuses undecided and vanished keys. ConfigMap and Secret form edits use
`edit_mode: "replace"`: a PUT pinned to the reviewed `resourceVersion`, with no force
option. The Step 8 live dry run showed why: Secrets and ConfigMaps created by POST
(including the platform's own create path) or `kubectl create` are owned by other field
managers, so SSA conflicts on any changed key and could never delete one. The replace
deletes removed keys whoever created them and is refused if the object changed after
review. Its review shows a preview with every value hidden, with no editable YAML or
export.
Because the replace is a PUT, the cluster credential needs the `update` verb on
ConfigMaps and Secrets (server-side apply needs only `patch`). If Kubernetes answers
401/403, the review reports "Kubernetes denied this action" with that hint. It no longer
says the outcome is unknown, because a denied request changed nothing.

Execution stops later objects on failure and does not roll back earlier success.
`applied: true` means a successful write response, `false` a non-write/rejection,
`null` an uncertain outcome. Skipped objects have `action: "skipped"`. A consumed
review cannot be retried, even if the response was lost. Direct action transport
failures also tell the user to inspect state before retrying. Failed-write audits
withhold raw response data.

## Verification and supported qualification

After sourcing `scripts/dev-env.sh`, run pytest **sequentially** from `backend/`
against the dedicated test database:

```bash
pytest tests/test_workload_reviews.py tests/test_workloads.py \
  tests/test_inventory_consistency.py tests/test_identity.py \
  tests/test_custom_resources.py tests/test_kubernetes.py -q
ruff check app/modules/workloads app/api/routes/workloads.py app/modules/kubernetes/apply.py
ruff format --check app/modules/workloads app/api/routes/workloads.py app/modules/kubernetes/apply.py
mypy app
```

Recorded: 196 combined cases passed, followed by 73 final workload/review cases
(including 38 review-boundary cases) covering registered Gateway support, expiry
during validation, immutable errors and admission identity changes. These overlapping runs are not additive unique totals. Earlier
67 workload/review cases also passed. Ruff check/format and Mypy (222 source files)
passed. One existing TestClient/httpx deprecation warning remains.

The Linux UI image passed typecheck, lint, 81 tests across 15 files and production
build. [Mutation browser acceptance](../scripts/check-phase2-mutations.py) intercepts
all API requests; writes affect only its synthetic fixture state:

```bash
source scripts/dev-env.sh
PHASE2_UI_BASE=http://127.0.0.1:3000 python scripts/check-phase2-mutations.py
PHASE2_UI_BASE=http://127.0.0.1:3000 python scripts/check-phase2-workspaces.py
```

The first runner covers fresh typed confirmation, exact proposal/namespace/force/
expiry, partial/unknown/skipped results, Secret export/storage, editor-version
invalidation, action proof/typed policy removal and viewer denial. The second
retains Step 2's ten-kind/three-role read/navigation coverage. Real API authority
uses the backend OIDC/tenant tests; browser roles and Kubernetes transport are
fixtures. Neither runner is a live Fedora mutation drill. Step 13 owns that gate.
Final local runtime/release evidence is recorded in the acceptance checklist.

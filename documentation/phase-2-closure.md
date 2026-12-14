# Phase 2 completion and supported scope

**Decision: Phase 2 is functionally complete as of December 14, 2026.** All fourteen steps of the
[completion plan](phase-2-completion-plan.md) and all **56 acceptance criteria** are satisfied
within the contract below.

What is implemented, tested and documented:
- the thirteen original requirements: Pods, Deployments, Services, ReplicaSets, StatefulSets,
  DaemonSets, Jobs, CronJobs, ConfigMaps, Secrets, the YAML editor, logs and events;
- the guided-form carryover;
- the generic API explorer carryover;
- the retained Pod terminal and controller actions.

No required Phase 2 item is deferred. This decision does **not** approve a production release
or certify HA, storage durability or any CSI driver.

Steps 4–13 and Step 8b are committed and pushed to branch `claude` (Step 13: `eaf7ab3`); they
are not merged. Step 14 is committed and pushed with this record. This Step 14 review reconciles the evidence and the user documentation. It
corrects two stale statements in the in-app Help guide and makes no application or
infrastructure change.

## Completed requirement and evidence matrix

Every row is **complete** within its stated boundary. Each criterion and the historical step
records are in the [acceptance checklist](phase-2-acceptance-checklist.md). The
[automated acceptance map](phase-2-automated-acceptance.md) names the backend test, frontend
test title and browser check for every criterion. A test fails if one of those names stops
resolving.

| Group — criteria | Delivered behavior | Automated evidence | Live evidence and limit |
|---|---|---|---|
| Core workspaces — 01a–01d | List and detail for all ten kinds:<br>• URL identity covers cluster, namespace, filters and a UID-pinned object, with Back/Forward history.<br>• Observation time and coverage are shown.<br>• Empty, denied, failed, truncated and last-known states are distinct. | Workload list/detail and summary tests; workspace browser runner for three roles. | Level 1 reads (Steps 7, 11, 13). Snapshots are bounded reads, not an exhaustive cache. |
| YAML and mutation contract — 02a–02d | Server dry run issues an encrypted, actor-bound review that lasts five minutes; executing it needs typed `APPLY`.<br>• The preview shows field paths without values.<br>• Ownership conflicts are not forced unless you request it explicitly.<br>• Every object in a batch gets its own outcome.<br>• Direct actions use UID/resourceVersion guards. | Review binding, expiry, isolation, concurrency and drift tests, including the Step 13 Pod-token and Job-UID drift regressions. | Every Step 13 create, edit and delete ran through reviews. A batch is never atomic. |
| Pods, Deployments, ReplicaSets — 03a–03d | One shared multi-container create/edit form.<br>• Edits are lossless: fields the form does not show are kept.<br>• Changes to immutable fields are refused rather than recreating the object.<br>• Changing a Pod or ReplicaSet owned by a controller needs an acknowledgement. | Builder/parser unit tests, shared-review regressions and the mutations browser runner. | Step 13 created and edited all three; a Deployment form edit kept 2 unsupported fields. |
| StatefulSets, DaemonSets — 04a–04d | Forms for the governing Service, Pod management, update strategy, claim templates and retention.<br>• Observed rollout and storage prerequisites are reported. | Eligibility/rollout/prerequisite tests and the Step 5 browser journeys. | **04d:** data survived StatefulSet Pod recreation on a claim bound to a disposable hostPath PersistentVolume (Step 13). This is not dynamic-provisioning, CSI, backup or multi-node storage evidence. |
| Jobs, CronJobs — 05a–05d | Forms covering completions, parallelism, backoff, deadlines, TTL, schedule, timeZone, concurrency and history limits.<br>• Observed Job outcome.<br>• Run now has retry identity.<br>• Suspend is reported truthfully. | Schedule validation, outcome, trigger and suspend tests. | Step 13: Job succeeded; Run now created one owned Job and its log was readable; suspend was observed. |
| Services — 06a–06d | Shared Service builder for ClusterIP, headless, NodePort and LoadBalancer.<br>• Edits keep allocated values.<br>• Observed endpoints and addresses.<br>• ExternalName is YAML-only. | Builder/exposure tests and the Step 7 browser journeys. | **06d:** both selected Pods answered through the Service; the no-endpoint Service failed as expected (Step 13). No load-balancer controller exists in the lab. |
| ConfigMaps, Secrets — 07a–07d | Forms where every key needs an explicit keep, replace or delete.<br>• Secret values never load into the browser; kept values are filled in on the server.<br>• Edits use a guarded replace.<br>• Reveal is audited. | Per-key review, kept-value and guarded-replace tests. | **07d:** a consumer Pod saw ConfigMap and Secret form edits within 41–48 s through mounted volumes; environment values change only on restart (Step 13). |
| Explorer backend — 08a–08d | Bounded catalog of every served top-level type.<br>• Metadata-only reads, with an audited reveal (never Secrets).<br>• Reviewed create, guarded replace, merge patch and delete for eligible types.<br>• No URL or subresource proxy. | Explorer API tests (20 in Step 9, 23 after Step 10) with slow, oversized and failing fakes. | Level 1 runs (Steps 9, 10) and Step 13 changes on an inert Calico NetworkSet. |
| Explorer UI — 09a–09d | **Kubernetes → API explorer**: catalog coverage, paged lists, UID-pinned details and owner links.<br>• An audited, bounded schema drives a generated form.<br>• Unsupported schema nodes fall back to reviewed YAML. | Explorer and schema-model tests; explorer browser runner. | Step 10 live run executed form and YAML changes on inert NetworkSets. |
| Controller actions — 10a–10d | Scale, restart, rollback, Run now and suspend report the accepted generation and the observed state separately.<br>• Autoscaler conflicts are visible.<br>• Rejections name the field and reason without values. | Operations tests, rejection allowlist tests and the operations browser runner. | Step 11 and Step 13: scale, rollback, restart, Run now and suspend observed on live controllers. |
| Logs — 11a–11d | Exactly one regular, init or ephemeral container per view, with explicit log states.<br>• Previous-instance logs.<br>• Bounded follow that closes the upstream on disconnect. | Log state, bound and close tests. | Step 11 and Step 13 follow sessions. Application output is not promised to be secret-free. |
| Events — 12a–12d | Events tied to the current object UID; no invented fields.<br>• Denied, failed, empty and truncated sources are distinct. | Event identity and coverage tests. | Step 13 hid 7 events belonging to the previous incarnation of a recreated Pod. |
| Pod terminal — 13a–13d | Pod UID and running container validated before the session opens.<br>• Origin and permission checks; access is re-checked every 10 seconds.<br>• Distinct close codes; audit records no contents.<br>• No automatic reconnect. | Terminal framing, origin, access and close-code tests. | Step 11 and Step 13 terminals; the viewer was refused with 4403. |
| Qualification — 14a–14d | Criterion map, route-wide authorization tests with real principals, combined fixture browser runner, isolated live validation and this closure. | `test_phase2_acceptance.py`; `scripts/check-phase2-acceptance.py`. | Step 13 runs 5 and 6 both passed, run 6 on its first attempt. |

## Evidence retained for closure

- **Backend:**
  - the full suite after the Step 13 fix: **1,567 passed**, 1 existing warning;
  - Ruff, format and Mypy clean;
  - the 6 acceptance tests rerun against the final documentation.
- **Frontend:** typecheck, lint, 138 Vitest tests and the production build, rerun in Step 14
  after the Help regeneration.
- **Browser:** the combined fixture runner passed for platform-admin, operator and viewer in
  Step 12. In Step 14, under heavy host load, it had intermittent timing failures in the
  workspaces and mutations runners. Each passed for all three roles when rerun alone, and a
  third combined run then passed all four runners for all three roles (see the checklist's
  Step 14 section). The runner intercepts every API request and terminal socket,
  so it shows UI behavior, not server authorization or live workloads.
- **Live:**
  - Level 1 runs in Steps 7, 8b, 9, 10 and 11;
  - the Step 13 isolated validation (runs 5 and 6). Each used an owned namespace and identity,
    on Kubernetes v1.37.2 with two Fedora nodes.
  - Final state: both nodes Ready; the same 17 healthy baseline Pods; only the four monitoring
    PersistentVolumes; the original connection unchanged; backup schedules paused.
  - The five empty hostPath directories the runs left on tsnode1 under
    `/var/lib/kplatform-phase2/` were removed afterwards by Thomas with host access.
- **Defects found live and fixed during Phase 2:**
  - delete dry run sent as a real delete (Step 9);
  - stale resourceVersion after an explorer change, and form labels (Step 10);
  - kubelet "log is gone" text shown as log output, and terminal refusals sent before accept
    (Step 11);
  - reviewed Pods with the default token mount, and reviewed Jobs, could never be applied
    (Step 13).

## Supported behavior and explicit limits

| Area | Supported contract / limit |
|---|---|
| Dedicated forms | **Pod, Deployment, ReplicaSet, StatefulSet, DaemonSet, Job, CronJob:**<br>• containers: image, pull policy, command/args, ports, env and envFrom, resources, probes, mounts;<br>• volumes: emptyDir, ConfigMap, Secret and existing-PVC;<br>• labels, annotations and selectors; image pull secrets, service account, node selector, tolerations and spread;<br>• the kind-specific fields in the [checklist contract](phase-2-acceptance-checklist.md#required-resourceaction-contract).<br>**Service:** ClusterIP (including headless), NodePort and LoadBalancer.<br>**ConfigMap:** text and binary keys.<br>**Secret:** Opaque, registry credentials and TLS. |
| YAML-only advanced fields | • selector expressions;<br>• init and ephemeral container editing;<br>• security contexts;<br>• arbitrary affinity and spread rules;<br>• projected, CSI and hostPath volumes;<br>• uncommon probe and resource fields;<br>• ExternalName Services;<br>• Secret types other than the three above.<br>A form edit keeps these fields unchanged and lists them. |
| Schema-generated forms | Objects, maps, arrays, scalars, enums, integer-or-string, required, nullable and optional fields, and declared constraints. Defaults, examples and CEL rules are withheld, and only identity is pre-filled. Recursive, union, conditional and free-form (preserve-unknown) nodes, embedded resources and missing schemas use reviewed YAML. |
| Explorer eligibility | Changes are allowed only for the ten core kinds and served, established CRD instances. Other built-in and aggregated types are inspect-only, with a reason. CRD definitions, conversion and storage migration stay in their own flows. |
| Unsupported operations | • General JSON Patch;<br>• status, scale, exec or proxy subresource access through the explorer;<br>• arbitrary URL forwarding;<br>• delete-and-recreate to change immutable fields;<br>• Pod restart or scale APIs;<br>• DaemonSet replica scaling;<br>• automatic certificate issuance or credential checking;<br>• storage migration for claim templates;<br>• backup or restore of workload data. |
| Reviews and actions | YAML and form changes:<br>• need a server dry run and an encrypted review that expires after at most five minutes and is bound to actor, scope, intent and target;<br>• execution needs typed `APPLY`, or the object name in the explorer.<br>Direct actions:<br>• are audited requests guarded by UID and resourceVersion; a controller update in between gives a 409, and you then reload.<br>The drift check ignores only the regenerated admission token volume name and the object's own dry-run UID. |
| Limits | Manifest input up to 2,000,000 characters, 2 MiB and 50 documents.<br>Explorer:<br>• catalog up to 1,024 types, 64 requests and 10 s;<br>• paged lists, up to 2,000 objects per list;<br>• schema and detail up to 2 MiB.<br>Log follow: 15 minutes and bounded bytes and sessions.<br>Terminal: 15 minutes.<br>Exact values are in the [checklist](phase-2-acceptance-checklist.md#explorer-and-schema-closure-contract) and the step sections. |
| Authorization | All paths check platform membership and project permissions on the server, then the registered Kubernetes credential's RBAC and admission.<br>• Viewers cannot write, reveal or open a terminal.<br>• Another project or organization gets 404 before any Kubernetes request.<br>• Discovery verbs are hints, never grants. |
| Qualification boundary | One lab: the existing local management stack and a two-node Fedora kubeadm cluster with Calico and no StorageClass or CSI driver. Not qualified:<br>• other distributions or clouds;<br>• load-balancer controllers;<br>• dynamic provisioning;<br>• load, HA or failure domains;<br>• production identity providers or edge proxies. |

## Using the completed Phase 2 features

1. Sign in and select the organization and project. Viewers inspect; operators and admins can
   change what the server permits.
2. Open **Workloads** and pick a kind. Filters, namespace and the selected object are kept in
   the URL; read the observation time and coverage before trusting totals.
3. Create with **New …** or change with the detail's **Edit form** tab. Then **Review YAML**,
   read the dry-run field paths, and type `APPLY`. If the object changed meanwhile, reload and
   review again.
4. For ConfigMaps and Secrets, choose keep, replace or delete for every key. Secret values are
   never shown unless you reveal them, which is audited.
5. Use the detail actions (scale, restart, rollback, Run now, suspend, delete). They report
   what Kubernetes accepted and, separately, what the controller has observed.
6. Use **Logs** (one container at a time, optional follow), **Events** and **Terminal** on a Pod.
   Closing the view closes the stream or session.
7. For any other served type, open **Kubernetes → API explorer**. Eligible types offer the
   generated form or reviewed YAML; others are inspect-only, with the reason.

Detailed instructions:
- [workspaces](phase-2-workspaces.md);
- [reviewed edits and mutations](phase-2-mutations.md);
- the in-app **Help → Workloads, networking and storage** topic;
- the API explorer section of Help.

Repeatable commands are in the [automated acceptance map](phase-2-automated-acceptance.md).

## What remains outside Phase 2

The [production-readiness review](production-readiness-review.md) remains the release
authority. Its open findings are not closed by this functional milestone. Neither of the
following was part of the Phase 2 contract, so neither is a deferred Phase 2 item:
- full OpenAPI- or operator-specific wizards;
- dynamic storage provisioning and CSI qualification.

These stay in the [Phases 1–8 loose-ends table](phases-1-8-loose-ends.md):
- Velero workload-volume restore;
- provider, distribution and HA qualification;
- write-capable Command Center profiles;
- the remaining Phase 7 and 8 items.

Independent backup replication is still deferred; leave the validated observability schedule
paused. No next implementation, rollout, drill, commit or push is authorized by closure alone.
Continue only with Thomas's next instruction.

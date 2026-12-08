# Resource-search backend

Phase 1 Step 6 provides `GET /api/v1/search/resources`. The [global search dialog](global-search.md) now uses this API alongside pages
and recent operations; its integration was completed in Step 7. This endpoint is read-only and does not create an index, discover new
infrastructure, install addons or modify cluster health observations.

## Request and scope

| Parameter | Contract |
|---|---|
| `q` | Required, trimmed, 2–128 characters after trimming; case-insensitive literal substring matching. `%` and `_` are literal, not SQL wildcards. |
| `cluster_id` | Optional registered-cluster UUID. Present searches that authorized registration and its assigned machines; absent searches the current authorized organization/project scope. An inaccessible or unknown selected cluster returns 404 without falling back to another scope. |
| `kind` | Optional repeated parameter: `cluster`, `machine`, `node`, `pod`, `deployment`, `namespace`, `service`. Omitted requests all seven. Unsupported kinds, including Secrets, are rejected. |
| `namespace` | Optional DNS label. Restricts Pod/Deployment/Service collection paths and Namespace matches. Nodes remain cluster-scoped. This is a filter, not a grant of Kubernetes permission. Reserved interactive-runtime namespaces are rejected. |
| `limit` | Default 30 results overall, maximum 100. No cursor; refine the query/scope when coverage is limited. Step 7 requests at most 50 hits and displays at most ten per group. |

For example, request `/api/v1/search/resources?q=coredns&kind=pod&cluster_id=<uuid>`
for one registration, or omit `cluster_id` for the authorized scope. The UI defaults to selected scope and offers an explicit broader-scope option.

The normal authenticated `clusters.read` permission is required. Requests including
machines also require `infrastructure.read`. Existing administrator, operator and
viewer roles have these reads; members without cluster-read access receive 403.
Both request-session ORM constraints and explicit organization/project predicates
apply. A selected cluster must pass that scope check before opening a connection.
Kubernetes reads use the existing encrypted credential/client and reserved-resource
adapter, with the cluster API's RBAC still authoritative. Search does not broaden
Command Center session grants or expose its reserved namespaces/Pods.

## Metadata and result identity

Cluster inventory matches registered names; machine inventory matches names and
saved SSH host addresses. Live resources match names, namespaces, label keys and
label values. Annotations, descriptions, workload bodies, logs, arbitrary spec
fields and Secret contents are not searchable.

Each hit contains only kind, name, resource ID, cluster ID/name, namespace,
a small allowlisted status summary, source and read time. Kubernetes IDs are UIDs
when supplied; registered cluster/machine IDs are platform UUIDs. Sources distinguish
`saved_inventory` and `live_api`. Saved lifecycle status is not live SSH/Kubernetes
health. Live statuses describe Node readiness, Pod/namespace phase, Deployment
ready/desired replica counts or Service type; no resource bodies or labels are
returned. Reserved runtime resources are filtered even if list items omit `kind`.

Exact names rank before prefixes, then other substring/label matches. Kind,
cluster ID, namespace, name and resource ID break ties deterministically regardless
of completion order. Repeated identities are deduplicated per registration;
separate registrations of one physical cluster remain separate search identities.
Ordering applies to the inspected subset, not resources omitted by coverage limits.

## Limits and partial results

The implementation uses stricter bounds than the initial eight-second/1,000-object
acceptance ceilings:

- Six-second shared remote-search deadline, starting before inventory preparation.
- At most eight cluster registrations, selected deterministically by name/ID.
- At most four admitted remote source reads per request and eight per API process.
  Admission is nonblocking; an overloaded process reports busy sources instead of
  adding an unbounded queue. Calls are scheduled across clusters before taking
  another resource kind from a peer.
- At most 500 enumerated objects per cluster/kind, requesting pages of 200, with
  repeated/overlong pagination sequences bounded. Each response is capped at
  1 MiB, and each transport call receives at most two seconds or the remaining budget.
- At most 200 database matches per inventory kind, and the requested overall hit
  limit. Database queries do not fan out to provider/cloud APIs.

These are remote-search bounds, not a universal end-to-end SLA for database waits,
local credential preparation or external provider token refresh. Workers receive
prepared clients and scalar search inputs, never ORM sessions or model objects.
The response does not wait for an uncooperative remote call after the deadline;
that worker retains its bounded process slot until it exits. Python threads cannot
forcibly cancel network/provider code. Exhausted slots cause explicit partial
responses; there is no background search index or deferred result delivery.

`coverage` identifies each attempted/unvisited cluster/kind source as `complete`,
`truncated`, `forbidden`, `unavailable`, `timeout`, `busy` or `skipped`, with scanned
counts and safe generic explanations. Database scanned counts describe inspected
matching rows, not the database query planner's examined rows. `skipped` means
no usable live connection, including deleting/deleted registrations. Source errors
never copy raw remote bodies, endpoints, tokens or exception text into the response.
A source failing during pagination contributes no hits from its incomplete read.

`partial` is true for any incomplete source, omitted clusters or omitted matching
results. `results_truncated` and `clusters_truncated` identify the latter limits;
`limits` describes effective bounds and `elapsed_ms` reports elapsed work. A complete
empty result differs from an empty result with unavailable/unvisited sources.
Successful independent source results and saved inventory hits survive peer failures.
Responses use `Cache-Control: no-store` and do not persist search results or health.

## Verification and UI integration

Tests cover matching/ranking, all seven resource types, selected machine binding,
address search, literal wildcards, actual authentication/role/project dependencies,
organization/project isolation, reserved resources, forbidden-source redaction,
response/pagination/cluster/result limits, absent access, worker saturation and
slow-peer response bounds. Read-only Fedora checks exercise real metadata and
source coverage as administrator, operator and viewer. Failure/overload fixtures
are separate from the real cluster checks.

The [Phase 1 acceptance record](phase-1-acceptance-checklist.md#step-6-completion-record)
records final results and cleanup. Step 7 subsequently added debouncing,
request cancellation, selected/broader scope controls, grouped results, keyboard
behavior, error/partial states and identity-safe result navigation, and removed
the old misleading empty-state text. See the [global search guide](global-search.md)
and [Step 7 record](phase-1-acceptance-checklist.md#step-7-completion-record).

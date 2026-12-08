# Global search and resource navigation

Phase 1 Step 7 extends the top-bar search dialog. Open it with the search button
or **Ctrl+K / Command+K**. Type to filter pages and recent operations immediately;
resource metadata search starts after 300 ms for a trimmed 2–128 character query.
Use Arrow Up/Down and Enter to open an option, Escape to close, and Tab to reach
scope/type controls. Mouse selection opens the same destinations.

## Choosing search scope

Resource search defaults to the selected cluster in the top bar. With no authorized
selection it explains how to select one or explicitly choose **All authorized
clusters**; it never silently expands to the fleet. The broader option searches
the current organization/project access context, subject to backend coverage caps.
Use **Resource type** to restrict the query to clusters, registered machines,
Nodes, Pods, Deployments, namespaces or Services. Page/operation matching remains
independent of these resource controls.

Groups show resource kind, name, cluster, namespace where applicable and a small
status summary. Registered inventory uses saved lifecycle state, while Kubernetes
objects use API summaries; neither implies a complete current-health assessment.
Search responses are point-in-time reads. Change the query, retry a failure or
close/reopen the dialog to read again. No background index is installed.

The dialog requests at most 50 resource hits and displays at most ten per kind.
A limit or incomplete source shows a partial-results warning, omitted-cluster
notice where applicable, and expandable source coverage. A capped/failed search
cannot establish that a resource does not exist. Refine type, query or selected
cluster when results are limited. Complete no-match, pending, unavailable and
partial-empty results have separate messages. A failed resource search offers
retry while page/recent-operation results remain usable.

## Cancellation, access and context

Every semantic query, type, scope or access-context change immediately hides
previous resource results, clears the debounce timer and aborts the previous
browser request. Closing unmounts the search state and cancels work; reopening
starts a new search. Aborted or out-of-order responses cannot replace the current
query. Browser cancellation does not forcibly stop work already admitted by the
server; the [backend limits](resource-search.md) remain authoritative.

Page and machine-type visibility follow current permissions; the server separately
enforces search and detail authorization, project isolation and reserved-runtime
exclusions. Context switching already reloads the application and clears caches.
The dialog does not store search history, Secret values or resource bodies.

## Opening a resource

Cluster hits open their existing detail route. Machine hits open their UUID-pinned
inventory detail page. Kubernetes hits open `/kubernetes/resource` with explicit
cluster, kind, name, namespace and UID when supplied, reusing the existing live
Node/workload detail components. Namespace hits show their returned namespace
summary/coverage and link to that namespace's Pods.

Destination pages validate identity/scope and synchronize the cluster selector
only with an authorized registration. Changing the selector from a pinned resource
opens the chosen cluster overview and clears the previous target. Direct links,
reload and browser history retain the original target; same-named resources in
different clusters or namespaces remain distinct. An inaccessible/deleted cluster
or object shows an error without falling back to another cluster or retaining
cached mutation controls after a failed detail read.

Node/namespace API summaries now retain their UID; workload detail objects already
retained it. A returned UID mismatch or missing expected UID explains that the
search target may have been replaced and hides its detail/action controls. Search
again for the current object. This is a read/navigation safeguard, not a new
atomic concurrency precondition for every existing mutation API.

## Evidence and remaining work

See the [Step 7 acceptance record](phase-1-acceptance-checklist.md#step-7-completion-record)
for automated and live evidence, including controlled failure/cancellation and
cross-cluster fixtures. The Fedora checks are read-only and do not establish
production latency or broad multi-cluster/HA qualification. Steps 8–10 subsequently
completed automated acceptance, bounded live validation and the
[Phase 1 closure review](phase-1-closure.md). Production qualification remains separate.

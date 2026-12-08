# Dashboard and resource utilization

Phase 1 Step 5, December 7, 2026. The dashboard reads existing inventories,
observations, operations, audit events and the selected cluster's configured
Prometheus connection. Opening it does not install monitoring or change workloads.

## Overview sections

| Section | Source and scope |
|---|---|
| Platform health | Management API readiness: database, Redis, workers and secret store. Results older than 180 seconds are last known, with neutral component indicators. |
| Registered infrastructure health | Registered machines in the current access context, using saved authenticated SSH liveness. Power state and Kubernetes readiness are separate. Shows reachable, unreachable, unknown and unprobed lifecycle states, last checks and the first eight machines. |
| Workload overview | Running/problem Pod counts from current successful observations across authorized registrations. Stale, failed and unknown registrations are excluded with coverage shown. Truncated Pod inventories give lower bounds. Separate registrations of the same cluster can count its Pods twice. |
| Cluster health and utilization | Saved cluster observations, normally refreshed every minute; stale after 180 seconds. Counts cover returned Nodes/Pods, and source failures/partial coverage remain visible. Alerts link to their cluster. An all-clear requires current, complete health and fresh CPU/memory coverage. |
| Storage utilization | Only the globally selected authorized cluster's existing Prometheus connection; details below. |
| Active/recent operations | Current access context; first five active or eight recent operations, total count, read time and refresh. Cached results older than 180 seconds are last known. |
| Recent activity | First eight authorized audit events, action/resource/outcome/time and total count. Without `audit.read`, explains access and issues no audit request. Recent operations remain available. |

Provider and distribution figures are explicitly **catalog** counts. They do not
represent registered machines or operational infrastructure health. Cards and
section links open the relevant inventory, pinned cluster/Pod view, operation,
monitoring page or audit history. Loading, empty and failed reads remain separate;
a source failure does not replace its values with zero or hide other sections.

## CPU and memory

The dashboard, cluster overview and node views distinguish:

- **Measured:** actual NodeMetrics CPU in millicores and memory in bytes, formatted
  with units, plus sample time. An explicit zero is a valid reading.
- **Requested:** summed resource requests of returned active Pods. These are
  allocations requested by workloads, not measured consumption.
- **Allocatable:** resources available to workloads on returned Nodes.
- **Capacity:** the returned Nodes' reported capacity.

Measured values require a unique named NodeMetrics sample, a valid timestamp no
more than 180 seconds old (five seconds of future clock tolerance), a positive
sampling window no longer than 180 seconds, and valid nonnegative quantities.
Missing, malformed, duplicate, future or stale samples stay unavailable. CPU and
memory are validated independently. Aggregate usage requires complete returned
Node inventory and valid samples for every returned Node for that resource;
partial coverage is never silently summed into an apparently complete total.
Coverage reports fresh CPU/memory counts and stale/missing/incomplete node counts
**at the observation**, while the browser separately ages each measurement.

If usage is unavailable, requests remain useful with explicit labels. Truncated
Node/Pod inventory marks request totals incomplete; `≥` denotes lower bounds.
Percentages use allocatable resources as their denominator and can exceed 100%;
only the visual bar is capped. Missing denominators or quantities stay unavailable.
Metrics access failures do not hide readable node facts or imply zero consumption.

Machine liveness expires after three configured probe intervals. The API supplies
`connectivity_stale_after_seconds` so the dashboard honors the server policy,
including while responses remain cached. It does not infer reachability from
power state or launch SSH probes itself.

## Measured storage

Choose a cluster in the top bar. The dashboard reads
`GET /clusters/{id}/monitoring?window=1h&metric=node_disk`, requesting one fixed
server-defined metric instead of all monitoring panels. Reads refresh every
60 seconds, can be refreshed manually, and are cancelled when selection changes.
No connection, denied/failed reads, empty series and stale readings are explicit.

The metric is the existing root cAdvisor filesystem usage/limit ratio, grouped by
node/device, with at most eight returned series. Both raw source samples must be
no older than 180 seconds at each Prometheus evaluation. The UI shows the newest
valid percentage and evaluation time; a missing latest evaluation point or an
evaluation older than 180 seconds is **last known, stale**. Evaluation time is not
the original scrape time. A real zero stays zero; invalid or missing values do
not become zero.

These are reported filesystem series, not every mount or physical disk. They are
separate from PVC requests/capacity and do not establish a cluster-wide storage
percentage. Existing monitoring configuration and backend access restrictions
remain authoritative; this feature adds no storage driver or monitoring stack.

## Validation and boundaries

Backend quantity/coverage/API regressions and frontend presentation tests cover
missing, invalid, zero, partial and stale measurements. Read-only Fedora/browser
validation confirms the configured Prometheus query returns usable series,
dashboard sections, source labels, role permissions, links and mobile layouts.
Controlled browser responses exercise failure-only states; clock advancement
tests cached-data aging without claiming a real outage of the scheduler.

See the [Step 5 completion record](phase-1-acceptance-checklist.md#step-5-completion-record)
for exact checks and environment cleanup. Resource search (Steps 6–7) and
validation/closure (Steps 8–10) were subsequently completed; see [Phase 1 closure](phase-1-closure.md). Production dependency findings,
HA/provider qualification and independent backup replication remain separate work.

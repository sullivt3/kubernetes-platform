# Cluster health and observation freshness

Phase 1 Step 3, implemented December 7, 2026. Cluster lifecycle and observed health
are separate: an installation, upgrade or deletion keeps its lifecycle state even
when a concurrent health read succeeds or fails.

## Reading health in the UI

The dashboard, cluster list, cluster detail header and cluster picker distinguish
these observation states:

| State | Meaning |
|---|---|
| Current observation | A successful observation is at most 180 seconds old. It can report healthy or degraded conditions. |
| Stale observation | The last successful observation is older than 180 seconds. Retained counts and utilization are last known data. |
| Health unknown | No successful data with a usable timestamp exists. Missing, malformed, timezone-naive and future timestamps cannot establish current health. |
| Health unavailable | The latest attempt failed, or changed connection/credentials need verification. Previous successful figures may remain as explicitly last known data. |

Periodic cluster probes normally run every 60 seconds. The API evaluates the
180-second policy whenever saved inventory/detail metadata is requested; it does
not need another probe to mark an old observation stale. The browser also ages
cached observations using a shared five-second clock, so stopped polling or frozen
responses cannot leave an operational cluster's old green badge indefinitely.
This is a freshness policy, not a guarantee that probes run on schedule.

**Stored observation** identifies the saved observation used by inventory and
dashboard views. **Live request** identifies the result of a direct health query
in the cluster overview. Both carry observation time, last-attempt time and the
same freshness policy. A live result can also become stale if subsequent refreshes
stop. A failed live query shows the failure instead of silently presenting cached
overview figures as current. Dashboard all-clear messages require current,
complete reported health coverage; retained alerts are labelled **Last known**.

## Failures and partial sources

An unavailable API, rejected credential, insufficient Kubernetes permission and
TLS failure are distinguishable in the error message/category. HTTP 401 indicates
rejected access; HTTP 403 indicates missing Kubernetes permissions for the request.
Both retain the existing `cluster_auth_failed` API error code. TLS failures remain
verified-transport failures, with the `tls` category. Generic unexpected failures
return a safe message and preserve earlier observations rather than copying raw
exception text into saved health.

The core health read needs API version, Nodes and Pods. Failure to obtain core
inventory preserves the prior successful summary with an unavailable observation
state and a separate error/attempt timestamp. Successful recovery clears the error
and replaces the saved observation.

Readiness and metrics are reported as separate sources. If readiness cannot be
read, its value is **Unknown** and health is degraded; this does not assert that
the API actually failed readiness. Missing, denied or failed metrics do not hide
readable core health. Usage remains unavailable and the UI explains when it is
showing resource requests instead. The overview identifies partial coverage and
source errors. Existing Pod truncation is also reported as partial coverage.

Step 3 did not finish per-kind inventory rollups or qualify every metrics sample's
timestamp/completeness. Node/namespace consistency was subsequently completed in
[Step 4](cluster-inventory.md). [Step 5](dashboard-utilization.md) subsequently
added strict measurement validation, independent CPU/memory coverage, capacity
and sample timestamps, request completeness and measured storage presentation.
Health includes `measurement_coverage` (expected/fresh CPU/fresh memory/stale/
missing/incomplete node counts); resource summaries expose `measured_at`,
`capacity_m`/`capacity_bytes` and `requests_complete`. Truncated Node inventory
prevents complete measured aggregates; incomplete Node/Pod inventory marks
request totals incomplete. Missing or stale measurements stay unavailable.

## Concurrency and isolation

Health reads use a shared 20-second transport budget across their version,
parallel source and paginated requests. Individual source calls use at most ten
seconds of the remaining budget and an 8 MiB response limit. The transport uses
explicit connect/read limits and no automatic retries. These are application
transport safeguards, not an independently certified wall-clock SLO for every
provider's credential-refresh path or network failure mode.

Probes run independently with up to eight workers. Each successful probe commits
without waiting for a slow peer. Cluster inventory/detail lists read saved data
from the database rather than contacting each remote cluster. A failed managed
cluster therefore does not make management inventory depend on its availability.

Remote reads finish before acquiring the cluster row lock. The save step refreshes
the row to preserve concurrent lifecycle transitions. Connection changes and
credential replacement record a connection-change timestamp; a read begun before
that change cannot restore old health afterward. Superseded live reads return a
409 asking the caller to retry, while superseded periodic results are skipped.
Existing operation/session guards and administrator-reviewed endpoint recovery
remain in force; see [registration](cluster-registration.md).

## API additions

- Cluster inventory/detail responses include `health_observation` with `state`,
  `source`, `observed_at`, `evaluated_at`, `age_seconds`, `stale_after_seconds` and
  `last_attempt_at`. Existing `health`, `health_error`, `observed_at` and lifecycle
  fields remain available; callers must not treat retained health as current
  without checking its observation state.
- Direct `GET /clusters/{id}/health` responses include `observation` with source
  `live`, `partial`, and `sources.readiness` / `sources.metrics` status/messages.
  `api_ready` can be null when readiness cannot be observed.
- Stored `health_error` includes a category when recorded by the health service.
  Settings/credential changes can instead indicate that verification is pending.

## Validation

Final regression group: **149 passed**, covering health freshness, Kubernetes,
registration, API and identity. New health cases use controlled time at the exact
180-second boundary, cover unknown timestamps and retained failure/recovery,
protect lifecycle transitions and credential rotation during a read, preserve core
health after optional-source refusal, bound pagination, and prove that a healthy
probe commits before a blocked peer is released. Ruff check/format and Mypy across
215 source files passed. Frontend type/lint, **57 tests across ten files** and the
Linux production build passed.

Bounded browser/live validation used a temporary registration sharing the
original Fedora access solely on the server. A deliberately aged fixture produced
real stale API metadata; dashboard/list labels and last-known figures were checked.
A frozen inventory response plus an advanced browser clock proved cached health
ages without fresh responses. This was a controlled clock check, not a real
three-minute scheduler outage. A loopback-unreachable address on that fixture
produced a real 503 and preserved earlier health; the original cluster's direct
health and management readiness remained available. Operator error views and
administrator/viewer recovery/live metadata passed.

The fixture was unregistered with the original shared credential retained, and
test logins were logged out. Original endpoint/settings/ciphertext were preserved.
Final Fedora state: **two Ready nodes, 17 healthy active pods**, no active
operations/sessions, backup schedules paused and independent replication deferred.
Local UI is `kplatform-test-ui:phase1-step3`; native API/worker/scheduler were
reloaded while idle without configuration changes. Ignored private evidence lives
under `.tools/phase1-step3-validation/` and `.tools/step3-*`. No Kubernetes workloads,
hosts, networking, dependencies or migrations were changed. Production qualification
and the existing dependency findings remain separate.

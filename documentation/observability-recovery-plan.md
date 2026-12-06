# Observability recovery implementation and drill checklist

The user authorized this Phase 8 milestone on December 2, 2026. The implemented
contract is described in [Observability recovery](observability-recovery.md).

The implementation uses the project's existing **age** tooling and a private,
shared off-cluster filesystem repository. It does not provision S3 storage or a
restic service. A deployment owner must attest that the worker/repository are
outside the source host and storage failure domain and arrange independent
replication and recovery-key custody.

Implemented checklist:

- Administrator-scoped encrypted reviews and typed approval.
- Four single-replica filesystem components: Prometheus, Loki, Grafana and Alloy.
- Explicit durable Loki WAL, Alloy storage and complete bounded inventories.
- Cold quiescence, source/PVC/PV/node identity and concurrent-writer guards.
- Read-only export helpers without Kubernetes credentials; encrypted data/config.
- Independent archive catalog, source resume, interrupted-backup recovery and
  guarded manual retention protecting the two newest points per source namespace.
- Fresh replacement namespace, node identity and storage; no automatic cutover.
- Historical metric/log comparisons, fresh collection, SQLite integrity and
  dashboard verification for both legacy and Grafana resource-store schemas.
- Reviewed read-only verification of retained restores after startup failures.
- Offline inspect/restore/verify tools independent of the platform database.

Drill scope and evidence:

1. A unique four-service namespace and four owned volumes were populated on Fedora.
2. The app/worker wrote an encrypted archive to the Mac; decryption and all four
   component checksums passed, including persisted Alloy positions.
3. Only those UID-verified source volumes were emptied; their namespace/PVCs/PVs
   were removed. The existing Fedora monitoring namespace was preserved.
4. The archive restored to new PVCs on a disposable Kind node on the Mac.
5. App verification passed for historical metrics/logs and resumed collection.
   Grafana 13's two dashboards reside in its resource table, which verification
   now checks alongside legacy storage.

Initial attempts exposed slow Grafana startup, optional plugin-download timeouts,
short verification windows and helper shutdown behavior. Offline restore settings,
reviewed readiness budgets, explicit SIGTERM handling and retained verification
address these failure paths. Original failures remain in operation history.

The drill was interrupted by the usage limit. Wall-clock RTO includes that pause;
it must not be described as meeting the default 30-minute target. An uninterrupted
timed RTO run, larger datasets, HA and additional storage/provider combinations
remain separate validation. Final API/UI results and cleanup are recorded in the
project handoff. Final verification operation `4fa756d1-fa07-48d5-9a1e-5abed2fd61f3`
reported historical metrics/logs, recent collection/logs, SQLite integrity and both
dashboard identities preserved. Backup age was 16,739 seconds (within 24 hours);
elapsed recovery was 14,669 seconds (outside 30 minutes). The disposable source
resources, replacement cluster and imported connection were removed; the encrypted
proof archive remains private on the Mac. Both original Fedora nodes remained
Ready with 17 healthy active pods. The final UI and permission checks are recorded
in the handoff.


## Uninterrupted timed rerun — December 2, 2026

**Result: the 30-minute target was missed again.** This attempt had no usage-limit
pause, restart, resource adjustment or replay. It reused the trusted encrypted
archive from the destroyed disposable Fedora source; the original monitoring
stack was not changed.

Preparation was outside the timer: create and import a fresh Kind node, verify its
StorageClass/system pods, validate the archive checksum, and prepare all five
pinned images. The timer started immediately before typed restore approval. It
included worker dispatch, decryption, all four fresh-volume copies, configuration
creation and application startup. The intended finish also required historical
and recent metric/log checks plus a reviewed dashboard/SQLite verification.

- Restore operation: `688f3098-aeae-4e6b-b6b9-cc5371d52be9`.
- Approval: `2026-12-02T22:08:55Z`; terminal failure: `2026-12-02T22:39:59Z`.
- Approval-to-failure: **1,865 seconds (31 minutes 5 seconds)**, rounded.
- Worker duration: 1,864 seconds. The readiness wait has its own 1,800-second
  budget after volume/config restoration; it is not a global operation deadline.
- All four copies passed archive-content digest checks before workloads started.
  Prometheus, Loki and Alloy became Ready in approximately two minutes.
- Grafana remained Running but unready throughout; all four pods had zero restarts.
  Its health endpoint progressed from connection refusal to probe timeouts. A
  direct health request also failed to return within ten seconds.
- Archived Grafana limits were one CPU and 384 MiB, with requests of 10m CPU and
  64 MiB; its readiness timeout was one second. Observed CPU averaged about 0.89
  cores; memory usage was about 383.5 MiB, with a 278.9 MiB working set. Docker
  provided four CPUs and approximately 4 GiB total RAM. These observations suggest
  resource pressure but do not prove the cause of the readiness failure.
- The app retained a non-retryable readiness-timeout failure. Historical/live
  application and dashboard verification did **not** complete on this attempt;
  the previous successful data-recovery proof does not turn this run into a pass.

Investigate Grafana startup/health latency under the archived resource limits
before another timed drill. Resource or probe changes require a separate, recorded
attempt; do not relabel this run or assume that increasing resources fixes it.
Image-download time, replacement provisioning, larger datasets, HA and additional
storage/provider combinations remain outside this timing result.


Cleanup and environment verification passed: the disposable Kind cluster, its
volumes and imported connection were removed, with failed operation history and
private diagnostics retained. Both original Fedora nodes were Ready and reachable
over SSH, all 17 active pods were healthy, and the API/UI/Mailpit and Docker data
services remained up. The encrypted archive checksum was unchanged. No application
source changed; these documentation updates are not committed or pushed.


## Grafana investigation and proposed fix — December 6, 2026

Status: **investigation and planning only**. Thomas explicitly requested no retest.
No cluster, container workload, running service or deployment was started or
changed. Analysis used saved December 2 logs/events/resource samples, repository
code, upstream documentation/source and static inspection of the retained archive.
Temporary decrypted inspection files were removed; the archive was not modified.
No application fixes have been implemented by this investigation.

### Findings and confidence

**Confirmed setup defect: the fixture undersized Grafana.** The private fixture
preparation script assigned every monitoring container requests of 10m CPU/64 MiB
and limits of one CPU/384 MiB. This replaced the repository Grafana manifest's
100m/128 MiB requests and 512 MiB memory limit. Restore faithfully copied that
undersized archived pod specification. The repository also inherited Kubernetes'
one-second readiness timeout. Grafana documents 512 MB as its minimum memory
recommendation, with additional capacity needed for workload/features; 384 MiB is
below that floor. See [Grafana sizing guidance](https://grafana.com/docs/grafana/latest/setup-grafana/installation/).

**Confirmed resource stalls, beyond a near-limit memory reading.** Two saved CRI
samples span 115.393 seconds, from 22:21:45.871Z to 22:23:41.264Z on December 2:

| Observation | Saved evidence |
| --- | --- |
| CPU consumed | Approximately 0.895 cores on average against a one-core cap |
| CPU full-pressure time | 39.238 seconds, or 34.00% of the interval |
| Memory full-pressure time | 21.961 seconds, or 19.03% of the interval |
| Major page faults | Increased from 90,133 to 104,015: 13,882 additional faults |
| Memory full-pressure 60-second average | 19.06% initially, 18.62% later |
| Other containers' memory full-pressure 60-second averages | All zero in the later sample |
| Initial memory usage / working set | About 383.5 MiB / 278.9 MiB |

These establish substantial pressure inside Grafana's container. They support
memory reclaim/page-in churn and CPU contention as the leading explanation for
poor progress, even without an OOM kill or restart. They do not isolate CPU quota
throttling from scheduling contention, prove swap activity, or establish the exact
share of delay attributable to each resource. No CPU throttling counters or
process profiles were retained. Increasing Docker RAM alone would leave Grafana's
384 MiB container cap in place.

The saved data is `crictl`/CRI, whose cumulative PSI counters use **nanoseconds**;
this differs from the microsecond units described for kernel/Summary API views.
Delta stall seconds = delta CRI Total / 1e9; interval fraction = stall seconds /
115.393. CPU and memory stalls may overlap and must not be added. Definitions and
units: [Kubernetes PSI guide](https://kubernetes.io/docs/reference/instrumentation/understand-psi-metrics/)
and [CRI PsiData schema](https://github.com/kubernetes/cri-api/blob/master/pkg/apis/runtime/v1/api.proto).

**Confirmed failure path: slow startup followed by internal request timeouts.**
The container started at 22:10:02Z, but HTTP listening was logged only at
22:19:23.693Z: approximately 9 minutes 22 seconds later. Subsequent logs show
resource-store transaction beginnings timing out, cancelled search-index updates,
dashboard-list/provisioning timeouts, and background cleanup deadlines. Kubernetes
recorded 193 readiness timeouts in one aggregated event. A separate ten-second
local health request also timed out. Thus merely changing the probe from one to
five seconds cannot be assumed to fix the application.

Grafana 13's internal resource API is part of Grafana itself; these log messages
are not evidence that Fedora's Kubernetes API was unavailable. The versioned
[health handler](https://github.com/grafana/grafana/blob/v13.3.1/pkg/api/http_server.go)
checks the database and internal API readiness; its
[database check](https://github.com/grafana/grafana/blob/v13.3.1/pkg/api/health.go)
executes a database query. Resource/database request stalls therefore explain why
a running container can remain unready. The precise blocked stack was not saved.

**Confirmed configuration; secondary causal hypothesis: SQLite concurrency.**
Static inspection found only `grafana.db` (1,683,456 bytes), no archived WAL/journal
sidecars, header journal mode `rollback`, and no `GF_DATABASE_*` overrides in the
archived deployment. Versioned [defaults](https://github.com/grafana/grafana/blob/v13.3.1/conf/defaults.ini)
disable WAL. This is a plausible amplifier of concurrent startup reads/writes,
but the retained errors do not establish a specific SQLite lock defect. There
were no explicit SQLITE_BUSY/database-locked errors in the retained final log.
[SQLite WAL](https://www.sqlite.org/wal.html) can improve reader/writer concurrency;
it does not eliminate writer contention or fix insufficient CPU/RAM.

The earlier empty-volume baseline also missed its five-minute readiness window,
and the same archive previously passed data/dashboard verification. Both weigh
against blaming archive corruption alone. Neither constitutes a controlled
resource comparison or proves a particular upstream bug. The zero restarts do
not establish that the workload had adequate resources.

### Proposed implementation, in order

1. **Correct sizing and its review.** Remove blanket resource reductions from the
   drill fixture. Add narrowly typed, opt-in Grafana resource overrides to restore
   review rather than silently editing an archive or every restored workload.
   Initial candidate for this small fixture: requests **500m CPU / 512 MiB**, limits
   **2 CPUs / 1 GiB**. These are trial settings with headroom above the failed cap,
   not production sizing or a promise of a 30-minute result. Show archived versus
   proposed settings and validate request/limit bounds in the encrypted review.
   Old reviews and default restores continue to preserve their approved settings.

2. **Check the actual replacement budget.** Compare the selected node's
   allocatable capacity and existing reservations with all four restored workloads,
   control-plane overhead and measured headroom; account for the Docker VM and
   management services sharing physical resources. Warn/refuse an undersized
   chosen test profile before creating a namespace. The prior four-CPU/~4-GiB VM
   is not automatically sufficient for the new profile. If it lacks headroom,
   choose a dedicated replacement environment rather than silently resizing Docker
   or altering the original Fedora cluster. Record the budget in drill evidence.

3. **Make readiness realistic while preserving its meaning.** Propose an explicit
   five-second timeout on `/api/health`, retaining the database/API checks. Keep
   slow or unhealthy instances unready. A TCP-only success condition, additional
   startup/liveness probes or a longer global RTO would not address this failure;
   the prior run had no restarts. Capture HTTP latency/status safely, with only
   allowlisted health fields and no raw credentials, database contents or logs in
   public operation results.

4. **Add diagnosis to the recovery operation.** Record distinct volume-restore,
   workload-start, per-component readiness and verification phases. Persist bounded
   safe diagnostic summaries before cleanup: readiness/restart counts, probe error
   categories, effective resource settings, CPU/memory/I/O PSI, page-fault deltas,
   CPU throttling counters when available, and host capacity. Collection must be
   best-effort and authorization-scoped; missing metrics must not turn into invented
   values or require broad new node-proxy grants. Keep full logs private. Replace
   the stale `cleaning_helper_config` progress label during the readiness wait.

5. **Treat WAL as a separate conditional adjustment.** Keep the same pinned image,
   database and journal mode for the first resource-focused comparison. If database
   latency remains after pressure is removed, offer explicitly reviewed
   `GF_DATABASE_WAL=true` on a fresh disposable restore with suitable local
   filesystem semantics. Do not silently enable it on unknown/network storage.
   Preserve the encrypted archive and source database; do not discard journal
   files, reset Grafana, downgrade across storage migrations or disable unified
   storage. Bind this setting into the review and offline recovery options, retain
   cold-copy handling of the complete data directory, and verify dashboard UIDs
   and database integrity before/after the change.

6. **Keep a single auditable recovery clock.** Separate preparation/image download
   time from the approval-to-verified clock and also report worker duration. Pass
   the remaining budget into waits/queries/verification instead of granting a new
   30 minutes after copying volumes. Preserve actual elapsed-time reporting and
   target-met flags. This timing improvement explains the 31m05s operation length;
   it is not the fix for Grafana's inability to become ready.

Implementation touchpoints: `modules/observability/service.py` for typed options,
review preview, approval binding and capacity checks; `engine.py` for deterministic
Grafana pod transformations, deadline/phase handling and safe diagnostics;
`cli.py` for the same explicit offline options; `features/monitoring/recovery.tsx`
for review fields; relevant monitoring manifests and a reproducible drill fixture
for sane defaults. Avoid an arbitrary pod-spec patch facility. Preserve encrypted
review authorization, source/PVC/node ownership guards, immutable images and
fresh-volume-only restoration.

### Validation plan — not executed or authorized by this investigation

After implementation is separately requested, add focused tests for override
validation/review binding, preserving old reviews, insufficient capacity refusal,
unchanged source/archive, timeout failure with partial diagnostics, common offline
behavior and a single remaining-time budget. Then, only when live testing is
requested, use separate fresh disposable clones: first compare resource/probe
changes with the same image/archive/journal mode; evaluate WAL separately if still
needed. Capture resource pressure and direct health latency throughout.

A complete pass still requires all four components Ready, responsive Grafana
health, original dashboard UIDs and SQLite integrity, historical metrics/logs,
recent collection, no source changes, cleanup, and all verification within the
same 1,800-second approval-to-verified window. A Grafana-only startup check is a
useful diagnostic, not a substitute for the complete drill. No pass is claimed.


## Focused Grafana drill — December 6, 2026

Thomas subsequently authorized the Grafana-only diagnostic. **It passed**, including
startup, database health, SQLite integrity and both original dashboard identities.
This was an isolated component test, not another full-stack recovery drill. The
proposed profile was applied only to disposable resources; the product restore
review/engine and repository deployment manifests have not yet been changed to
implement configurable overrides.

The same trusted archive and pinned Grafana digest were restored to a fresh PVC
on a new Kind node. Only Grafana and its referenced configuration/Secrets were
created. The previous offline plugin/update settings were retained. SQLite stayed
in rollback mode (`PRAGMA journal_mode = delete`); no WAL option, schema reset,
image change or source modification was used. The absent Prometheus/Loki services
mean dashboard data-source queries and full collection were outside this test.

The candidate settings were exactly requests **500m CPU / 512 MiB**, limits
**2 CPUs / 1 GiB**, and a **five-second `/api/health` readiness timeout**. Docker
remained at four CPUs/~4 GiB. Before starting, measured aggregate container memory
was approximately 1.80 GiB; the preflight required room for the 1-GiB Grafana limit
plus a 256-MiB reserve. Docker settings and other services were unchanged.

| Check | Result |
| --- | --- |
| Main diagnostic start | `2026-12-06T18:26:07.204Z` |
| Initial verification complete | `2026-12-06T18:27:25.368Z` |
| Main diagnostic duration | **78.162 seconds**, including decryption, fresh-volume restore, configuration, startup, health sampling and database/dashboard verification |
| Deployment creation to observed Ready | **30.000 seconds** |
| Initial direct health requests | Five HTTP 200/database-ok responses; median **17.4 ms**, maximum **72.3 ms** |
| Database and dashboards | Integrity `ok`, both archived dashboard UIDs present, journal mode unchanged |
| Restarts | Zero |
| Initial resource sample window | 35.385 seconds; CPU full stalls 2.419%, memory full stalls 0%, major page faults increased by 19 |
| Initial observed memory peaks | 928.4 MiB usage, 878.4 MiB working set |

Because initial memory usage was close to the 1-GiB ceiling, a brief stability
observation followed rather than immediately deleting the environment. It passed:

- Nine further HTTP 200/database-ok requests over approximately two minutes;
  maximum latency **86.4 ms**, sustained readiness and zero restarts.
- Dashboard identities and database integrity verified again at the end.
- The stability check, including final verification, took 133.41 seconds. Its
  resource samples span 124.766 seconds: CPU full stalls 1.004%, memory full stalls
  0%, I/O full stalls 0.003%, and one additional major page fault.
- Peak sampled memory usage was 953.2 MiB; peak sampled working set during this
  later window was 319.6 MiB. Initial startup and later steady-state memory differ;
  cache-inclusive usage alone must not be treated as a working-set measurement.

These results strongly support correcting the undersized fixture/restore profile.
Health responses were substantially below even the old one-second probe timeout,
so success cannot be explained solely by permitting five-second responses. This
comparison changed resources/probe settings and removed the other three services
from the replacement cluster; it does not isolate each knob or certify behavior
under full-stack load. The short observation is not an endurance/capacity test.
WAL was unnecessary for this successful focused run and remains a conditional
follow-up rather than a required fix.

Preparation/image download occurred before the main diagnostic timer. The reused
archive is from December 2; this exercise does not certify the default 24-hour RPO.
The original destructive data-recovery proof and failed 31m05s full timed rerun
remain separate historical results. The overall 30-minute target is **still not
certified**. Next implementation work is explicit reviewed resource/probe overrides
and capacity/diagnostic handling, followed by a full timed drill when requested.

Private evidence is ignored under `.tools/grafana-focused/`. The disposable cluster
and volumes were removed after verification; no platform cluster connection was
created. The encrypted archive and original Fedora monitoring were left unchanged.

Final cleanup checks passed: both original Fedora nodes were Ready with all 17
active pods healthy; local API/UI and Docker data services remained up, no Kind
clusters remained, and the retained archive checksum was unchanged. Evidence and
plan documentation are updated; nothing has been committed or pushed.


## Full recovery engine drill with Grafana profile — December 6, 2026

Thomas authorized a full four-service rerun with the Grafana settings that passed
in isolation. **The 30-minute recovery-time benchmark passed in 185.160 seconds
(3 minutes 5 seconds). The 24-hour backup-age/RPO check did not pass**, because
this deliberately reused the unchanged December 2 archive. These outcomes must
be reported separately; this is not a claim that all default benchmarks passed.

A fresh Kind node and namespace restored all four original component volumes onto
new PVCs. Pinned images and replacement infrastructure were prepared before the
timer. Capacity checks passed without resizing Docker or altering other services:
VM memory was 4,102,098,944 bytes; estimated aggregate container working memory
before restoration was 1,473,826,816 bytes. Admission allowed the Grafana 1-GiB
limit, the other services' requests, a helper and an additional reserve. This is
an admission estimate, not guaranteed simultaneous headroom for every limit.

The production recovery engine functions performed restoration and verification.
The private harness applied only the authorized Grafana pod overrides to its
in-memory archive plan: requests 500m CPU/512 MiB, limits 2CPU/1GiB, five-second
DB-aware readiness. The encrypted archive, pinned image, SQLite rollback mode and
source configuration were not edited. Namespace/topology and RBAC rewriting used
the existing engine. One monotonic budget covered decryption through final health,
dashboard and integrity checks; it was not reset between phases.

| Benchmark/check | Result |
| --- | --- |
| Start UTC | `2026-12-06T18:41:36.944Z` |
| Final verification UTC | `2026-12-06T18:44:42.108Z` |
| Complete restore plus all verification | **185.160 seconds; 1,800-second RTO target met** |
| Initial restore/historical/live checks complete | 140.486 seconds |
| Backup data point | `2026-12-02T16:44:29.256Z`, unchanged |
| Backup age at final completion | **352,813 seconds, approximately 4 days 2 hours; 86,400-second RPO target not met** |
| All components | Prometheus, Loki, Grafana and Alloy Ready |
| Persistent volume contents | All four transfer/content digests verified on fresh volumes |
| Historical metrics and logs | Original frozen query-window digests matched |
| Fresh metrics and logs | New metric samples and recent replacement-namespace logs verified |
| Grafana | SQLite integrity ok; both archived dashboard identities present |
| SQLite journal | `delete`/rollback; WAL not enabled |
| Grafana health | Five database-ok HTTP responses, 2.4–58.4 ms |
| Restarts | Zero |
| Source and application cutover | Unchanged |

Saved Grafana samples span 110.792 seconds: CPU-full stall time 17.854%, memory-full
1.682%, I/O-full 2.043%, and 105 additional major page faults. Peak sampled usage was
1,005.4 MiB, with a 756.2-MiB peak working set. This is improved progress with low
memory stalls compared with the failed 384-MiB run; pressure was not eliminated,
and cache-inclusive usage approached the limit. This small fixture does not
establish production capacity, endurance, HA or provider-wide behavior.

Scope: all four service/data recovery checks ran, but the candidate profile was
applied by a private harness calling the existing engine, not by newly implemented
API/UI controls or a new Celery operation. Review/worker dispatch and default
archived-sizing behavior were not changed or recertified by this test. Persistent
reviewed resource/probe overrides and associated capacity/diagnostic controls
remain implementation work. The initial source-loss destruction proof remains
the earlier Fedora test; this rerun exercised recovery from its retained archive.
A fresh recovery point and another explicit RPO assessment are needed before
claiming both default RPO and RTO are satisfied together.

The owned replacement cluster and volumes were removed. No platform cluster
connection was created. Private benchmark, resource and diagnostic evidence is
ignored under `.tools/observability-full-profile/`. Original Fedora health remained
two Ready nodes with 17 healthy active pods. No product source/manifests changed,
and nothing from this follow-up has been committed or pushed.

Final environment checks also passed: the archive checksum was unchanged, API/UI
and Docker data services were up, and no Kind clusters remained after cleanup.


## Reviewed controls implemented and fresh app/worker drill — December 6, 2026

Thomas authorized implementation and a fresh-backup validation after the engine
profile test. The product now includes optional strict Grafana sizing/readiness
settings, archived/effective review previews, frozen-plan checks, capacity
admission repeated by the worker, safe partial startup diagnostics, shared offline
settings, and one budget through complete data/dashboard verification. Defaults
preserve archived sizing and database mode. No migration beyond 0022 is required.

The API/worker and production UI were updated locally. New tests cover bounds and
unknown fields, request/limit ordering, scope and encryption, editing/review
invalidation, admission races/refusal before writes, pending/init/sidecar/overhead
accounting, malformed quantities, shared budgets, diagnostics redaction and
missing permissions, partial-snapshot retention and offline parity.

Validation passed: **105 targeted backend recovery/notification/monitoring tests**,
Ruff checks/format, mypy across **210 source files**, function-body checks across
all **seven recovery modules**, and **43 frontend tests** plus type/lint/production
build. The backend image matches all 210 current Python source hashes. This is not
a claim that the entire historical backend suite was rerun.

### Fresh source and deliberate data loss

An isolated four-service namespace on Fedora's control plane used four newly
owned volumes under a unique validation directory. Actual available memory was
about 3.16 GiB before creation; admission passed. Grafana had sufficient resources,
while its archived readiness timeout stayed at one second so the new restore
review would explicitly change it to five seconds. Loki had persistent WAL;
Alloy discovery and read permissions were limited to the fixture namespace.
Prometheus scraped the fixture's services. The original monitoring namespace,
collection policies, credentials, addresses and firewall configuration were not
modified. The test repository/worker were on the separate Mac, outside the Fedora
source host/storage domain.

The real browser reviewed and typed-confirmed backup operation
`28350d09-6ab2-45c8-a685-3cba8d3fe2d5`. It succeeded and produced encrypted point
`40677abb-b8cd-40cb-bf6b-e324d220b99b`. Decryption, all component checksums, both
archived dashboard identities and persisted Alloy positions were verified before
source removal. The fixture's namespace/node/PVC/PV identities and deployment
templates were checked; only those four volumes were stopped, erased and removed
with their namespace/PVCs/PVs. The retained archive was not regenerated or retimed.

### App and worker restore results

The fresh replacement Kind cluster was imported into the app. Browser validation
proved that an oversized profile was rejected with no target namespace created,
that edits invalidated a prepared review, and that typed confirmation was needed.
The approved restore enabled the suggested profile with the real UI controls.

| Check | Actual result |
| --- | --- |
| Restore operation | `5f6c57e4-b219-4225-a5e9-b467bbff6568` |
| Approved review | `1f9dde6e-1804-45c1-b2cf-b77220640573` |
| Worker start UTC | `2026-12-06T19:49:03.312Z` |
| Terminal operation UTC | `2026-12-06T19:51:37.481Z` |
| Complete worker restore/verification | **153.818 seconds; 30-minute RTO met** |
| UI approval to terminal operation | **154.746 seconds, approximately 2m35s** |
| Backup age reported at recovery | **858 seconds, approximately 14m18s; 24-hour RPO met** |
| Stale-backup acknowledgement | Not used |
| Actual deployed Grafana settings | Requests 500m/512Mi, limits 2CPU/1GiB, timeout 5s, original pinned image |
| Workload state | All four services Ready, zero restarts |
| Data and collection | Historical metric/log fingerprints matched; new samples and recent target-namespace logs verified |
| Grafana | SQLite integrity ok; both original dashboard UIDs preserved; measured health latency 4.952ms |
| UI result | Both targets met and safe recovery diagnostics displayed |
| Access | Administrator controls/results work; viewer/operator API requests denied and controls hidden |

The initial harness encountered a status-poll timeout and a local Next proxy
ECONNRESET/HTTP 500. Durable records and a read-only browser check recovered status;
no accepted backup or restore was replayed, and the worker did not pause/restart.
The records above use durable worker/operation clocks, not the later browser
reconnection time. The backend operation itself had no failure. The private GET
poller now tolerates transient transport errors; this is not a claim of a general
proxy transport fix.

Cleanup removed the replacement connection/cluster/volumes, private kubeconfig
copies and the owned stopped UI rollback container. The updated UI remains on
localhost:3000. Both original Fedora nodes were Ready with **17 healthy active
pods**; local API/UI/Mailpit and Docker data services were healthy, no Kind clusters
remained, and both original and fresh archive checksums were unchanged. The
successful operations and encrypted fresh point remain available as evidence.
Private scripts/logs/screenshots/state stay ignored under
`.tools/observability-controls-live/`; keys and raw artifacts are not published.

Both default targets are now demonstrated together for this small prepared
Fedora-to-Kind fixture through the app/worker path. It remains a bounded
single-replica filesystem recovery contract, not a certification of arbitrary
capacity, HA, cloud/storage providers or physical-host power failover. Existing
Fedora monitoring still needs its separately reviewed selective Loki WAL/Alloy
readiness prerequisites before its first real-stack backup. Scheduled backups,
repository replication and external database recovery remain separate capabilities.
Thomas subsequently authorized committing and pushing this implementation and
its validation evidence.

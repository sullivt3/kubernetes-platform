# Observability host and storage loss recovery

The Monitoring page provides administrator-reviewed **Back up monitoring**, **Restore
to this cluster**, retention, and interrupted-source resume actions. Operations run
in the worker, have typed confirmation, recheck current grants/cancellation, and
retain safe operation results. This is separate from platform PostgreSQL backups
and Velero workload backups.

## Deployment and supported layout

Configure these on both API and worker:

```dotenv
OBSERVABILITY_DIRECTORY=/var/lib/kplatform/observability
OBSERVABILITY_RECIPIENT=age1...your-public-recipient...
OBSERVABILITY_IDENTITY_FILE=/run/secrets/observability-age-identity
```

Generate the identity with `age-keygen`; keep the private identity out of source
control and separately recoverable. API needs it to review a restore; workers need
it to restore. Backups use only the public recipient. Both processes need `age` and
`kubectl` on PATH (already packaged in the backend image), the same private mode
0700 repository, and capacity for private temporary plaintext staging plus the
encrypted archive. Crashes can leave staging; restrict/monitor that filesystem.
The supplied Compose file shares a dedicated recovery volume between API and worker; mount the separately managed identity read-only with a deployment override. Archives and their small public catalog files survive source-cluster removal.
Back up the management-plane database separately for audit and operation history.

**The worker and repository must be outside the source host/storage failure domain.**
Use a separate management host with a durable mounted repository, or independently
replicate that filesystem. Backup review requires this operator attestation; IP
addresses cannot establish physical storage independence. The implementation does
not provision off-site storage or configure S3 replication. It uses the project's
existing age archive tooling, rather than introducing another encryption stack.
Do not run the only repository/worker inside the cluster it must recover.

The supported data contract is four single-container, single-replica Deployments
in one namespace: Prometheus `/prometheus`, filesystem/TSDB Loki `/var/loki`, SQLite
Grafana `/var/lib/grafana`, and Alloy `/var/lib/alloy`. Each needs exactly one bound
filesystem PVC. Deployment names are configurable. Additional namespace NetworkPolicies, quotas and limit ranges require a separate security/capacity recovery contract and are refused. Namespace labels are preserved. Other stateful writers, HA,
external databases, distributed/object-storage Loki and arbitrary layouts need
separate recovery contracts. Every component needs an internal ClusterIP Service
for historical and readiness probes; the supplied Alloy manifest now includes one.

Loki must explicitly set `ingester.wal.enabled: true`,
`ingester.wal.dir: /var/loki/wal`, and
`ingester.wal.flush_on_shutdown: true`. These are now in the supplied manifest.
Applying that configuration to an existing installation is a maintenance change;
backup refuses a volatile/unknown WAL layout. Alloy must use
`--storage.path=/var/lib/alloy`. The historical log check requires existing lines
labeled with the source namespace; the supplied collector uses `namespace` labels.
A stack with different labels needs an additional explicit probe contract.

ConfigMaps, non-token Secrets, Services, monitoring service accounts and explicit
monitoring RBAC with read verbs are encrypted with the data. Kubernetes-generated root
CA ConfigMaps and service-account tokens are recreated by the replacement cluster.
Images are restored using their observed immutable repository digests. Host paths,
privileged monitoring containers and wildcard/write/Secret-reading RBAC and exec/attach/port-forward grants are refused. Existing `get nodes/proxy` grants, when required by the source Prometheus API-proxy scrape configuration, are shown explicitly in review and preserved. This is powerful kubelet access, not a read-only permission; see [Kubernetes API server bypass risks](https://kubernetes.io/docs/concepts/security/api-server-bypass-risks/).
Node-exporter/host agents and source-host provisioning remain separate prerequisites;
they are not recreated from a data-volume archive.

## Backup and recovery behavior

Backup review freezes Deployment/PVC identities, templates, images and configuration.
Collection stops first, then each data service stops before its volume is read.
Temporary, bounded Python helper pods mount source PVCs read-only, receive no
service-account token and transfer through authenticated Kubernetes exec. They
never receive archive keys or repository access. ACLs, extended attributes and host SELinux labels are not copied; replacement storage must supply appropriate mount labeling. File content, modes and ownership
are hashed. Only regular files, directories and contained relative symlinks are
supported; special files, escaping links and setuid files are refused. Transfers
are limited to 100,000 entries and 10 GiB of file content per volume.

A complete archive contains all four volume transfers, configuration, identities,
policy targets and frozen historical query digests. Publication is atomic and
follows helper cleanup and guarded source resumption/readiness. A failed transfer
is not a completed recovery point. Concurrent changes stop the operation; source
resume uses UID, template, owned pause marker and resource-version checks.

After a crash, retry first cleans owned helpers and attempts guarded source resume;
it refuses to silently start another backup. The catalog exposes interrupted
backups and an explicit reviewed resume action. A conflict requires manual source
inspection. Private incomplete staging is retained until reviewed resume/discard.
No force deletion or finalizer removal is used.

Restore accepts only a **new namespace**, fresh dynamically provisioned PVCs on a
selected StorageClass and a replacement node UID. It does not overwrite working
monitoring or change app connections. Source host/zone affinity is removed and the
reviewed replacement node is selected. Short Service names remain unchanged; source
namespace FQDNs and exact quoted namespace values in configuration are rewritten.
Other application-specific topology references need review/manual adjustment.

Before workloads start, all four volume digests and ownership are checked and
Grafana SQLite integrity/dashboard inventory is checked, including Grafana 13 resource-store dashboards. Optional offline Grafana restore disables automatic plugin downloads/update checks and uses bundled signing keys; recovered plugin files remain available. New restore reviews use one worker-start-to-final-verification budget, capped at 30 minutes. Decryption, admission, helpers, readiness and all data/dashboard checks share that budget; waits do not restart it. See [Grafana configuration](https://grafana.com/docs/grafana/latest/setup-grafana/configure-grafana/).

After startup, probes compare
historical Prometheus `up` samples and Loki query results at the frozen pre-backup
window, check Grafana database health and Alloy readiness, and check fresh metric
collection. Failures retain the accepted namespace/PVCs for inspection. A restore that was already attempted refuses write replay. Use **Verify retained restore** for a separate typed, read-only review bound to its namespace, workload and volume identities. This rechecks historical data, collection and preserved dashboard IDs without copying data or changing connections. The original failed operation remains in history, and verification reports total elapsed RTO including pauses. Use a fresh namespace when a new data restore is needed. Fresh log collection is checked in the replacement namespace. Host exporter coverage must also be checked
for the replacement environment before cutover.

Defaults are a 24-hour RPO and 30-minute RTO target, editable in review. Restore
reports actual backup age and worker recovery duration, with separate target-met
flags. RTO excludes human review and provisioning the replacement host/cluster.
Stale backups require explicit acknowledgement. These are targets, not guarantees.
Retention is a separate reviewed deletion of expired archives, protects the two
newest points per source namespace and requires a fresh point within RPO for the
namespace being expired. Recurring cold backups are now available through
[administrator-approved schedules](observability-schedules.md). Automatic expiry
and off-site repository replication are not configured by this feature.

## Reviewed Grafana settings, admission and diagnostics

When restoring from Monitoring, **Override archived Grafana sizing and readiness
timeout** is optional. Off preserves the archive. On proposes requests of 500m CPU
and 512 MiB memory, limits of 2 CPUs and 1 GiB, and a five-second readiness timeout.
The review shows archived/effective settings and the replacement capacity budget
before typed approval. Editing a field discards the prepared review. Images,
SQLite mode, database contents and unrelated workload settings are preserved.

The API uses strict integer fields under `grafana_settings` on a `restore` review:

```json
{
  "cpu_request_millicores": 500,
  "cpu_limit_millicores": 2000,
  "memory_request_mib": 512,
  "memory_limit_mib": 1024,
  "readiness_timeout_seconds": 5
}
```

CPU requests/limits must be within 100–16,000m / 100–32,000m, memory requests/limits
within 128–32,768 MiB / 512–65,536 MiB, and the readiness timeout within 1–15 seconds.
Requests cannot exceed limits. Overrides require the existing HTTP `/api/health`
probe; they cannot replace it with a TCP-only check. These bounds are validation
limits, not claims that any target can support those settings. The suggested
profile passed the bounded test fixture; production sizing needs its own budget.

The effective plan is bound into the encrypted review. Before creating resources,
the worker checks that plan again and repeats capacity admission against the same
node/StorageClass identities. Admission checks Ready/schedulable state, pressure
conditions, CPU reservations, restored memory budgets and pod slots. Existing
active pods and unassigned pending reservations count, including init/sidecar and
overhead requirements. The memory budget uses restored limits where supplied,
plus helper/reserve headroom. Inventories must be complete and quantities valid.
It does not reserve capacity atomically or establish physical VM/storage capacity;
other host applications and changes after admission still require monitoring.

Recovery cards link to operations, show current phases and expose bounded
administrator-only diagnostics: component readiness/restarts, categorized probe
failures, sampled Grafana memory/CPU/page faults and pressure averages when the
existing credentials permit node summary access. Metrics are best effort; the
feature adds no node-proxy grants. Unavailable readings stay unavailable. Raw logs,
Secret-bearing specs, HTTP headers and event messages are excluded. The latest
authorized snapshot remains in review progress after failure or budget expiry.
Normal completion now includes archived dashboard-UID and live SQLite checks in
the same restore operation; separate retained verification remains available.
Older pending reviews may require a new review after a recovery-helper update.

## Offline recovery without the platform database

Use only an archive from a trusted repository and a trusted recovery kubeconfig.
The offline tool requires the installed backend package, age, kubectl, the separately
held identity, a connected replacement cluster and a working StorageClass.

```sh
python -m app.modules.observability.cli inspect \
  --archive /recovery/BACKUP-ID.age --identity /secure/identity.age
python -m app.modules.observability.cli restore \
  --archive /recovery/BACKUP-ID.age --identity /secure/identity.age \
  --kubeconfig /secure/replacement.yaml --namespace monitoring-recovered \
  --node replacement-node --storage-class standard --confirm monitoring-recovered
```

`verify --archive /recovery/BACKUP-ID.age --identity /secure/identity.age
--kubeconfig /secure/replacement.yaml --namespace monitoring-recovered
--node replacement-node --confirm monitoring-recovered` checks an owned retained
restore without recopying data. Offline verification has no original operation
timer and reports RTO as unmeasured.

Offline `restore` also supports `--rto-minutes` (default 30, execution capped at
30 minutes) and the five explicit `--grafana-cpu-request-millicores`,
`--grafana-cpu-limit-millicores`, `--grafana-memory-request-mib`,
`--grafana-memory-limit-mib`, and `--grafana-readiness-timeout-seconds` options.
Without Grafana flags it preserves archived settings. Supplying any Grafana flag
enables the validated profile, filling omitted values with the suggested defaults
above. The CLI shares profile validation, capacity admission and the restore
verification budget; it prints effective settings/capacity in its result. These
flags are rejected for other actions. No WAL or image override is provided.

`resume-source --pause-state /private/working-ID/pause-state.json --kubeconfig
/secure/source.yaml --confirm SOURCE-NAMESPACE` removes only owned transfer helpers
and conditionally resumes the original source pause. It does not create a backup.
Do not share private staging, identity files, manifests containing Secrets, or raw
kubeconfigs in diagnostics.

## Verification boundaries

Archive round-trip, extraction abuse, ownership, source guards, scope/redaction and
review confirmation have automated coverage in `tests/test_observability.py`.
The [December 2 drill](observability-recovery-plan.md) destroyed only disposable
source data and verified restoration onto replacement storage. Historical metrics
and logs, fresh collection, SQLite integrity and two dashboards passed. RPO passed;
the 30-minute RTO was missed, including a usage-limit pause and startup failures.
A subsequent uninterrupted rerun also missed the target: Grafana remained unready
and the operation timed out after 31 minutes 5 seconds from approval, despite
preparing images before timing. Final application/dashboard verification did not
complete on that rerun. A December 6 Grafana-only diagnostic then passed with
corrected sizing/probe settings, without enabling WAL. A subsequent full
four-service engine drill using the same candidate profile passed all data,
collection and dashboard checks in **3 minutes 5 seconds**, meeting the 30-minute
RTO under its prepared-fixture conditions. Its reused archive was about four days
old, so the 24-hour RPO age check failed. The reviewed controls have since been implemented
and exercised through the real browser/API/worker path with a newly created
off-host backup and destructive loss of only the disposable source volumes.
**Both default targets passed:** backup age 858 seconds and complete worker
restore/verification 153.818 seconds (154.746 seconds from UI approval to terminal
operation). Historical data, fresh collection, SQLite integrity, both dashboard
identities and zero restarts were verified. The UI displayed both target results;
viewer/operator requests were denied. See [drill evidence](observability-recovery-plan.md)
for scope and retained historical failures. A pod restart with an intact PVC is not a host-loss
recovery test. Additional storage providers, HA layouts and physical-host failover
remain separate certifications.

Design references: [Prometheus storage](https://prometheus.io/docs/prometheus/latest/storage/),
[Grafana backup guidance](https://grafana.com/docs/grafana/latest/administration/back-up-grafana/),
[Loki WAL configuration](https://grafana.com/docs/loki/latest/configure/), and
[age](https://github.com/FiloSottile/age).


## Existing Fedora installation

The original running stack received selective maintenance on December 6, 2026:
explicit persistent Loki WAL settings and an internal Alloy readiness Service.
Historical metrics/log digests and fresh collection passed; collector policy,
namespace grants and all four PVC identities were preserved. Recovery inventory
and the administrator backup review now accept the original stack. With Thomas's
explicit payload/destination approval, its first real backup completed through the
browser/API/worker: recovery point `09c3de68-4fb3-4450-bd20-c5085ac02c19`.
Independent decryption, component/content hashes, archived Grafana SQLite/two
dashboard checks, source resumption and historical/fresh collection all passed.
The encrypted archive is about 42.4 MiB; the worker backup took about 2m21s.
This was not a new destructive restore or recovery-time measurement.
See the [original-stack runbook and validation record](fedora-monitoring-backups.md).
Reapplying the entire Alloy manifest can overwrite managed collection policies.
Earlier destructive recovery drills used an isolated compatible stack.

# Original Fedora monitoring: backup readiness

Maintenance validated on December 6, 2026 against `test-cluster`, namespace
`kplatform-monitoring`. This is the original monitoring installation, rather than
the disposable stack used by earlier recovery drills.

## Completed maintenance

- Both Fedora nodes were Ready and all four monitoring Deployments were available
  before maintenance.
- Added the internal `alloy:http` ClusterIP Service on port 12345, selecting the
  existing Alloy Deployment. It exposes the existing `/-/ready` endpoint without
  changing the collector template or collection policy.
- Copied the running Loki configuration into an immutable, versioned ConfigMap,
  changing only its WAL settings: `enabled: true`, `dir: /var/loki/wal`, and
  `flush_on_shutdown: true`. The directory is on Loki's existing PVC mount.
- Briefly stopped Alloy ingestion and enabled Loki's graceful-shutdown flush
  through `POST /ingester/prepare_shutdown` before changing the Loki config
  reference. The old Loki pod shut down normally; the replacement became Ready.
  Alloy was then returned to one available replica.
- Retired the obsolete Loki ConfigMap after verifying that no active pod or
  workload referenced it. Its exact prior object is retained privately for
  rollback. Keeping both old and new Loki configs would fail the recovery
  inventory's single-configuration guard.

The live Loki `/config` response confirmed the effective WAL settings. The
application recovery inventory and administrator backup review both accepted the
updated installation.

The selective update preserved the Alloy Deployment UID and complete spec,
existing Alloy ConfigMap contents, namespace Role/RoleBinding inventory, and all
four PVC UIDs/specifications. No persistent volume was replaced, emptied or
rebound. Grafana and Prometheus configuration were not changed. Do not reapply
the full Alloy manifests: doing so can replace managed collection settings.

## Verification

Bounded service probes captured historical Prometheus/log query digests before
the change and matched them afterward. Grafana database health and Alloy
readiness passed. Fresh metric timestamps and newly collected namespace logs
were also verified. A temporary, token-free, resource-limited log pod supplied
an end-to-end collection check; it was removed after validation. Temporary helper
resources and the temporary kubeconfig were also removed. Final state was two
Ready nodes and 17 healthy active pods, including all original monitoring services.

Raw snapshots, private cluster access and rollback material belong under ignored
`.tools/fedora-backup-maintenance/`, never in Git. The tutorial PDF/HTML are
separate local documentation changes and were preserved during maintenance.

## First original-stack backup

Thomas explicitly approved the original monitoring payload, including its Grafana
admin Secret, and the existing private encrypted repository on the management Mac.
A fresh administrator browser review and typed confirmation started the normal
API/Celery operation, which succeeded on December 6, 2026.

| Evidence | Result |
|---|---|
| Operation | `4b1afef8-15a5-4ca2-81a6-4b595771b99b` |
| Recovery point | `09c3de68-4fb3-4450-bd20-c5085ac02c19` |
| Worker interval | 23:06:31.210–23:08:52.597 UTC; about 2m21s |
| Encrypted archive | 44,432,152 bytes, about 42.4 MiB |
| Prometheus transfer | 28 entries; 42,147,692 file-content bytes |
| Loki transfer | 94 entries; 262,454 file-content bytes |
| Grafana transfer | 9 entries; 1,699,992 file-content bytes |
| Alloy transfer | 4 entries; 2,470 file-content bytes |

Independent post-backup checks verified the encrypted archive checksum, age
decryption, all four component archive hashes, and content/ownership digests
recomputed directly from each tar's entries. The archived Grafana database passed
SQLite integrity checking and contained both dashboard UIDs. Sensitive contents
were inspected only in private temporary staging and were not printed or committed.

The four source Deployments resumed to their exact reviewed specs and retained
their UIDs. Historical metric/log digests matched the backup's frozen queries;
fresh metric timestamps and newly ingested namespace logs passed. Collector
configuration, namespace grants, node/PV/PVC identities and volume bindings were
unchanged. Final state remained two Ready nodes and 17 healthy active pods.

The archive resides under ignored `.tools/observability-validation/repository/`.
Checksums of all three retained encrypted recovery points matched their catalogs.
Temporary decrypted staging, helper resources and the temporary kubeconfig were
removed. Keep the private recovery identity separately recoverable. Nothing was
published to GitHub.

This was a real original-stack backup and source-resumption check, not a new
destructive restore drill. Its backup duration is not a recovery RTO measurement;
the earlier isolated restore drill remains the evidence for bounded restore timing.

## Future backups and rollback

Use **Operations → Monitoring → Back up monitoring** and inspect the current
namespace/component/PVC identities and off-host attestation. The repository and
worker must remain outside the Fedora host/storage failure domain. Reviews expire;
prepare a new one after expiry or configuration changes.

For a failed backup, inspect its durable operation and interrupted-source state.
Use the existing reviewed source-resume path if required; do not blindly repeat
the transfer or change collection configuration while a backup owns the pause.

If maintenance must be reversed, first reconcile active backup operations. Restore
the private prior Loki ConfigMap only after checking its name/ownership, then
perform a guarded config-reference change and graceful rollout. Inspect active
references before removing the maintenance ConfigMap or Alloy Service. Do not
delete or reset PVCs to roll back a configuration change.

This maintenance establishes original-stack compatibility; it does not create
repository replication, a production HA layout or a new
destructive recovery certification. Namespace-scoped collection permissions in
other namespaces remain separately managed and are not implicitly recreated by
the observability archive's namespace-local recovery contract.

The subsequent [scheduling milestone](observability-schedules.md) exercised a real
clock-driven original-stack backup, point `c5f834e1-e017-4b16-a0da-f839590e32df`.
Archive integrity and source resumption/fresh collection passed. The schedule was
left paused at Thomas's explicit request; no unattended schedule remains enabled.

See [observability recovery](observability-recovery.md),
[recorded drill evidence](observability-recovery-plan.md), and
[Loki's documented operator endpoints](https://grafana.com/docs/loki/latest/reference/loki-http-api/).

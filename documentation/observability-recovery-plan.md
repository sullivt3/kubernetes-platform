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

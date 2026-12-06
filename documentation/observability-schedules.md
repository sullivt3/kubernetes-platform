# Scheduled monitoring backups

Administrators can approve daily or selected-weekday cold backups of the supported
Prometheus, Loki, Grafana and Alloy installation. This extends the existing
[recovery contract](observability-recovery.md); it does not schedule restoration,
retention deletion or repository replication.

Apply migration **0023**, then restart API, worker and scheduler. Beat dispatches
`observability.schedule` every 30 seconds. The normal worker executes the durable
two-step operation: fresh source review, then cold backup and guarded resumption.

## Configure and approve

1. Open **Operations → Monitoring → Observability recovery → Scheduled monitoring
   backups** on the intended cluster. Only organization/platform administrators
   with cluster-write authority can configure or inspect this sensitive feature.
2. Select **Create backup schedule**, enter the source namespace and four Deployment
   names, and choose an IANA timezone, local time, weekdays and RPO target.
3. Confirm the management worker and encrypted archive repository are outside the
   source failure domain. A second acknowledgement explicitly grants recurring
   monitoring pauses and export of metrics, logs, Grafana database/admin Secret,
   Alloy collector state and reviewed configuration/RBAC to the configured private
   repository.
4. Prepare a fresh backup review. Inspect exact component/PVC/node identities,
   immutable images, configuration/Secret names, monitoring grants, age recipient
   and repository path. Preparing a review does not pause or export the source.
5. Select **Approve recurring backups**, then type the namespace to enable the
   reviewed schedule. Editing any input invalidates the prepared review. A review
   consumed by recurring approval cannot also be used for a manual backup.

Schedules are unique per cluster/namespace, with at most twenty per cluster.
Recurring approval requires a current, active administrator account and a fresh,
unused review by that account. It cannot be granted from a restore/retention
review or another author's review. Concurrent edits use a revision precondition.
Changing recurring authority waits for active cluster operations to finish.

## What each run checks

The schedule encrypts its approved inputs and source binding using the existing
SecretStore. The binding includes namespace, Deployment, PVC/PV and node
identities; Deployment/PVC configuration; observed immutable images; configuration,
Secrets and monitoring RBAC; repository/recipient; and recovery helper hash.
It stores no plaintext Secret contents in public schedule metadata.

At execution, a fresh recovery inventory must match this approved binding before
any source pause. Drift, replacement objects, changed destination/key/helper or
unsupported layout stops the run. A compatible operator upgrade or collection
policy change therefore requires a fresh schedule review, not silent adoption.

The worker rechecks the approving administrator's current database permissions
and cluster scope. Disabled users, revoked access and changed target scope do not
retain recurring authority. Every run has a new encrypted review and operation,
retaining normal checkpoint, cancellation and interrupted-source recovery behavior.
The original manual review can expire without ending separately approved recurring
authority; each new run still performs these checks.

## Timing, overlap and recovery

- Rules use ISO weekdays, Monday 1 through Sunday 7. All days means daily.
- The shared workflow scheduling calculation skips nonexistent spring-forward
  local times and uses only the first occurrence of a repeated autumn time.
- Runs have a two-minute start window. Missed occurrences are skipped, including
  queue delivery too late to prepare a new run. There is no catch-up replay.
- A busy cluster is skipped, using the existing cluster-wide exclusive operation
  target. Concurrent scheduler ticks consume one durable occurrence and use a
  stable idempotency key. Queue outages retain the operation for existing dispatch
  recovery; they do not create duplicate cold backups.
- A failed or cancelled run pauses future scheduling and requires investigation
  and fresh approval. A later tick also checks the previous failure before
  dispatch, so a missed best-effort status hook cannot cause another attempt.
- **Pause schedule** stops queued/future starts. An already started cold backup
  continues its guarded source resumption. Pause is not the operation Cancel action.
  Do not shut down a worker while it owns a source pause.
- Re-enable through **Review / reapprove schedule**. The UI does not blindly revive
  old recurring authority. Active backup operations block replacement approvals.
- Restoring a platform database pauses these schedules and increments their
  revisions. Review/reapprove from the recovered manager after reconciling the
  original deployment; the recovered copy does not silently resume recurring exports.

If a source pause remains after an outage or revoked credentials, use the existing
reviewed resume procedure with current authority. Do not assume pause, failure or
operation cancellation can undo accepted actions. Keep private incomplete staging
protected until its recovery/discard procedure completes.

## Backup age and failure notifications

Each schedule shows its next occurrence, last operation and last completed outcome,
latest completed recovery point, current age and Fresh/Stale/Missing state against
its RPO. Recovery points are filtered by organization/project, source cluster and
namespace. Incomplete staging is never a completed point. Age is measured from the
backup's data timestamp, not from the end of its transfer.

Choose an RPO with margin for backup duration, skipped/busy occurrences and DST.
A daily backup with an exact 24-hour RPO can briefly become stale before the next
point is published; this UI does not conceal that interval. Freshness reflects the
completed repository catalog, not continuous checksum scanning of stored archives.

On **Alerts → External notifications**, select the **backups** source, or retain
the all-sources selection, on a separately reviewed enabled destination. Existing
sustain, severity, attempt budgets, rate limits, encrypted delivery and uncertain
retry rules apply. A paused destination does not send recurring messages.

Fixed findings cover failed/cancelled scheduled backups, missing/stale recovery
points on enabled schedules, and schedules needing reapproval after authority loss.
Notification payloads exclude namespace, schedule names/IDs, logs, Secret values,
archive contents and raw failure messages. A prior failure is not resolved merely
because a new run is queued. It remains the last completed outcome until a later
successful run. Paused schedules retain backup-age visibility; ordinary manual
pause does not create a stale-backup notification.

Backup observations use database/repository state and can still be delivered when
the managed cluster API is unreachable. Durable failure findings also remain
deliverable if the repository is unavailable; enabled schedules can report a fixed
repository-unavailable warning. Coverage remains unavailable in that case, so it
cannot create a false resolved event. SMTP transport success is not public inbox receipt. The local
environment uses Mailpit with no external relay.

## Deployment boundaries

Backups pause monitoring, so select a suitable maintenance time. This feature does
not replicate the archive filesystem, manage an external SMTP provider, delete
old archives, provision replacement infrastructure or establish management-plane
HA. Repository capacity and external archive/key protection remain operational
responsibilities. Retention stays a separate administrator-reviewed action.

The original Fedora installation's compatibility and first manual backup are
recorded in [its runbook](fedora-monitoring-backups.md).

## Validation — December 6, 2026

The 169-test shared scheduler/recovery/notification/workflow/schema run passed,
as did an additional notification-during-API-outage test and a 38-test follow-up
scheduler/platform-recovery/notification run. These runs overlap; their counts
are not additive. Ruff/format, mypy across 212 backend files and function-body
checks of nine observability modules passed. All 43 frontend tests, type checks,
lint and production build passed; backend packaging also passed.

The real scheduler and worker rejected a harmless unmounted ConfigMap added after
approval, before pausing any source Deployment, and paused future scheduling.
Operation `e347424f-43e9-4a61-968a-32b79c13b93d` remains as the expected refusal.
A dedicated temporary Mailpit destination captured the exact firing delivery ID,
fixed failure summary and redacted payload through the normal outbox.

After exact owned-marker removal, the real GUI verified review invalidation on
edit, typed namespace confirmation and fresh recurring approval. Without changing
the database cursor or invoking the tick manually, the next actual UTC occurrence
created operation `0a5e2ffa-48dc-49cc-8239-a3c289a32a1e`, which succeeded in about
3m01s of worker time. Recovery point `c5f834e1-e017-4b16-a0da-f839590e32df` contains
50,762,024 encrypted bytes. Independent age decryption, all component archive
hashes and recomputed transfer-content digests passed, along with archived Grafana
SQLite integrity/two dashboards, historical data and fresh metric/log collection.
This backup duration is not a restore RTO measurement.

GUI pause and Fresh status passed. Viewer/operator schedule inventory, approval
and pause requests were denied; controls were hidden. The validation schedule is
retained **paused**, as Thomas requested. Its test clock time is not a production
recommendation. The temporary notification destination, log pod, drift marker,
helpers, decrypted staging and kubeconfig were removed. Original Fedora remained
two Ready nodes and 17 healthy active pods; all four retained encrypted archives
matched their catalog checksums. Original collection policy/grants and volume
identities were preserved. Raw evidence stays private and ignored.

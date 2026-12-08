# Phase 1 Step 9 live validation

Completed December 8, 2026 against baseline `16b24c9`. This qualifies the supported
Phase 1 flows in the existing local management environment and two-node Fedora
cluster. It is not a production/HA certification, provider matrix test or actual
Fedora control-plane outage. The subsequent [Step 10 closure review](phase-1-closure.md) records functional
completion under these qualification limits.

## Environment and isolation

Preflight verified the local UI/API, one native API/worker/scheduler process per
role, healthy PostgreSQL/Redis/Keycloak/Mailpit containers, no active operations or
Command Center sessions, and paused monitoring backup schedules. Fedora had two
Ready nodes and 17 healthy active Pods.

A temporary loopback TCP forwarding endpoint relayed TLS bytes to the original
API. Certificate verification stayed enabled, using the original API's certificate
hostname/IP and CA. No TLS termination, original registration edits, host networking
changes, node reboots or workload deployments were needed. Only disposable
registrations used the forwarding address.

The certificate import reused the source's supported client-certificate material
in memory, creating an independently encrypted temporary platform credential.
For token import, the drill created an owned namespace, ServiceAccount, ClusterRole
and ClusterRoleBinding. The role granted only the required read/list inventory,
Deployment/metrics and limited readiness/distribution-discovery access; it granted
no Secret access or workload mutation. A 15-minute TokenRequest supplied the token
in memory. No raw kubeconfig, token or private key was written to the evidence
files or documentation. Browser file upload used an in-memory buffer.

## Fresh execution evidence

| Flow | Result |
|---|---|
| Administrator certificate paste import | Kubeconfig context inspection, import submission, encrypted credential creation and real Celery connection operation succeeded through the relay. |
| Operator token file import | In-memory file upload/context inspection, independent encrypted credential and real Celery connection operation succeeded with the temporary read-only identity. |
| Real worker evidence | Two import operations and two post-outage reconnect operations succeeded, each with a worker identity. Inline orchestration was disabled. |
| Administrator/operator/viewer reads | Live health, Nodes, namespaces, Pods, events and topology APIs returned successfully. All three roles exercised overview/utilization, selected-cluster Node search, the correctly pinned Node dialog and reload. Viewer keyboard selection worked. |
| Viewer restrictions | Import page showed access restriction and direct import POST returned 403. Imported-node mutation controls were absent; no node/workload actions were executed. |
| Original namespace/Pod UI | Each role followed namespace→Pods links, selected a node filter, refreshed, reloaded and cleared filters; the default namespace's empty Pod list was verified against a current API read. Events and topology refresh controls and mobile overview layouts passed. |
| CPU/memory and storage | Metrics-server readings were unavailable; live views showed requests/allocatable resources and the explicit unavailable-measurement notice. Viewer addon-install control stayed disabled. The original configured Prometheus `node_disk` query returned usable measured filesystem series. No addon was installed or monitoring configuration changed. |
| Isolated failure | Stopping only the temporary forwarding listener made the disposable health request return 503 with retained last-known data and an unavailable observation. All three roles saw the unreachable-cluster view. The management dashboard remained usable without a false all-clear. |
| Independent access/search | Original direct cluster health and platform readiness remained 200 during the forwarding outage. Broader Node search reported partial coverage and retained results from the original direct registration. All registrations refer to the same physical Fedora cluster; independence here is the API access path, not a second physical cluster. |
| Recovery | Restoring the same forwarding endpoint and submitting reconnects produced two successful worker operations and current successful live observations. Viewer live metadata recovered. No original endpoint, certificate or host networking change was used to recover. |

The connection-refusal sequence was bounded and completed quickly in this run;
it is not a universal timeout/RTO claim. Slow, forbidden, large-list, stale-clock,
out-of-order and cross-tenant edge cases retain their separately identified
Step 8 automated/fixture evidence. They were not induced on the real Fedora
workloads. Accurate measured CPU/memory values remain fixture evidence while the
live environment's metrics source is unavailable.

## Cleanup and postflight

Both temporary registrations and their two independent encrypted credentials were
removed through normal unregister. Cleanup checked owned Kubernetes object UIDs
and ownership labels, deleted only those objects, and verified their absence.
The temporary namespace (including its automatically created children), service
account, ClusterRole and binding are gone. The token's authorization was removed
with the identity/binding cleanup, and the local forwarding listener was stopped.
All test application sessions logged out.

The original registration's credential ID, endpoint/TLS overrides and encrypted
credential bytes remained unchanged. The original active Pod UID set was preserved.
Final checks found two Ready nodes and 17 healthy active Pods, no drill cluster/
credential/RBAC leftovers, no active operation/Command Center session, and paused
backup schedules. UI/API readiness and one native process per role passed.

No application code, dependency, migration, backend process configuration, UI
image, host networking or persistent monitoring/backup policy changed. UI remains
`kplatform-test-ui:phase1-step8`; PID handoff remains
`.tools/notifications-validation/local-pids.json`. Earlier Step 8 automated checks
were retained rather than claimed as a newly rerun test suite.

Private drivers and allowlisted journals/results are ignored under
`.tools/phase1-step9-validation/`: `preflight.json`, `live.json`, `views.json` and
`postflight.json`. The first disposable setup was cleaned up after a validation
kubeconfig used a null TLS name; the corrected run used the original verified
hostname/IP. A supplemental browser assertion was corrected to use the actual
Pod link instead of a button. Both were harness corrections; no application fix
was required.

Step 9 is complete within this scope. The subsequent [Step 10 review](phase-1-closure.md)
reconciles the final requirement/evidence matrix, supported limits and usage and
declares functional Phase 1 complete. Existing production review findings and the deferred independent
backup repository remain unchanged.

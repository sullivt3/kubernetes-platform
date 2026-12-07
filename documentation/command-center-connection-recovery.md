# Recover Command Center cleanup after an API address change

Use this when a registered cluster's API address has changed permanently and
Command Center sessions remain **closing** because cleanup cannot reach the old
address. Ordinary connection edits and unregister/delete remain blocked until
owned cleanup finishes.

## Administrator procedure

1. End active sessions in Command Center. Wait for starting/running operations to
   finish. Sessions must all be closing; this recovery flow cannot move live shells.
2. Open the cluster's **Settings → Connection**. Enter the replacement HTTPS API
   address and the TLS server name from its existing certificate when needed.
3. Select **Verify recovery endpoint**. This reads the candidate through the
   registration's existing encrypted credentials and CA trust. It does not change
   the connection or any Kubernetes objects.
4. Review the old/replacement addresses, TLS name, recorded cluster identity,
   affected namespaces/profiles and expiry. Type `RECOVER <cluster-name>` and
   select **Save recovery connection** within fifteen minutes.
5. Return to Command Center and wait for sessions to become **closed**. A saved
   connection means cleanup was requested; it does not prove cleanup completed.
   Network failures, changed ownership and finalizers can keep sessions closing.

Only platform administrators can review/apply recovery, within their selected
organization/project. Operators, viewers and organization administrators cannot
use it. Reviews belong to their author and cluster. No new kubeconfig, CA,
credential, insecure-TLS option or replacement cluster is accepted by this flow.
If recorded identities are missing or inconsistent, investigate manually instead
of changing the database or bypassing cleanup guards.

## Verification and transaction boundaries

The candidate must present a valid certificate under the existing CA and TLS name.
Its `kube-system` namespace UID must match the recorded UID of every pending
session. Existing disposable namespaces and grant objects must carry the session
ownership label and their recorded UID. Missing resources are allowed: cleanup
may already have removed them. An existing resource with no recorded UID is refused.

Scoped read-only sessions also retain their application namespace UID checks. A
replacement application namespace is accepted only when both old scoped Role and
RoleBinding are already absent. Recovery never adopts a replacement grant or
removes an application namespace.

Confirmation locks the cluster, affected session rows and stored credential/provider
records, then checks expiry, author, permissions, active operations, reviewed
connection/credential/provider state and the pending session set again. It repeats
the candidate identity reads before committing the connection and an audit record
in the same transaction. Reviews are single-application records: replay returns
the accepted receipt and cannot revert a later connection edit. Review or probe
failure leaves the old connection intact; raw candidate responses are withheld.

The existing cleaner runs after commit and is also retried by the scheduler from
durable closing rows. It revokes only owned grants and deletes only owned runtime
namespaces using identity preconditions. It preserves finalizers, reports closure
only after resources disappear, and keeps normal connectivity/deletion guards
in effect while any session is still open. A connection recovery receipt does
not extend a session lease or issue another delegated token.

The candidate must actually reach the same cluster with its existing trust and
credentials. This does not repair control-plane addresses, load balancers, host
networking, certificates or replaced clusters. It is not broader HA/provider/CNI
qualification or a management-host-loss drill.

## API

- `POST /api/v1/clusters/{id}/connection/recovery/review`:
  `{ "server_override": "https://new-api.example:6443", "tls_server_name": "api.example" }`
- `POST /api/v1/clusters/{id}/connection/recovery/apply`:
  `{ "review_id": "<review UUID>", "confirm": "RECOVER <cluster-name>" }`

Review returns the fifteen-minute expiry and the non-secret review summary.
Apply returns the cluster ID, affected session IDs and `cleanup_requested: true`.
Poll existing Command Center session inventory for final status. Successful
replay returns the same receipt without reapplying the connection.

Encrypted payloads reuse the existing reviewed-operation storage; no database
migration is required. Audit actions are `command_connection_recovery.review`
and `command_session.connection_recovered`; existing per-session cleanup audit
records remain authoritative for closure.

## Verification

Automated regression coverage lives in
`backend/tests/test_command_connection_recovery.py`, alongside the existing
session/access/connection tests. It exercises an unavailable old endpoint,
read-only candidate checks, wrong cluster/owned-resource identities, scoped grants,
missing identities, stale/expired reviews, credential drift, authorization,
author/organization isolation, confirmation, replay and pending finalizers.
December 7, 2026 validation passed 123 combined backend regressions (25 recovery
cases), whole-backend Mypy for 213 source files, an explicit recovery-module body
check, Ruff/format/compilation, and frontend typecheck/lint/49 tests/production
build. The live browser test used a disposable registration of the original
Fedora cluster through a local TCP forwarding address. Disabling that address
left a real session closing. Ordinary connection editing was refused; review,
typed confirmation and cleanup through the verified original API address passed.
The owned namespace and ClusterRoleBinding were confirmed absent, the original
registration/credentials were preserved, and operator/viewer controls and review
requests were denied. The temporary registration and test login were removed.
Final state: two Ready Fedora nodes, 17 healthy active pods, and paused backup
schedules. That initial run proved the local administrator recovery path. The
scoped-operator follow-up below subsequently closed its separate live-validation gap.

### Live namespace-scoped operator recovery — December 7, 2026

A real operator prepared and attached a `namespace-readonly` session assigned to
a disposable application namespace. The session's actual delegated credential
was used for authorization checks; controls were not merely hidden in the UI.
Pods, Services and Deployments could be listed in the assigned namespace (HTTP
200). Ten forbidden requests returned HTTP 403: reads in another namespace,
cluster Nodes, Secrets, ConfigMaps, the runtime namespace, pod logs, pod exec,
the scoped RoleBinding, ServiceAccount token creation and a dry-run Pod creation.
No cluster-wide binding was created.

Disabling only the temporary registration's local forwarding address left the
operator session closing. Ordinary connection editing was blocked. The operator
could neither review nor apply recovery (HTTP 403); a platform administrator used
the browser to review the correct scoped session and type the confirmation phrase
before saving the verified original Fedora API address.

The existing cleaner removed the application-namespace RoleBinding and Role.
An assigned-namespace Pod read using the same delegated credential then returned
HTTP 403. A temporary metadata finalizer on the owned runtime namespace remained
intact, and the session stayed closing while that namespace was terminating.
After removing only the drill's own finalizer with UID/resource-version checks,
normal cleanup confirmed the runtime namespace was absent and marked the session
closed. The product cleaner preserved finalizers and required confirmed resource
absence before closure.

Before removing the test fixtures, the application namespace's UID and a
non-sensitive ConfigMap marker's UID/data were confirmed unchanged. The namespace,
assignment, temporary registration and test browser logins were then removed,
preserving the original shared encrypted credential and cluster settings.
Final checks found two Ready Fedora nodes, 17 healthy active pods, no active
Command Center sessions/operations and paused backup schedules. No application
code or configuration changes were needed; the existing regression suite was not
rerun for this validation-only follow-up. Private metadata and screenshot evidence
are ignored under `.tools/scoped-connection-recovery/`; delegated credentials
remained in memory and were never written to those artifacts.

This validates scoped endpoint recovery on the local/Fedora setup. A separate
[scoped total-management-outage drill](command-center-total-outage.md#scoped-validation-record--december-7-2026)
subsequently passed on December 7. HA replicas, other providers/CNIs and physical
management-host loss still require their own validation.

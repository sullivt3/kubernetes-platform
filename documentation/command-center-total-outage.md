# Command Center: total management outage drill

This is a bounded local validation of the independent session backstops when the
management API, Celery worker and scheduler are all unavailable. It complements
the [earlier individual-process recovery scenarios](command-center-recovery.md).
It does not establish management-plane HA or physical-host disaster recovery.

## Scope and safety

- Use only the documented isolated local PostgreSQL/Redis stack on ports 55432
  and 56379, with the `kplatform-test` Redis Compose label and exactly one local
  API, worker and scheduler.
- Require no active operations or interactive sessions and keep monitoring backup
  schedules paused. Do not run regression suites concurrently with this drill.
- Create one temporary imported registration of the existing Fedora cluster,
  sharing its existing encrypted management connection. Do not alter the original
  registration, machines, networking, workloads or monitoring volumes.
- Prepare a real administrator-profile Command Center session, verify initial
  delegated API access, and attach through the browser before stopping services.
  Repository access and transcript recording remain disabled.
- Stop the worker and scheduler before the API, preventing browser-disconnect
  cleanup from racing the intended outage. Leave Kubernetes, PostgreSQL, Redis,
  Keycloak, Docker and the frontend running.

The normal session lifetime, pod `activeDeadlineSeconds`, and requested delegated
token lifetime are **600 seconds**. The harness checks the actual JWT's issued/expiry
span and the server-returned expiration without saving the credential. It does
not shorten timers, edit a lease, advance clocks or manually trigger cleanup to
pass the outage phase.

## Independent observations

During the outage, use the trusted management Kubernetes connection directly from
the drill driver. At each observation, verify the original service PIDs are gone,
API liveness is unavailable, and the owned namespace, pod and binding identities
remain unchanged. Binding subjects must remain intact until recovery so token
denial cannot be attributed to platform RBAC revocation.

Observe both TokenReview authentication and an actual delegated node-list request.
Record only booleans, HTTP status, safe error categories and timestamps. A pass
requires a real expiration-category rejection, not simply a lost management
WebSocket or a forbidden request caused by missing RBAC. Report observed timing
relative to token expiry rather than assuming rejection at an exact millisecond.

The actual runtime also executes `sleep 600`; a natural process exit alone would
not prove kubelet deadline enforcement. A separate **token-free** control pod in
the owned disposable namespace uses the same normal 600-second deadline and a
longer `sleep 1200`. It mounts no credentials, has no token automount or host
volumes, and retains the runtime's non-root security/resource restrictions. The
control must reach `Failed / DeadlineExceeded` while all three management roles
are still down. Record the actual runtime's own terminal state separately.

Namespace/grant deletion is not expected during total management loss. The
backstops limit runtime and credential lifetime; the restored manager must later
remove owned resources. A terminal pod is not evidence that its namespace, Secret
and binding were already cleaned up.

## Run

```sh
source scripts/dev-env.sh
python scripts/check-command-total-outage.py --cluster test-cluster --preflight-only
python scripts/check-command-total-outage.py --cluster test-cluster --allow-local-test-disruptions
```

Allow roughly 11–12 minutes after preparation for the real-time backstops, plus
recovery. The bounded driver allows additional observation time for expiry and
kubelet processing; it does not change the product's configured lifetime.

Private metadata is journaled atomically under ignored `.tools/command-total-outage/`.
Credentials stay in memory; do not print browser/request exceptions, Secret data,
raw kubeconfigs or arbitrary token-review errors. Existing private native process
logs are appended under `.tools/command-recovery/`. An existing journal blocks a
blind rerun: inspect and retain the prior evidence before preparing another drill.

## Recovery and acceptance

The driver restores the local API, worker and scheduler in `finally` and updates
the native PID handoff at `.tools/notifications-validation/local-pids.json`.
Observe the real scheduler automatically closing the expired session and removing
the exact owned namespace and cluster binding. A manual cleanup fallback protects
the environment but does **not** count as passing automatic recovery.

Verify final delegated access is denied, the temporary imported registration is
removed, no active session leases remain, API readiness is healthy, backup
schedules remain paused, and the original Fedora cluster still has its expected
two Ready nodes and 17 healthy active pods. Preserve operation/audit history.

If the driver itself is killed, its `finally` block cannot guarantee restoration.
Inspect the private journal and actual process identities, restore the local roles,
then reconcile owned resources through the normal guarded session cleanup. Never
remove unrelated namespaces, bindings or finalizers to force a successful result.

## Validation record

**Passed on December 6, 2026, America/New_York.** The actual outage ran from
19:04:05.478 to 19:14:57.897 EST, about 10m52s. All three roles stayed down
through the backstop observations; an independent process scan also found zero
API/worker/scheduler processes. Direct Kubernetes checks during the outage found
the original two Ready nodes and 17 healthy active pods.

| Observation | Actual result (December 6, EST) |
|---|---|
| Session | `7628a341-a3a3-4a37-b677-a0291069d140`, attached through the real browser |
| Token issuance / JWT expiry | 19:03:53 / 19:13:53; exactly 600 seconds in the claims |
| Real runtime | `Failed / DeadlineExceeded`; container finished 19:13:56, first terminal observation 19:13:58.838 |
| Token-free control | `Failed / DeadlineExceeded`; container finished 19:14:03, first terminal observation 19:14:05.003 |
| Actual credential denial | 19:14:57.895; TokenReview returned unauthenticated with an expiration-category error, and the real delegated read was HTTP 401 |
| Grant during denial | Same binding UID and subjects; namespace/pod identities still present, so platform cleanup did not cause the rejection |
| Recovery | API, worker and scheduler restarted; automatic scheduler cleanup passed, with no manual fallback |
| Final checks | By 19:15:12, original Fedora was two Ready nodes / 17 healthy active pods; later independent postflight also confirmed API/UI readiness, one process per role and no active operations/sessions or shell namespaces/grants |

The normal pod deadlines were not reduced. Both container finish times were about
603 seconds after their pod start times; polling observed terminal state a little
later. The control's longer sleep rules out natural `sleep 600` completion as the
explanation for its terminal state. The real runtime independently reported the
same deadline reason.

### Expiry timing finding

The first observed expiration rejection was **64.895 seconds after the JWT expiry
claim**, about 665 seconds after issuance. This is a measured rejection boundary,
not proof of a strict 600-second API-access cutoff. Both pods had already stopped
while the copied delegated credential was still briefly accepted. No credential
refresh or RBAC alteration occurred.

This delay is consistent with the tested Kubernetes service-account validator
calling JWT claim validation with its default one-minute leeway, plus server-clock
and sampling differences. See the [Kubernetes 1.37.2 validator](https://github.com/kubernetes/kubernetes/blob/v1.37.2/pkg/serviceaccount/claims.go)
and the [JWT library's validation/leeway contract](https://pkg.go.dev/gopkg.in/go-jose/go-jose.v2/jwt#Claims.Validate).
The drill establishes actual independent expiry enforcement in this environment;
it does not replace the observed result with an exact theoretical deadline.

The temporary imported connection and all owned namespace resources/bindings were
removed. Operation/audit history remains. The original connection, credentials,
workloads and collection configuration were preserved. Monitoring backup schedules
remain paused, and repository replication remains deferred.

A final real Keycloak administrator sign-in and session-specific logout also
passed after recovery.

Private evidence: `.tools/command-total-outage/state.json`,
`independent-process-scan.json`, `independent-cluster-scan.json`, `postflight.json`
and `driver.log`. These include safe metadata only; the delegated credential was
never written into this evidence. Ruff, formatting and Python compilation checks
passed for the new harness, along with both read-only preflights and the full live
drill. No application source, runtime image, session lifetime or migration changed.

That December 6 run qualifies the local single-manager/Fedora administrator-session
case. The scoped-operator follow-up below subsequently qualified the local scoped
case. Physical management-host loss, HA replicas, managed clouds and other CNIs
remain separate validation work.

References: [Kubernetes service-account tokens](https://kubernetes.io/docs/reference/access-authn-authz/service-accounts-admin/)
and [pod lifecycle](https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/).

## Namespace-scoped operator follow-up

The scoped follow-up uses a real `namespace-readonly` operator session attached
through the browser, an administrator-assigned disposable application namespace,
and the same normal 600-second token/runtime deadlines. It retains the token-free
control pod and independent observations used by the administrator drill.

Before stopping management, use the actual delegated credential to verify allowed
Pods/Services/Deployments reads and denial of cross-namespace reads, Nodes,
Secrets, ConfigMaps, runtime resources, logs, exec, RBAC reads, token creation and
workload mutation. During the outage, repeatedly check assigned Pod reads and
forbidden cross-namespace, Secret and Node reads. Keep the scoped Role UID/rules,
RoleBinding UID/subjects/reference, runtime namespace and application namespace
identities unchanged. No cluster-wide grant may exist.

Acceptance requires an expiration-category TokenReview failure and HTTP 401 on a
previously allowed assigned-namespace read while the scoped grants still exist
and all management roles remain down. A forbidden request returning 403 alone
does not prove expiration. Observe the actual runtime's terminal state and the
token-free control's `DeadlineExceeded` independently, with unchanged timers.

After restarting management, observe automatic cleanup of the runtime namespace
and application-namespace Role/RoleBinding. A manual fallback does not count as
passing automatic recovery. Verify the application namespace and non-sensitive
ConfigMap marker retain their UID/data before voluntarily removing test fixtures.
Preserve the original registration and encrypted credential, pause backup
schedules throughout, log out only the test browsers and update the PID handoff.

### Scoped validation record — December 7, 2026

**Passed.** The real outage ran **10:57:52.088–11:08:48.770 EST** (10m56.682s).
The driver recorded 85 observations with the original manager PIDs absent and
API liveness unavailable. An independent mid-outage process scan found zero
management processes, two Ready Fedora nodes and 17 healthy original active pods.

| Observation | Actual scoped-session result (EST) |
|---|---|
| Session | `7b9679c0-1a5d-49d6-a5a3-74791b4ba629`, real operator profile, browser-attached |
| Token issuance / JWT expiry | 10:57:42 / 11:07:42; unchanged 600-second claim span, matching returned expiration |
| Initial permissions | Assigned Pods/Services/Deployments reads: HTTP 200; ten forbidden resource/verb requests: HTTP 403; no cluster-wide binding |
| Restrictions during outage | Assigned Pod reads remained HTTP 200 while the token was accepted; other-namespace, Secret and Node reads remained forbidden |
| Actual runtime | Pod `Failed / DeadlineExceeded`, first observed 11:07:45.350; container exited `Completed / 0` at 11:07:43, 601 seconds after pod start |
| Token-free control | Pod `Failed / DeadlineExceeded`, first observed 11:07:51.590; container exit 137 at 11:07:51, 603 seconds after pod start, despite its `sleep 1200` command |
| Actual token denial | 11:08:48.770: TokenReview unauthenticated with `expired` category and HTTP 401 on the previously allowed Pod read |
| Grants at denial | Scoped Role UID/rules and RoleBinding UID/subjects/reference unchanged; runtime/application namespace identities unchanged; no cluster-wide grant |
| Recovery | All three local roles restored; normal scheduler cleanup removed the runtime namespace and scoped Role/RoleBinding without manual fallback |
| Preservation | Application namespace and non-sensitive ConfigMap marker retained their UID/data before voluntary fixture removal; original cluster settings and encrypted credential unchanged |
| Final state | Independent postflight: one process per role, UI/API ready, zero active operations/sessions, fixture/assignment/namespaces/grants absent, two Ready nodes and 17 healthy active pods; backup schedules paused |

The actual runtime's container completed its normal sleep; that exit alone does
not establish forced deadline termination. Its pod reported `DeadlineExceeded`,
and the separate longer-running control establishes kubelet deadline enforcement.

Token rejection was first observed **66.770 seconds after the JWT expiry claim**,
about 667 seconds after issuance. Both pods had already stopped while the copied
credential was still briefly accepted within its read-only scope. This supports
the earlier expiry-timing caveat; it does not establish an exact 600-second API
access cutoff. Grant revocation or deletion did not cause the observed expiration
rejection because grants/identities stayed intact and management remained down.

Private allowlisted evidence is under ignored `.tools/command-scoped-total-outage/`:
`state.json`, `driver.log`, `operator-attached.png`, `independent-midpoint.json`
and `postflight.json`. The private driver reused the existing guarded process,
TokenReview and pod-summary helpers. Delegated credentials stayed in memory;
metadata/log JWT-pattern checks passed. Ruff, formatting, Python compilation and
read-only preflight passed. No application source, image, configuration, lifetime
or migration changed, and no regression suite ran during the outage.

The temporary assignment, registration, application namespace and both test browser
sessions were removed. Current native PIDs are recorded at
`.tools/notifications-validation/local-pids.json`; services were restored normally
and their existing logs append under `.tools/command-recovery/`.

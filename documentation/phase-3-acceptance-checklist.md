# Phase 3 acceptance checklist

**Established:** December 15, 2026, against baseline `ac7c813` and the
[Phase 3 completion plan](phase-3-completion-plan.md).
**Step 1: complete — acceptance contract, evidence ownership and live gates documented.**
**Steps 2–12: unstarted. Phase 3 functional acceptance is open.**

Thomas authorized Step 1. This step read source and tests and made one read-only query of the
platform database (the worker1 preflight below). It did not implement application behavior, run
tests, change infrastructure or contact a host. Every criterion below starts unchecked, including
those with existing foundations; each needs recorded evidence before closure. Step 1 completion
means the contract exists, not that the product passes it.

## Requirements and evidence ownership

The roadmap's Phase 3 requirements are SSH machines, inspection, network discovery and the Local
Docker provider. The plan adds the hardening carryovers: host-key trust, the credential lifecycle,
operation recovery, and authorization and tenancy.

Proxmox and the AWS, Azure and GCP foundations are
[future development](phase-3-completion-plan.md#future-development-not-in-this-plan). They keep
their code, simulator tests and **preview** label, and they have no criteria here.

"Owner" means the delivery step responsible for the behavior and its evidence.

| Group | Current source and test anchors | Gap / evidence owner |
|---|---|---|
| P3-01 Machine inventory workspace | [Machines UI](../frontend/features/infrastructure/machines.tsx), `/infrastructure/machines/[id]`, [routes](../backend/app/api/routes/machines.py) | Step 2: the list keeps no state in the URL (no `useSearchParams` in the infrastructure features); lifecycle, inspection, liveness and power are shown side by side but not defined as separate facts |
| P3-02 SSH trust | [SSH executor](../backend/app/modules/infrastructure/ssh.py), [host access](../backend/app/modules/infrastructure/access.py); `test_machine_health.py`, `test_machine_addresses.py` | Step 3: trust on first use only; no expected-fingerprint input; re-trust is type-to-confirm but its audit content is not yet verified |
| P3-03 Credentials | [Credential service](../backend/app/modules/credentials/service.py), [routes](../backend/app/api/routes/credentials.py), [credentials UI](../frontend/features/security/credentials.tsx) | Step 4: deleting a credential in use is **already refused**, naming its users (`used_by`), and `rotated_at`/`last_used_at` exist. Missing: a usage view before deletion, re-validation after rotation, and redaction tests across all kinds |
| P3-04 Inspection | [Facts](../backend/app/modules/infrastructure/facts.py), [Fedora guide](fedora.md) | Step 5: publish the OS matrix and check meanings; keep failed or partial inspections from showing old facts as current |
| P3-05 Connectivity health | [Health](../backend/app/modules/infrastructure/health.py); `test_machine_health.py` | Step 6: freshness shown in the UI; separation from power and node state; a measured bound for larger fleets |
| P3-06 Address change and removal | [Machine service](../backend/app/modules/infrastructure/service.py); `test_machine_addresses.py` | Step 6: refusals name the blocking operation or cluster; the UI states that only the platform record changes |
| P3-07 Network discovery | [Discovery](../backend/app/modules/infrastructure/discovery.py), [discovery UI](../frontend/features/infrastructure/discovery.tsx); `test_infrastructure_providers.py`, `test_provisioning_api.py` | Step 7: results only exist in the operation result; the backend stops between 512-probe batches when an operation is cancelled, but the UI has no cancel; no per-user scan limit or scan audit |
| P3-08 Provider connections | [Connection service](../backend/app/modules/infrastructure/connections.py), [connections UI](../frontend/features/infrastructure/connections.tsx) | Step 8: delete of a connection that owns machines is **already refused**; missing are validation age, identity-changing update rules and a usage view |
| P3-09 Local Docker | [Local provider](../backend/app/modules/providers/implementations/local.py); `test_infrastructure_providers.py` (fake engine) | Step 9: restart recovery, conflict and full-disk paths, cleanup reporting, host requirements |
| P3-10 Operations and recovery | [Provider workflows](../backend/app/modules/infrastructure/provider_workflows.py), [machine workflows](../backend/app/modules/infrastructure/workflows.py) | Step 10: exclusivity, retry identity, cancellation and crash recovery checked for every operation type |
| P3-11 Authorization and tenancy | [Role policy](../backend/app/modules/organizations/policy.py), service organization filters | Steps 2–11: no route-wide test for Phase 3 routes; tenancy decision below |
| P3-12 Qualification and closure | [Phase 2 model](phase-2-acceptance-checklist.md), [production gates](production-readiness-review.md) | Steps 11–12: acceptance map, browser runner, live run, closure |

## Supported contract (current behavior, from source)

### Provider capabilities

Capabilities are those declared in the provider registry. Phase 3 qualifies only the first two rows.

| Provider | Phase 3 status | Declared capabilities |
|---|---|---|
| SSH (existing servers) | **In scope** | register existing |
| Local (Docker) | **In scope** | validate connection, provision, status, power, discover, delete, specifications |
| Proxmox VE | Preview — future development | validate, provision, status, power, network, discover, delete, specifications |
| AWS, Azure, GCP | Preview — future development (provisioning and managed Kubernetes are Phase 5) | validate, provision, status, power, network, discover, delete; plus managed Kubernetes (all three) and load balancers (AWS) |
| vSphere | Phase 5 preview; outside Phase 3 | validate, provision, status, power, network, discover, delete, specifications |

### Authorization

The role policy maps each request to one permission before any handler runs:
- `/machines`, `/provider-connections` and `/network-discovery` need `infrastructure.read`
  (GET) or `infrastructure.write` (other methods);
- `/credentials` needs `credentials.read` or `credentials.write`.

| Role | Infrastructure | Credentials |
|---|---|---|
| platform-admin, org-admin, operator | read and write | read and write |
| viewer | read | read (metadata only; secret values are never returned) |
| member | none | none |

**Tenancy (current).** Machines, provider connections and credentials are filtered by
**organization**. Another organization's objects return 404. Machine and connection names are
unique per organization, and so is a machine's address. Credentials carry an optional
`project_id`, but machines and connections have no project column, so **projects do not
partition infrastructure**.

Thomas decided on December 15, 2026 to keep this, so Step 2 states it as the contract, with a
test (see "Decisions").

### Destructive-action guards (current)

| Action | Guard |
|---|---|
| Remove machine from inventory | Type the name. Refused while the machine is a cluster node or has an active operation. Never touches the server. |
| Destroy provisioned machine | Platform-provisioned machines only, with the provider's ownership marker. Type the name. Refused while it is a cluster node. |
| Accept a new host key | Type the name. |
| Power stop/reboot of a cluster node | Type the name. |
| Network change | Platform-provisioned machines only; type the name. |
| Delete provider connection | Type the name. Refused while machines belong to it. The built-in SSH connection cannot be deleted. |
| Delete credential | Type the name. Refused while in use, naming its users. Audited. |

### Limits (current)

| Boundary | Value |
|---|---|
| Discovery request | 1–32 ranges (CIDR, single IP, or `a.b.c.d-e`); 1–8 ports, default 22; 0.2–10 s per probe, default 1.5 s |
| Discovery scan | At most 8,192 address/port probes; 128 concurrent; processed in batches of 512, stopping between batches when cancelled. Private, loopback and link-local ranges only, unless `DISCOVERY_ALLOW_PUBLIC_RANGES` is set. No credentials are sent. |
| Connectivity probe | Every 30 s by default (10–300 s); 4 machines probed at once; 5 s connect and 5 s command timeout. A result older than three intervals reads as unknown. The monitor never establishes first trust. |
| Provisioning | 1–20 machines per request. Steps: provision (3 attempts), wait for address (60), wait for SSH (60), connect and pin key (5), inspect (2). |
| Machine spec | 1–512 CPU cores, at least 512 MB memory and 10 GB disk |
| Credentials | Per-kind size limit and format checks; at most 20 metadata entries (keys up to 64, values up to 256 characters) |

Step 1 records these values; it does not judge them. Any change in a later step must be stated
in that step's evidence and must not silently weaken the contract.

## Measurable acceptance checklist

There are twelve groups of four criteria: **48 criteria in total**. None are verified yet.

### P3-01 Machine inventory workspace — Step 2

- [ ] **01a:** Filters (provider, lifecycle, connectivity, cluster, search) and the selected machine/tab are kept in the URL. Reload, Back and Forward restore them; an organization change resets them.
- [ ] **01b:** Lifecycle state, inspection result, SSH liveness and provider power state are shown as separate facts, each with its own time; no single merged "health" claim.
- [ ] **01c:** Loading, empty, denied, failed and last-known states are distinct. A removed or replaced machine is reported, never silently swapped for another.
- [ ] **01d:** Machines link to their cluster assignment and provider connection and back; viewers see no mutating controls.

### P3-02 SSH trust — Step 3

- [ ] **02a:** Registration accepts an optional expected fingerprint. A mismatch is refused before any credential is used, and no key is pinned.
- [ ] **02b:** Without a fingerprint, trust on first use pins the key and shows the fingerprint, the time of first contact and how to verify it.
- [ ] **02c:** A changed host key is its own state, distinct from unreachable and authentication failure. The monitor, address moves and retries never trust a new key.
- [ ] **02d:** Re-trust needs type-to-confirm and is audited with the old and new fingerprints; supported key types and timeouts are documented.

### P3-03 Credentials — Step 4

- [ ] **03a:** Each credential shows where it is used (machines, connections, clusters) before any delete attempt; deleting a credential in use stays refused, naming its users.
- [ ] **03b:** Replacing a secret records the rotation and re-validates, or offers to re-validate, what uses it; a failed re-validation is visible.
- [ ] **03c:** Secret values never appear in API responses, operation logs or output, audit details, errors or the browser, for every credential kind (tested per kind).
- [ ] **03d:** Credentials are organization-scoped, with the project rule stated; viewers see metadata only; create, replace and delete are audited.

### P3-04 Inspection — Step 5

- [ ] **04a:** The supported OS matrix (Fedora 43–45 and the other detected families) and each check's meaning and pass/warn/fail rule are published.
- [ ] **04b:** Facts carry their inspection time; a failed or partial inspection never presents older facts as current.
- [ ] **04c:** Re-inspection after an OS change updates support status and explains the change.
- [ ] **04d:** Inspection is read-only on the host (detection script only, never installs or changes anything); tests cover unknown OS, missing sudo, swap, low resources and no DNS.

### P3-05 Connectivity health — Step 6

- [ ] **05a:** The UI shows each probe's result, time and source; a result older than the freshness window reads as unknown.
- [ ] **05b:** SSH liveness, provider power and Kubernetes node readiness stay separate facts.
- [ ] **05c:** Probing is bounded and measured with a fixture fleet (at least 200 machines) without starving other work; one slow or offline host does not delay the rest.
- [ ] **05d:** A reused IP or a changed endpoint never makes a different server look healthy (existing tests kept and mapped).

### P3-06 Address change and removal — Step 6

- [ ] **06a:** An address move keeps identity, cluster membership and the pinned key, and re-inspects; a different host key is refused.
- [ ] **06b:** Refused moves and removals name the reason (blocking operation, cluster membership, duplicate address).
- [ ] **06c:** Removal changes only the platform record and says so; it never contacts the host destructively.
- [ ] **06d:** Destroy is limited to platform-provisioned machines with the provider's marker and needs type-to-confirm on both the server and the UI.

### P3-07 Network discovery — Step 7

- [ ] **07a:** The results view lists found SSH servers with port, banner OS hint and any inventory match, and labels a stopped or incomplete scan as partial.
- [ ] **07b:** A running scan can be cancelled from the UI and stops at the next batch; its state is shown as cancelled with the results so far.
- [ ] **07c:** Register from a result opens normal registration (trust and inspection as in P3-02); nothing is trusted from the banner.
- [ ] **07d:** The bounds (private ranges, 8,192 probes, ports, timeouts) are visible and enforced; scans are audited and limited per user.

### P3-08 Provider connections — Step 8

- [ ] **08a:** Each connection shows its provider, status (including preview), credential, endpoint, TLS mode, last validation time and result, and the machines it owns.
- [ ] **08b:** Validation errors are clear and contain no secrets; validation is explicit and repeatable.
- [ ] **08c:** An update that changes identity (endpoint, account, project) is refused or requires re-validation; delete stays refused while machines belong to the connection.
- [ ] **08d:** Discovery and import from a connection never adopt resources without the platform's ownership marker.

### P3-09 Local Docker — Step 9

- [ ] **09a:** Host requirements are documented: Docker Engine or Desktop, privileged containers, resources and the address pool.
- [ ] **09b:** After a Docker or worker restart, provisioned machines keep their fixed IP, ports and host key, or are reported as needing attention.
- [ ] **09c:** Port conflicts, a full disk, a missing image and build failures give clear states and retryable operations.
- [ ] **09d:** Destroy removes only labelled containers, and the network once unused, and reports anything left behind; discovery matches the inventory.

### P3-10 Operations and recovery — Step 10

- [ ] **10a:** At most one active mutating operation per machine or connection; a second request is refused, naming the active one.
- [ ] **10b:** A retry with the same identity does not duplicate work: no second container or record.
- [ ] **10c:** Cancellation stops at safe points; after a worker crash, operations resume or report an honest "unknown".
- [ ] **10d:** Operation logs, outputs and errors carry no secrets, for every machine and provider operation type.

### P3-11 Authorization and tenancy — Steps 2–11

- [ ] **11a:** Every Phase 3 route returns 404 for another organization's objects before any host or provider contact (route-wide test with real principals).
- [ ] **11b:** Viewers are refused every Phase 3 write before any host or provider contact; members cannot read infrastructure or credentials.
- [ ] **11c:** The project rule for machines, connections and credentials is stated and tested: organization-wide, by decision (see "Decisions").
- [ ] **11d:** A route-table test equals the served Phase 3 routes, so a new route cannot bypass these tests.

### P3-12 Qualification and closure — Steps 11–12

- [ ] **12a:** An automated acceptance map names the tests for all 48 criteria, and a test fails if a named test stops resolving.
- [ ] **12b:** Infrastructure frontend unit tests and a fixture browser runner for platform-admin, operator and viewer pass; the runner labels fixture data as such.
- [ ] **12c:** The isolated live validation records prerequisites, owned fixtures, outcomes, ID-checked cleanup and postflight; blocked gates stay open.
- [ ] **12d:** A closure record reconciles the plan, README, architecture, loose ends, AGENTS, STATUS and Help; Proxmox and cloud are recorded as future development, nothing as production or HA qualification.

## Baseline checks and later execution gates

**Step 1 checks:** unique sequential criterion IDs (48); every requirement and carryover is
mapped; capabilities, guards, limits and authorization were read from source, not assumed; the
documentation links resolve. No tests were run and no host was contacted.

**Automated baseline (Steps 2–11).** Use the isolated test services (`kplatform_test`), one
pytest run at a time. Use the existing fakes (`fake_hosts.py`, `fake_proxmox.py`, the fake
Docker engine) and real authenticated principals. Record exact commands and counts.

**Live gate (Step 11).** Preflight, run 1 on December 15, 2026, read-only database query:

| Machine | Address | Record | Cluster |
|---|---|---|---|
| tsnode1 | 192.168.18.11 | Default organization, SSH connection, ready, reachable, key pinned, not provisioned | `test-cluster`, control plane |
| worker1 | 192.168.18.8 | Default organization, SSH connection, ready, reachable, key pinned, not provisioned | `test-cluster`, worker |

Consequences for the live run (scope authorized by Thomas on December 14, 2026):

1. **worker1's existing record is never changed.** A machine's name and address are unique per
   organization, so the run registers worker1 in a **disposable, owned organization**, not a
   project. It removes that organization's records afterwards, with ID checks. On the host the
   run only reads over SSH.
2. **Address move.** The positive case needs a second address that reaches worker1 itself,
   such as a DNS name. If none exists, the run tests only the refusal: moving the disposable
   record to 192.168.18.11 must be refused because the host key differs.
3. **Discovery** scans only 192.168.18.11 and 192.168.18.8, port 22.
4. **Local Docker** provisions, power-cycles, inspects and destroys one owned container machine
   on the management Mac's Docker, with cleanup verified.
5. **Postflight** must show:
   - both existing machine records unchanged;
   - `test-cluster` and its 17 baseline Pods healthy;
   - credentials unchanged;
   - backup schedules paused.

## Decisions

1. **Project separation for infrastructure — decided December 15, 2026: keep it as it is.**
   Machines and provider connections belong to the organization and are visible across its
   projects; credentials keep their optional project. Steps 2 and 11 state and test this as the
   contract. Project-level separation would be a separate, future change: schema, migration
   and UI.

## Closure boundary and next authorized work

Step 1 is complete: the contract above defines 48 criteria, their owners and the live gates.
The next proposed step is Step 2 (machine inventory workspace); **do not begin it without
Thomas's instruction**. Phases 1 and 2 stay closed under their contracts. Proxmox and cloud
remain preview / future development, and production readiness gates stay separate.

## Step 1 completion evidence — December 15, 2026

- **Inspected source:**
  - machine, credential and provider-connection routes and services;
  - the role policy and the request-to-permission mapping;
  - the SSH executor and host access;
  - inspection facts, health, discovery and provider workflows;
  - the provider registry (capabilities read through the registry);
  - the infrastructure and credential UI.
- **Inspected tests:** the provider tests (29), registry (9), machine addresses (8), machine
  health (9) and provisioning API (6). There are no infrastructure frontend unit tests or
  browser runner.
- **One read-only query** (a read-only transaction against the platform database) recorded
  how tsnode1 and worker1 are registered (table above). No host, provider or Kubernetes API was
  contacted.
- **Correction to the plan.** The plan's starting-point table said a credential in use could be
  deleted. Source shows that deletion is already refused, naming the users. The plan was
  corrected, and P3-03 now covers the remaining gaps.
- No application code, tests, services or infrastructure changed. Step 1 was committed and
  pushed to branch `claude` on instruction.

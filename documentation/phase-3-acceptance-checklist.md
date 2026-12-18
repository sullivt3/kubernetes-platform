# Phase 3 acceptance checklist

**Established:** December 15, 2026, against baseline `ac7c813` and the
[Phase 3 completion plan](phase-3-completion-plan.md).
**Step 1: complete — acceptance contract, evidence ownership and live gates documented.**
**Steps 2–9: complete (36 of 48 criteria verified); Steps 10–12 unstarted. Phase 3 functional acceptance is open.**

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
| P3-02 SSH trust | [SSH executor](../backend/app/modules/infrastructure/ssh.py), [host access](../backend/app/modules/infrastructure/access.py); `test_phase3_ssh_trust.py`, `test_machine_health.py`, `test_machine_addresses.py` | Done in Step 3 (optional expected fingerprint, separate states, fingerprint-bound audited re-trust) |
| P3-03 Credentials | [Credential service](../backend/app/modules/credentials/service.py), [routes](../backend/app/api/routes/credentials.py), [credentials UI](../frontend/features/security/credentials.tsx) | Done in Step 4 (usage with per-user state, delete shows users, replace for every kind with re-validation, per-kind redaction tests); `test_phase3_credentials.py` |
| P3-04 Inspection | [Facts](../backend/app/modules/infrastructure/facts.py), [Fedora guide](fedora.md) | Step 5: publish the OS matrix and check meanings; keep failed or partial inspections from showing old facts as current |
| P3-05 Connectivity health | [Health](../backend/app/modules/infrastructure/health.py); `test_machine_health.py`, `test_phase3_connectivity.py` | Done in Step 6 (result source, separate node fact, bounded and measured probing with a 200-machine fixture fleet) |
| P3-06 Address change and removal | [Machine service](../backend/app/modules/infrastructure/service.py); `test_machine_addresses.py`, `test_phase3_connectivity.py` | Done in Step 6 (refusals name the reason, record-only removal stated and tested, actions on the machine page) |
| P3-07 Network discovery | [Discovery](../backend/app/modules/infrastructure/discovery.py), [discovery UI](../frontend/features/infrastructure/discovery.tsx); `test_infrastructure_providers.py`, `test_provisioning_api.py` | Done in Step 7 (every target's outcome, inventory matches, partial and cancellable scans, published bounds, per-user limit, fuller audit); `test_phase3_discovery.py` |
| P3-08 Provider connections | [Connection service](../backend/app/modules/infrastructure/connections.py), [connections UI](../frontend/features/infrastructure/connections.tsx) | Done in Step 8 (credential, endpoint, TLS mode, latest validation and owned machines shown; classified, secret-free failures; identity fields and validated identity guarded; imports checked against discovery and its ownership marker); `test_phase3_connections.py` |
| P3-09 Local Docker | [Local provider](../backend/app/modules/providers/implementations/local.py); `test_infrastructure_providers.py` (fake engine) | Done in Step 9 (documented and validated host requirements, provider check after restarts, coded and retryable Docker failures, network cleanup and cleanup report on destroy, missing machines in discovery); `test_phase3_local_docker.py`, [Local Docker](local-docker.md) |
| P3-10 Operations and recovery | [Provider workflows](../backend/app/modules/infrastructure/provider_workflows.py), [machine workflows](../backend/app/modules/infrastructure/workflows.py) | Step 10: exclusivity, retry identity, cancellation and crash recovery checked for every operation type |
| P3-11 Authorization and tenancy | [Role policy](../backend/app/modules/organizations/policy.py), service organization filters | Steps 2–11: no route-wide test for Phase 3 routes yet; Step 2 tests machine tenancy (see "Tenancy") |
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

**Tenancy (current; corrected in Step 2).** Machines, provider connections and credentials
all carry an optional `project_id` and follow the platform's tenant scope. With a project
active, API reads see only that project's rows, and new rows join it. The "entire
organization" context (no project selected) sees every row of the organization. A sibling
project or another organization gets an empty list and 404 on details and actions. Step 1
wrongly said that projects do not partition infrastructure. Step 2 found the real behaviour
and tested it (`test_phase3_inventory.py`).

Uniqueness rules after Step 2 (migration `0024`):
- Provider connection names are unique per project, so each project gets its own built-in SSH
  connection.
- Machine names and addresses stay unique across the whole organization. A name or address
  already used in another project is refused with a clear 409.

Thomas decided on December 15, 2026 to keep this model ("keep how it is"), so it is the
contract (see "Decisions").

### Destructive-action guards (current)

| Action | Guard |
|---|---|
| Remove machine from inventory | Type the name. Refused while the machine is a cluster node or has an active operation. Never touches the server. |
| Destroy provisioned machine | Platform-provisioned machines only, with the provider's ownership marker. Type the name. Refused while it is a cluster node. |
| Accept a new host key | Type the name and give the new key's exact SHA-256 fingerprint; only that key is accepted. Audited with the old and new fingerprints (Step 3). |
| Power stop/reboot of a cluster node | Type the name. |
| Network change | Platform-provisioned machines only; type the name. |
| Delete provider connection | Type the name. Refused while machines belong to it. The built-in SSH connection cannot be deleted. |
| Delete credential | Type the name. Refused while in use, naming its users. Audited. |

### Limits (current)

| Boundary | Value |
|---|---|
| Discovery request | 1–32 ranges (CIDR, single IP, or `a.b.c.d-e`); 1–8 ports, default 22; 0.2–10 s per probe, default 1.5 s |
| Discovery scan | At most 8,192 address/port probes; 128 at once (`DISCOVERY_CONCURRENCY`, 1–128), in rounds of one probe per worker, checking for cancellation between rounds (Step 7; was batches of 512); 1 running scan per user (`DISCOVERY_SCANS_PER_USER`, 1–8; Step 7). Private, loopback and link-local ranges only, unless `DISCOVERY_ALLOW_PUBLIC_RANGES` is set. No credentials are sent. Published at `GET /network-discovery/limits` and on the page. |
| Connectivity probe | Every 30 s by default (10–300 s); 4 machines probed at once (`MACHINE_PROBE_CONCURRENCY`, 1–32, capped at half the database pool), least recently checked first; no new probe after half the interval (the rest go first next cycle); a cycle that cannot start within one interval expires (Step 6); 5 s connect and 5 s command timeout. A result older than three intervals reads as unknown. The monitor never establishes first trust and never trusts a changed key; it reports `host_key_changed` (recording the presented fingerprint) or `auth_failed` (Step 3). |
| SSH (Step 3) | Host and client keys: Ed25519, ECDSA (nistp256/384/521), RSA with SHA-2 signatures (`rsa-sha2-256/512`); SHA-1 `ssh-rsa` and DSA disabled. Client private keys: unencrypted Ed25519, ECDSA or RSA. Workflows: 15 s TCP connect, banner and authentication timeouts; the monitor uses 5 s. Commands carry their own timeout (300 s default, 120 s for inspection); keepalive every 30 s. Installer secrets travel on stdin only (the script itself is sent as `bash -s` stdin; password `sudo -S` reads stdin). |
| Provisioning | 1–20 machines per request. Steps: provision (3 attempts), wait for address (60), wait for SSH (60), connect and pin key (5), inspect (2). |
| Machine spec | 1–512 CPU cores, at least 512 MB memory and 10 GB disk |
| Credentials | Per-kind size limit and format checks; at most 20 metadata entries (keys up to 64, values up to 256 characters). Names unique per organization. Usage is read from each user's last check; re-validation starts one operation per machine, connection or cluster (Step 4). |

Step 1 records these values; it does not judge them. Any change in a later step must be stated
in that step's evidence and must not silently weaken the contract.

## Measurable acceptance checklist

There are twelve groups of four criteria: **48 criteria in total**. **28 are verified** (01a–01d, Step 2; 02a–02d, Step 3; 03a–03d, Step 4; 04a–04d, Step 5; 05a–06d, Step 6; 07a–07d, Step 7).

### P3-01 Machine inventory workspace — Step 2

- [x] **01a:** Filters (provider, lifecycle, connectivity, cluster, search) and the selected machine/tab are kept in the URL. Reload, Back and Forward restore them; an organization change resets them.
- [x] **01b:** Lifecycle state, inspection result, SSH liveness and provider power state are shown as separate facts, each with its own time; no single merged "health" claim.
- [x] **01c:** Loading, empty, denied, failed and last-known states are distinct. A removed or replaced machine is reported, never silently swapped for another.
- [x] **01d:** Machines link to their cluster assignment and provider connection and back; viewers see no mutating controls.

### P3-02 SSH trust — Step 3

- [x] **02a:** Registration accepts an optional expected fingerprint. A mismatch is refused before any credential is used, and no key is pinned.
- [x] **02b:** Without a fingerprint, trust on first use pins the key and shows the fingerprint, the time of first contact and how to verify it.
- [x] **02c:** A changed host key is its own state, distinct from unreachable and authentication failure. The monitor, address moves and retries never trust a new key.
- [x] **02d:** Re-trust needs type-to-confirm and is audited with the old and new fingerprints; supported key types and timeouts are documented.

### P3-03 Credentials — Step 4

- [x] **03a:** Each credential shows where it is used (machines, connections, clusters) before any delete attempt; deleting a credential in use stays refused, naming its users.
- [x] **03b:** Replacing a secret records the rotation and re-validates, or offers to re-validate, what uses it; a failed re-validation is visible.
- [x] **03c:** Secret values never appear in API responses, operation logs or output, audit details, errors or the browser, for every credential kind (tested per kind).
- [x] **03d:** Credentials are organization-scoped, with the project rule stated; viewers see metadata only; create, replace and delete are audited.

### P3-04 Inspection — Step 5

- [x] **04a:** The supported OS matrix (Fedora 43–45 and the other detected families) and each check's meaning and pass/warn/fail rule are published.
- [x] **04b:** Facts carry their inspection time; a failed or partial inspection never presents older facts as current.
- [x] **04c:** Re-inspection after an OS change updates support status and explains the change.
- [x] **04d:** Inspection is read-only on the host (detection script only, never installs or changes anything); tests cover unknown OS, missing sudo, swap, low resources and no DNS.

### P3-05 Connectivity health — Step 6

- [x] **05a:** The UI shows each probe's result, time and source; a result older than the freshness window reads as unknown.
- [x] **05b:** SSH liveness, provider power and Kubernetes node readiness stay separate facts.
- [x] **05c:** Probing is bounded and measured with a fixture fleet (at least 200 machines) without starving other work; one slow or offline host does not delay the rest.
- [x] **05d:** A reused IP or a changed endpoint never makes a different server look healthy (existing tests kept and mapped).

### P3-06 Address change and removal — Step 6

- [x] **06a:** An address move keeps identity, cluster membership and the pinned key, and re-inspects; a different host key is refused.
- [x] **06b:** Refused moves and removals name the reason (blocking operation, cluster membership, duplicate address).
- [x] **06c:** Removal changes only the platform record and says so; it never contacts the host destructively.
- [x] **06d:** Destroy is limited to platform-provisioned machines with the provider's marker and needs type-to-confirm on both the server and the UI.

### P3-07 Network discovery — Step 7

- [x] **07a:** The results view lists found SSH servers with port, banner OS hint and any inventory match, and labels a stopped or incomplete scan as partial.
- [x] **07b:** A running scan can be cancelled from the UI and stops at the next batch; its state is shown as cancelled with the results so far.
- [x] **07c:** Register from a result opens normal registration (trust and inspection as in P3-02); nothing is trusted from the banner.
- [x] **07d:** The bounds (private ranges, 8,192 probes, ports, timeouts) are visible and enforced; scans are audited and limited per user.

### P3-08 Provider connections — Step 8

- [x] **08a:** Each connection shows its provider, status (including preview), credential, endpoint, TLS mode, last validation time and result, and the machines it owns.
- [x] **08b:** Validation errors are clear and contain no secrets; validation is explicit and repeatable.
- [x] **08c:** An update that changes identity (endpoint, account, project) is refused or requires re-validation; delete stays refused while machines belong to the connection.
- [x] **08d:** Discovery and import from a connection never adopt resources without the platform's ownership marker.

### P3-09 Local Docker — Step 9

- [x] **09a:** Host requirements are documented: Docker Engine or Desktop, privileged containers, resources and the address pool.
- [x] **09b:** After a Docker or worker restart, provisioned machines keep their fixed IP, ports and host key, or are reported as needing attention.
- [x] **09c:** Port conflicts, a full disk, a missing image and build failures give clear states and retryable operations.
- [x] **09d:** Destroy removes only labelled containers, and the network once unused, and reports anything left behind; discovery matches the inventory.

### P3-10 Operations and recovery — Step 10

- [ ] **10a:** At most one active mutating operation per machine or connection; a second request is refused, naming the active one.
- [ ] **10b:** A retry with the same identity does not duplicate work: no second container or record.
- [ ] **10c:** Cancellation stops at safe points; after a worker crash, operations resume or report an honest "unknown".
- [ ] **10d:** Operation logs, outputs and errors carry no secrets, for every machine and provider operation type.

### P3-11 Authorization and tenancy — Steps 2–11

- [ ] **11a:** Every Phase 3 route returns 404 for another organization's objects before any host or provider contact (route-wide test with real principals).
- [ ] **11b:** Viewers are refused every Phase 3 write before any host or provider contact; members cannot read infrastructure or credentials.
- [ ] **11c:** The project rule for machines, connections and credentials is stated and tested: project-scoped with an entire-organization view, by decision (see "Tenancy" and "Decisions"). Step 2 added the tests for machines; Step 11 completes this for every Phase 3 route.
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
   Infrastructure stays project-scoped as described under "Tenancy", with the
   entire-organization view; there is no model change. Steps 2 and 11 state and test this as
   the contract. (Step 1 wrongly described the model as organization-wide; the commit message
   of `f52b6d4` repeats that error. Step 2 corrected it.)
2. **Name and address conflicts across projects — decided December 15, 2026: uniqueness per
   project.** Registering a machine from a project while the built-in SSH connection existed
   only at organization level failed with a server error (500). Migration `0024` makes
   connection names unique per project. Machine names and addresses stay unique across the
   organization, and a conflict is a clear 409. Live records are unchanged.

## Closure boundary and next authorized work

Steps 1–9 are complete and live. Step 3 added migration `0026`; Step 4 needs no migration,
and a Level 1 drill on worker1 passed; Step 5 added migration `0027`, applied to the live
database on December 17, 2026. Step 6 added migration `0028`, applied to the live
database on December 17, 2026, with Thomas's approval. Step 7 needs no migration. Step 8 added
migration `0029`, applied to the live database on December 18, 2026, with Thomas's approval, and a
Level 1 drill through the UI passed. Step 9 added migration `0030`, applied to the live database on
December 18, 2026, with Thomas's approval, and a Level 1 drill provisioned and destroyed a real
machine. The next proposed step is Step 10 (operation recovery); **do not begin it without Thomas's
instruction**.
Phases 1 and 2 stay closed under their contracts. Proxmox and cloud remain preview / future
development, and production readiness gates stay separate.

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

## Step 2 completion evidence — December 15, 2026

**Verified: 01a–01d.**

- **Defect found and fixed.** Registering a machine with a project selected, while the
  built-in SSH connection existed only at organization level (as on the lab), failed with a
  server error (500). The per-organization unique rule on connection names was the cause.
  Thomas chose uniqueness per project:
  - Migration `0024` makes connection names unique per project (`NULLS NOT DISTINCT`, so the
    organization-level rows keep their old rule).
  - The built-in SSH connection is looked up in exactly the current scope.
  - Machine names and addresses are checked across the whole organization (a Core query past
    the project filter), so a conflict from another project is a clear 409.
- **Tenancy corrected.** Step 1 described infrastructure as organization-wide. It is
  project-scoped, with an entire-organization view; the "Tenancy" section and "Decisions" were
  corrected.
- **API.** Machine list and detail responses now carry `cluster_id` next to the cluster name
  and role.
- **UI (`/infrastructure/machines`):**
  - Search, provider, lifecycle, SSH liveness, cluster (including Unassigned) and connection
    filters live in the URL and replace the history entry. Opening a machine pushes
    `?machine=<id>`, so Back and Forward restore it, and so does reload. Rows open with Enter
    or Space. An organization change reloads at the root, which clears them.
  - Lifecycle (with registration time), inspection (check counts, inspection time), SSH
    liveness (check time; older than its window it reads Unknown, "too old to trust") and
    power are separate columns. Power reads "Not managed" for registered servers.
  - The states are distinct: loading, empty, filtered-empty, denied (403), failed, and
    last-known (a failed refresh keeps the list under a dated warning). A selected machine
    hidden by filters, or no longer present, is reported; no other machine opens instead.
  - Links: cluster → cluster page; a provisioned machine's connection → its row on the
    providers page; the connection's machine count → the filtered inventory; the cluster
    page's nodes → the inventory with that machine open; the machine page ↔ the inventory.
    The built-in SSH connection is shown as text, because the providers page does not list
    it.
  - Viewers see no Register button and no action menus.
  - The machine page (`/infrastructure/machines/[id]`) shows the same four facts, keeps the
    last copy (with a warning) if refreshing fails or the machine disappears, and reports a
    missing machine as "Machine not found".
- **Power observation time (01b; Thomas asked for it the same day).** Migration `0025` adds
  `machines.power_observed_at`. It is written wherever the provider reports power: at
  provisioning, while waiting for an address, and after a power action. The API returns it.
  The UI shows "Reported by the provider <time>". If there has been no report it reads
  Unknown / "No provider report yet", never a remembered state without a time. Existing rows
  stay NULL; no time is invented.
- **Not done:** a "project" filter. The project context is already chosen in the header and
  scopes the API.
- **Backend:**
  - `test_phase3_inventory.py` (4 tests): project and organization isolation on list,
    detail and every machine action; cluster links; project registration using its own SSH
    connection; cross-project 409. The two project tests failed without the fix.
  - `test_provisioning_api.py` now checks the power observation time at provisioning and that
    it advances after a stop. Registered servers have none.
  - Related files: 200 passed.
  - **Full suite: 1571 passed**, twice: after the inventory work and again with the power
    time.
  - Ruff, format and Mypy clean.
- **Frontend:** typecheck, lint, **146 Vitest tests** (8 new, in
  `tests/machine-inventory.test.ts`) and the production build passed. The images
  `kplatform-test-ui:phase3-step2` and, with the power time, `phase3-step2b` passed the same
  checks in Linux.
- **Browser:** `scripts/check-phase3-machines.py` (fixtures, no mutations) passed for
  platform-admin, operator and viewer. The first combined attempt timed out while the full
  backend suite and a build ran together (load average 89). It passed on the rerun.
- **Local stack (Thomas asked to apply both migrations):**
  - `0024`, then `0025`, were applied to the live database. Each was applied after an idle
    check that found no active operations. The unique constraint is now the per-project one;
    the 1 connection and 2 machines were unchanged. Readiness is `ok` on all components.
  - The API was restarted on the final code: pid 10826.
  - The :3000 UI runs `kplatform-test-ui:phase3-step2b`. After the swap, the Help check and
    the Phase 1 UI suite passed for all three roles.
  - The worker and beat were restarted on the final code after the Level 1 run, on Thomas's
    instruction and after an idle check (no active operations, schedules paused). New pids:
    worker 12051, beat 12052. Readiness is `ok`, with 1 worker responding.
  - Backup schedules stay paused.

**Level 1 live run (authorized by Thomas, December 15, 2026).**

Run by the private driver `.tools/phase3-live/level1_step2.py` against the local stack (live
database at `0025`, API pid 10826, :3000 UI `phase3-step2b`) and worker1 (192.168.18.8)
only.

**How it ran:**
- Real Keycloak sign-ins for platform-admin, operator and viewer.
- All changes went through the API. The database was read only in read-only transactions,
  except the cluster connection lookup, which records credential use, as in the Phase 2
  drivers.
- On the host, only the platform's read-only SSH inspection ran.
- The SSH key was copied in-process from worker1's existing credential into a temporary
  credential. It was never printed or written anywhere else.

**Preflight:** API ready, no active operations, backup schedules paused, both
`test-cluster` nodes Ready, 17 active Pods.

**Run: 35 of 35 checks passed.**
- A new live-test organization, "Phase 3 live tests" (`kplatform-phase3-live`), was created.
  The operator and viewer got temporary memberships there.
- worker1 was registered **from a project** and got 201. This is the path that failed with
  a 500 before migration `0024`.
- The machine got its own project SSH connection. Inspection succeeded: Fedora Linux 45
  Server; checks all pass except disk and existing-cluster warnings, both expected on a
  cluster node.
- The machine was Ready and reachable, with check and inspection times. Its host key matched
  the existing Default record exactly.
- Power read "unknown" with no time (not managed), and there was no cluster link.
- The viewer could list it. The viewer's inspect and delete were refused (403).
- The entire-organization view included it. The Default organization did not list it, and
  its detail returned 404 there. The same address again gave a clear 409.
- Re-inspection succeeded, and the inspection time advanced.

**Browser (:3000):**
- Operator: the row shows the separate facts. The selection is in the URL, survives reload,
  and Back closes it. The machine page renders.
- Viewer: no Register button or action menu.
- Admin in Default with the foreign machine's ID: "no longer in this inventory", and nothing
  else opened.

**Cleanup:**
- The driver's own cleanup ran after its browser had closed (a driver bug, since fixed), so
  a separate API cleanup finished it with fresh sign-ins:
  - the machine was deleted (204);
  - the credential was deleted with typed confirmation (204);
  - the operator and viewer memberships were revoked (204).
- The live-test organization now has no machines, credentials or temporary members. It is
  kept, because its operations and audit events block deletion, and those must not be
  erased. Its built-in SSH connection is kept too, because the API refuses to delete it by
  design. Later Phase 3 live runs reuse this organization.

**Postflight** (repeated after cleanup):
- The Default organization's machines (tsnode1 and worker1), credentials and connections are
  unchanged.
- Both nodes are Ready; the 17 active Pod UIDs were unchanged, and 17 Pods are still active.
- Backup schedules stay paused, and there are no active operations.
- The worker and beat were not restarted during the run; they were restarted afterwards (see
  "Local stack").

## Step 3 completion evidence — December 15, 2026

**Verified: 02a–02d.**

**Expected fingerprint at registration (02a):**
- `POST /machines` takes an optional `host_key_fingerprint` (SHA-256, normalized from
  `ssh-keygen -lf` output; MD5 and malformed values give 422 and create nothing).
- The first contact accepts only that key. The check runs in paramiko's missing-host-key policy
  during key exchange, before `_auth`, so a mismatch raises before any credential is sent.
- A mismatch fails the inspection with `host_key_unexpected`. Nothing is pinned; the presented
  fingerprint and time are recorded.
- A plain re-inspection keeps the expectation, and the monitor never establishes first trust.
- **Real SSH test:** an in-process paramiko server records 0 authentication attempts for an
  unexpected key and for a changed pinned key.

**Trust on first use (02b):**
- Without a fingerprint, the first key is pinned. Migration `0026` adds `host_key_trust`
  (`first_use`, `verified` or `retrusted`) and `host_key_trusted_at`.
- Existing pinned keys are marked `first_use`, with no invented time.
- The UI shows the key type and fingerprint, how and when it was trusted, and for first use how
  to verify it (`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the console).
- The registration dialog offers the optional fingerprint, with form validation.

**Separate states (02c):**
- New `connectivity_status` values: `host_key_changed` and `auth_failed`, separate from
  `unreachable`. A new `HostAuthenticationError` distinguishes a refused login.
- The monitor, ordinary inspections and their retries, and address moves only record the
  presented fingerprint (`host_key_presented_fingerprint`/`_at`). The pinned key never changes.
  Tests check that the changed server saw no login.
- The UI shows "Host key changed" and "Login refused" pills, the presented key, and a filter.

**Re-trust (02d):**
- Accepting a changed key needs:
  - the new key's exact fingerprint (422 without it, with the last presented fingerprint in
    the details; 422 if it is already trusted);
  - the typed machine name (428).
- `connect()` then accepts only a key with that fingerprint, so a wrong confirmation, or a
  retry, trusts nothing.
- Audited twice:
  - on request, `machine.host_key.retrust_requested` with the previous, new and presented
    fingerprints;
  - in the worker, when the key is actually pinned, `machine.host_key.retrusted` with the
    previous and new fingerprints and the requesting user. Key and audit are one transaction,
    so a failed audit leaves the old key pinned (observed during development).
- The UI dialog shows the trusted and presented keys, prefills the presented one, refuses the
  already-trusted key, and needs the name typed.
- **Algorithms:** SHA-1 `ssh-rsa` and DSA are disabled for host keys and client
  authentication. RSA keeps working with `rsa-sha2-256/512`, tested with a real RSA host key,
  pinned and unpinned. Both live machines use Ed25519 host keys (read-only query).
- Key types and timeouts are documented (the "Limits" table, `ssh.py`, `architecture.md`,
  `api.md`). Secrets travel on stdin only: no code path passes `CommandOptions(env=...)`.

**Checks:**
- **Backend:**
  - `test_phase3_ssh_trust.py`: 17 tests, including 4 against the real paramiko executor.
  - Updated: `test_machine_health.py` (a changed key is now `host_key_changed`, with the
    presented fingerprint) and `test_cluster_lifecycle.py` (re-trust names the fingerprint).
  - **Full suite: 1588 passed**, again after the presented-key fix. Ruff, format and Mypy clean.
- **Frontend:** typecheck, lint, **148 Vitest tests** (2 new), and the production build. The
  image `kplatform-test-ui:phase3-step3` passed the same checks in Linux.
- **Browser:** `check-phase3-machines.py` was extended with a machine whose key changed. It
  checks:
  - the pill, the presented key and the filter;
  - the trust details and verification hint;
  - registration fingerprint validation;
  - the re-trust dialog: prefilled, disabled until confirmed, the trusted key refused. Its one
    request was captured and checked: `confirm=db-1`, body
    `{accept_new_host_key: true, host_key_fingerprint: "SHA256:rebuiltKey"}`.

  It passed for platform-admin, operator and viewer (the viewer has no actions). A first
  attempt timed out on the last-known banner while the backend suite ran; it passed on the
  rerun.

**Live rollout (December 15, with Thomas's OK):**
- A new API with the old worker would not be safe, because the old worker ignores an expected
  fingerprint and trusts on first use. So everything was updated together after an idle check
  (0 active operations, 0 enabled schedules).
- Migration `0026` was applied to the live database. tsnode1 and worker1 are marked
  `first_use`, with no recorded trust time.
- API, worker and beat were restarted together: pids 16930, 16931 and 16932. Readiness was ok.
- :3000 now runs `kplatform-test-ui:phase3-step3`. The Help check and the Phase 1 UI suite
  passed for all roles.

**Fix found while preparing the drill:** after a key mismatch, the presented fingerprint was
kept even once the pinned key verified again. `connect()` and the health probe now clear it when
the pinned key verifies or the machine is reachable. A test covers it.

**Level 1 live drill on worker1 (38 checks, all passed):** run in the retained "Phase 3 live
tests" organization with a temporary operator and viewer, a good worker1 key credential, and an
unauthorized key credential.
- **A, wrong fingerprint:** registering worker1 with tsnode1's fingerprint failed with
  `host_key_unexpected`. Nothing was pinned, worker1's key was recorded as presented, and no
  session was opened.
- **B, refused login:** the unauthorized key failed with `ssh_auth_failed`. Nothing was pinned.
- **C, verified registration:** the correct fingerprint, given in lowercase-prefix, padded form,
  was normalized and verified. The UI shows "verified".
- **D, changed key:** moving the record to tsnode1's address gave `host_key_mismatch` and the
  `host_key_changed` state. tsnode1's key was recorded as presented and the pinned key did not
  change. Operator and viewer both see it; the viewer has no actions.
- **E, re-trust guards:**
  - no fingerprint gave 422 with the presented key;
  - the already-trusted key gave 422;
  - no typed name gave 428;
  - the viewer got 403;
  - a confirmed but wrong fingerprint failed with `host_key_unexpected` and trusted nothing.

  The request was audited with the old, new and presented fingerprints. There was no
  `retrusted` event, because nothing was pinned.
- **F, recovery:** moving back to worker1 succeeded and it is reachable. The presented key was
  cleared and the trust stays "verified". A monitor probe ran and reports reachable.
- **Cleanup and postflight:** the machine and both credentials were deleted, and both
  memberships revoked (0 machines, credentials and members left). The Default organization's
  machines, credentials and connections were unchanged. Both nodes are Ready, active pods are
  unchanged, and there are 0 enabled schedules and 0 active operations.

## Step 4 completion evidence — December 15, 2026

**Usage before delete (03a):**
- Every credential lists its users: machines, provider connections, clusters and cluster
  notification destinations (`modules/credentials/usage.py`). Each one shows the state of its last
  check:
  - working;
  - refused (SSH login refused, provider validation failed, or Kubernetes 401/403);
  - needs a check (checked before the latest rotation, or a destination to review again);
  - not checked;
  - another problem (unreachable or changed host key, which is not the credential's fault).

  The view reads existing records and never decrypts.
- The list carries `usage: {total, failing, needs_check}`. The UI has a "Used by" column with
  "Unused", "N refused" and "N need a check" badges, and a filter: All, In use, Unused, Refused
  somewhere, Needs a check.
- Deleting a credential in use opens its users instead of a delete. The API still refuses with
  409, naming them (`used_by`, plus `usages` with IDs).
- **Found and fixed:** notification destinations were not counted as users. Their link is
  `ON DELETE SET NULL`, so deleting their credential silently detached them. They are now users,
  and the delete is refused.

**Rotation and re-validation (03b):**
- Replace works for every kind (the UI offered it only for kubeconfigs). `rotated_at` is
  recorded and shown as "Replaced …", and users checked before it become "needs a check".
- After a replace, the UI lists the users and offers "Re-validate N items".
  `POST /credentials/{id}/revalidate` starts one existing operation per user:
  - machine inspection (never trusts a new host key);
  - provider connection validation;
  - cluster connection test.

  Each result is recorded where the usage view reads it, so a refusal shows as "Refused" on the
  credential and on the user.
- A busy user is skipped with the reason. A notification destination is skipped with "review
  again", because a changed secret needs a person to review it.
- Tests cover all three kinds of user in both directions (working, then refused, then working).
  For SSH the fake host refuses the login. For Proxmox the fake API rejects a wrong token. For
  Kubernetes the API returns 401.

**Redaction (03c):**
- Every kind (9) goes through create, list, detail, replace, invalid replace and invalid create
  (structured kinds), re-validate, a refused delete, the audit list and delete. A canary value
  is checked against:
  - every response;
  - the captured Python logs;
  - **every row of every database table** (as JSON).
- Flows where the secret is actually used:
  - SSH key and password: a refused login;
  - kubeconfig: a 401 from the Kubernetes API;
  - Proxmox, vSphere, AWS, Azure and GCP: validation against **a hostile provider that quotes the
    whole request, headers and body, in its error**.

  For GCP the check uses a line of the private key, which is never sent.
- **Found and fixed:** the operation log masked the secret, but `provider.validate` stored the
  provider's raw error text as the connection's `status_message`. With an echoing provider this
  put the Proxmox token or Azure client secret in the database and in `GET /provider-connections`.
  Now:
  - the step context offers `ctx.scrub()`, which validation uses for that message;
  - the executor also masks registered secrets in **stored step outputs and operation results**
    (log lines and step errors already were).
- An invalid private key's error does not quote the key. Validation errors never echo the value.

**Scope, viewers and audit (03d):**
- Credentials follow the tenant scope (rule in `api.md` and `architecture.md`). A project sees its
  own; the entire-organization view sees all. A sibling project gets an empty list, and every
  credential route returns 404, including replace, re-validate and delete. It also cannot use the
  credential for a machine.
- Names are unique per organization across projects (409).
- Viewers read metadata and usage. Create, replace, re-validate and delete are 403, and the UI
  shows no controls.
- Audited: `credential.create`, `credential.rotate`, `credential.revalidate` (which users were
  started or skipped) and `credential.delete`.

**Checks:**
- **Backend:**
  - `test_phase3_credentials.py`: 14 tests (27 cases).
  - **Full suite: 1615 passed.** Ruff, format and Mypy clean.
  - After the suite, a deprecated SQLAlchemy call in the usage query was replaced. The credential
    tests passed again with deprecation warnings treated as errors.
- **Frontend:** typecheck, lint, **152 Vitest tests** (4 new, `credential-usage.test.ts`) and the
  production build. The image `kplatform-test-ui:phase3-step4` passed the same checks in Linux.
- **Browser:** the new `scripts/check-phase3-credentials.py` passed for platform-admin, operator
  and viewer. It checks:
  - usage states and links;
  - the unused, refused and needs-a-check filters;
  - that delete shows the users and sends nothing;
  - replace of a non-kubeconfig secret, then re-validate (its two requests captured and
    checked), and that the typed value is gone from the page;
  - that viewers get no controls;
  - a failed load.

  `check-phase3-machines.py` passed again on the same image.
- **Local stack:**
  - After an idle check (0 active operations; live database at `0026`, no migration needed), the
    API was restarted: pid 26053. It serves `/credentials/{id}/revalidate` and `usage`.
  - :3000 now runs `kplatform-test-ui:phase3-step4`. The Help check and the Phase 1 UI suite
    passed for all roles.
  - With Thomas's OK, the worker and beat were restarted after an idle check (0 active
    operations, 0 enabled schedules): pids 26384 and 26385. All of Step 4 is now live.

**Level 1 live drill on worker1 (53 checks, all passed):** run in the retained "Phase 3 live
tests" organization with a temporary operator and viewer. It used a credential copied in-process
from worker1's key and an unused generic token.
- **A, usage:** worker1 is listed as the credential's machine, with a working check, and the
  token as unused. The UI shows the user, its state and a link, and "Unused".
- **B, guards:** deleting the credential in use was refused (409), naming worker1 with its ID.
  The viewer read metadata and usage. Replace, re-validate, delete and create were all 403, and
  the viewer UI showed no controls.
- **C, refused:** the credential was replaced with a freshly generated, unauthorized key, and
  worker1 needed a check. Re-validation started one inspection, which was refused
  (`ssh_auth_failed`). The credential and worker1 then showed "refused", the machine
  `auth_failed`, with its pinned key unchanged. The UI showed "1 refused".
- **D, recovery:** the working key was put back and re-validated. The inspection succeeded and
  worker1 is working again: reachable, with its key unchanged and verified. Nothing was left
  failing or pending, and the UI agreed.
- **E, audit and boundary:** the create, both rotations and both re-validations were audited,
  each re-validation naming worker1. From the Default organization the credential is 404 and not
  listed.
- **F, unused then deletable:** with the machine removed, the credential was unused, and both
  credentials were deleted (204, audited).
- **G, redaction:** no line of either private key appeared in 37 API responses or in 315 stored
  rows of the live-test organization (operations, steps, logs, audit events, machines,
  connections).
- **Postflight:** cleanup left 0 machines, credentials and members. The Default organization's
  machines, credentials and connections were unchanged. Both nodes are Ready, active pods are
  unchanged, and there are 0 enabled schedules and 0 active operations.
- worker1 saw 3 refused logins in all: 1 in the interrupted first run, and 2 in the passing run
  (the re-validation and one monitor probe in that window).
- **First attempt interrupted, not failed:** the Mac went into idle sleep at 16:05:29 during D's
  re-validation and woke at 16:16:18 (`pmset` log). The re-validation had succeeded, but on
  waking the check was 11 minutes old. The usage view correctly reported it as unchecked (the
  same 90-second rule as the machines page), so the drill's D check failed. Cleanup and
  postflight were clean. The unchanged drill passed on rerun with sleep prevented
  (`caffeinate -i`).

## Step 5 completion evidence — December 17, 2026

**Published matrix and rules (04a):**
- `facts.py` is the single source. `OS_FAMILIES` holds the matrix: Fedora 43/44/45 (dnf5;
  conventional installs, ostree images refused), Ubuntu 22.04/24.04, Debian 12/13, and RHEL,
  Rocky and AlmaLinux 8/9. `CHECKS` holds each check's meaning and its pass, warn and fail
  rule, with the thresholds (memory 1,700 MB, 2 CPUs, 10 GB free on /).
- Published three ways, all from that source:
  - [`machine-inspection.md`](machine-inspection.md), linked from `fedora.md`,
    `architecture.md` and `api.md`. A test fails if its tables and the code disagree.
  - `GET /catalog/machine-inspection`.
  - The machine details: each warning or failure carries its rule ("Warns when …, this does
    not block clusters" / "Fails when …, the machine cannot join a cluster until this
    passes"), and **Checks and supported systems** opens the matrix and every rule.
- Every check is now always reported. SELinux, DNS resolvers and Existing Kubernetes used to
  appear only when they did not pass.

**Fact age; partial and failed inspections (04b):**
- Migration `0027` adds `inspection_status` (succeeded, partial, failed),
  `inspection_attempted_at`, `inspection_error` and `inspection_changes`. `inspected_at` stays
  the time the facts shown were gathered. Existing inspected machines are backfilled as
  succeeded.
- **Found and fixed:**
  - Unreadable numbers were read as 0, so an unreadable memory value failed as "0 MB" and an
    unreadable swap value passed as "disabled". Each now says "could not be determined" and
    takes its non-pass outcome (fail for OS, architecture, systemd and memory; warn for CPU,
    swap and disk).
  - Output cut short was not detected. `detect.sh` now ends with `inspection_complete=yes`;
    without it, or with a required fact missing, the inspection is **partial**. Unread facts
    are stored empty, never kept from the older inspection.
  - A failed inspection left the older facts looking current. It is now recorded as failed,
    with its time and error; the facts keep their own older `inspected_at`. The inventory
    shows "Latest inspection failed · Facts from 2 days ago", and the details a banner saying
    the facts may be out of date.
  - An address change kept the old address's OS and hardware facts. They are now cleared
    before the new address is inspected.
  - No nameservers at all passed silently. It is now a DNS warning.
  - A provisioning workflow that fails in its inspect step now also marks the inspection
    failed.

**Re-inspection after an OS change (04c):**
- Each inspection is compared with the previous one: OS, kernel, architecture, CPUs, memory,
  swap, free disk, and every check's status with its reason. The differences are stored, logged
  on the operation ("Changed since the previous inspection: …") and listed in the machine
  details.
- Tested: a Fedora 42 machine (OS check failed, state error) upgraded to 44 with swap turned on
  becomes ready. The record says `Operating system: fedora 42 → fedora 44`,
  `Operating system check: fail → pass (fedora 44 is supported)` and the swap change. An
  unchanged re-inspection reports nothing.
- Checks that older records listed only when they did not pass are not reported as new changes.

**Read-only, and the edge cases (04d):**
- Through the API, inspection runs exactly two commands: `true` through sudo (the probe) and
  `detect.sh` without sudo. No installer script runs.
- A static test rejects any mutating command or file redirection in `detect.sh`.
- **Real images:** the new `scripts/check-phase3-detect.py` ran the real `detect.sh` in 14
  containers (Fedora 42/43/44/45, Ubuntu 22.04/24.04, Debian 12/13, UBI 8/9 as RHEL, Rocky 8/9,
  AlmaLinux 8/9). It ran as an unprivileged user and as root, with no network. `docker diff`
  was **empty on all 14**. Every supported image passed the OS check, and Fedora 42 failed it.
  The containers were removed.
- Unit tests cover each family with real os-release values, near misses (Fedora 42, Ubuntu
  25.04, Debian 11, RHEL 7, CentOS Stream, Arch), immutable Fedora, unknown OS, missing sudo,
  swap, low resources (and the thresholds themselves), no DNS and loopback-only DNS, unreadable
  facts and truncated output.

**Checks:**
- **Backend:**
  - `test_phase3_inspection.py`: 40 tests.
  - **Full suite: 1655 passed** (run alone). Ruff, format and Mypy clean.
  - An earlier run of the affected suites, made while the UI image was building (load average
    above 200), hit 30-second shell timeouts in two Linux installer tests that this step does not
    touch. A different case timed out on the rerun, and all of them passed in the full suite.
- **Frontend:** typecheck, lint, **154 Vitest tests** (2 new in `machine-inventory.test.ts`)
  and the production build. The image `kplatform-test-ui:phase3-step5` passed the same checks
  in Linux.
- **Browser:** the new `scripts/check-phase3-inspection.py` passed for platform-admin, operator
  and viewer. It serves the matrix and rules from the backend code itself and checks:
  - a failed latest inspection in the inventory ("Latest inspection failed", "Facts from 2 days
    ago") and in the details (banner, error, "latest attempt … failed");
  - a partial inspection, with what could not be read and the failing rule;
  - per-check rule text for warnings and failures;
  - the changes after an OS upgrade, with the reason;
  - every family and every check's rule in **Checks and supported systems**, and its error state;
  - no requests other than GET.

  `check-phase3-machines.py` and `check-phase3-credentials.py` passed again on the same image.
- **Local stack (rolled out with Thomas's approval):**
  - Idle check: 0 active operations and 0 enabled schedules, with the live database at `0026`.
  - `0027` was applied to the live database: 2 inspected machines were backfilled as succeeded,
    and 1 never inspected stays empty.
  - The API, worker and beat were restarted: pids 36913, 36914 and 36915.
    `GET /catalog/machine-inspection` is served (401 without a session).
  - :3000 now runs `kplatform-test-ui:phase3-step5`. The Help check and the Phase 1 UI suite
    passed for all roles.
  - Afterwards: 0 active operations, 0 enabled schedules.
**Level 1 live drill (authorized by Thomas; 38 checks, all passed on the second run):** it
tested what only fakes and containers had covered. worker1 and tsnode1 were re-inspected
(read-only: the sudo `true` probe and `detect.sh`), and a temporary machine in the "Phase 3 live
tests" organization was used for the failure.
- **A, the end marker over real SSH:** both Fedora 45 hosts (Server and Workstation) came back
  **succeeded**, not partial. All 13 checks were listed, nothing was "could not be determined",
  the facts were plausible, and the facts time equals the attempt time.
- **B, the first comparison against pre-Step-5 records:**
  - **Found and fixed:** run 1 reported tsnode1's
    `Existing Kubernetes check: none → warn`. The change is real: tsnode1 joined the cluster
    after its November inspection. But "none" was wrong. Older records listed SELinux, disk,
    DNS and existing Kubernetes only when they flagged something, so a missing entry means the
    check had passed. It now reads `pass → warn`, and a test reproduces the tsnode1 case.
  - With Thomas's OK, the API and worker were restarted with the fix after an idle check (pids
    42244 and 42245; beat unchanged). On the rerun, both machines reported no changes, and
    their lifecycle state and host keys were unchanged.
- **C, a failed inspection through the live worker:** a temporary machine at 192.0.2.10
  (TEST-NET-1, which nothing answers) was marked **failed**, with its time and the error
  `Cannot connect to 192.0.2.10:22: timed out`, and no facts. The inventory showed "Latest
  inspection failed · No facts gathered yet", and the details showed a banner saying no facts
  have been gathered. The machine and its credential (a freshly generated key, never accepted
  anywhere) were removed.
- **Postflight:** the Default organization's machines (apart from the refreshed observed
  addresses), credentials and connections were unchanged. Both nodes are Ready, active pods are
  unchanged, there are 0 enabled schedules and 0 active operations, and the live-test
  organization is empty.
- **Findings, not changed:**
  - **Pod-network addresses are recorded as machine addresses.** Since joining the cluster,
    re-inspection lists each node's Calico tunnel address (10.244.x.x), and on tsnode1 also
    libvirt's `virbr0` (192.168.122.1), as "internal" addresses. `detect.sh` has always listed
    every global IPv4 address, so this predates Step 5. Only the primary address is used for
    SSH and clusters, so it affects what is displayed and searched. Filtering CNI and
    virtual-bridge interfaces is planned in Step 7.
  - **worker1 is short of space:** 1 GB free on a 6 GB root filesystem (disk warning), and
    1,953 MB of memory, down from 3,901 MB at its November inspection. These are real host
    facts, reported as found.
- The live check that "old facts keep their real age after a failure" was not run, because it
  would need a refused login or an address change on a real host. Automated tests cover it.


## Step 6 completion evidence — December 17, 2026

**Result, time and source (05a):**
- Migration `0028` adds `connectivity_source` (`monitor` or `operation`) and
  `connectivity_operation_id`. The monitor writes `monitor`; an inspection, re-trust or install
  that records a refused login or a changed key writes `operation` with its ID.
- The machine list and page say "Checked 20 seconds ago by the monitor" or "… during an
  operation", linking to the operation. An address change clears the result and its source,
  because they described the old address.
- A result older than three intervals still reads as unknown, and the UI says where the last
  one came from.
- Tests: `test_result_carries_time_and_source`,
  `test_refused_login_and_changed_key_record_their_operation`,
  `test_address_change_forgets_the_old_result_and_source`, `test_stale_results_are_unknown`,
  and the Vitest test "says who produced the SSH result".

**Separate facts (05b):**
- The monitor writes only `connectivity_*`. `test_probe_never_changes_power_or_lifecycle`
  shows a machine that is reachable over SSH while its provider last reported it stopped:
  both facts stay as observed, and an unreachable result changes neither lifecycle nor power.
- The machine page has a fifth fact, **Kubernetes node**: the cluster link, and "Node
  readiness is reported by Kubernetes on the cluster's page, not by SSH or power". The list's
  cluster column says the same, more briefly.

**Bounded and measured probing (05c):**
- **Found and fixed:**
  - The cycle walked machines in ID order. A fleet too large for one interval kept starving
    the same machines. It now goes least recently checked first (never-checked first).
  - Nothing stopped a cycle from running past its interval. It now starts no probe after half
    the interval, and reports the rest as `deferred`; they go first next cycle.
  - A delayed cycle could queue behind another. The beat entry now expires after one interval.
  - Concurrency was a fixed 4. It is now `MACHINE_PROBE_CONCURRENCY` (1–32), capped at half
    the database pool, because a probe can hold two connections.
- Measured with a **200-machine fixture fleet** plus the 3 fixture machines. 20 were offline,
  each answering like a connect timeout (scaled from 5 s to 0.3 s). One cycle took **6.7 s**,
  with **at most 4 probes** and **7 pooled connections** (pool 10) at once. The 20 offline
  machines were marked unreachable and the other 183 reachable.
- One host taking 4 s did not delay the other 62: all of them finished more than 1 s before it.
- With a 0.5 s budget, the cycle stopped within its budget plus one probe per slot. The next
  cycle probed the deferred machines first, and none was left unchecked.
- An inspection started during a cycle of 40 slow probes finished without waiting for the cycle.
- Tests: `test_fleet_of_200_is_bounded_and_measured`, `test_one_slow_host_does_not_delay_the_rest`,
  `test_budget_defers_the_rest_and_next_cycle_takes_them_first`,
  `test_operations_keep_database_capacity_during_a_cycle`,
  `test_a_cycle_that_cannot_start_in_time_is_dropped`,
  `test_concurrency_never_exceeds_half_the_pool`; kept: `test_overlapping_probe_is_skipped`,
  `test_one_offline_machine_does_not_stop_the_fleet`.

**Reused addresses and changed endpoints (05d), existing tests kept and mapped:**
- `test_reused_ip_cannot_silently_trust_another_server`: a different server answering at a
  known address is reported as a changed key, not reachable.
- `test_changed_endpoint_discards_inflight_result`: a result whose endpoint changed during the
  probe is discarded.
- `test_monitor_does_not_establish_first_contact_trust`.

**Address moves (06a), existing tests kept and mapped:**
- `test_move_preserves_identity_and_inspects_new_address`.
- `test_cluster_membership_is_preserved`.
- `test_move_rejects_different_host_key`.
- `test_provisioned_machine_cannot_change_provider_identity`.

**Refusals name the reason (06b):**
- A busy machine or cluster:
  `Cannot change its address while "Inspect machine cp-1" is running on cp-1. Wait for it to
  finish, or cancel it, then try again.` For a busy cluster, the message says "on its cluster".
  The details carry `reason: operation_in_progress`, `operation_id`, `operation_title` and
  `operation_status`. Removal now checks this too; before, it was refused only for cluster
  members.
- Cluster member, for removal and destroy alike:
  `worker-1 is a worker node of cluster 'prod', so it cannot be removed from the inventory.
  Remove the node from cluster 'prod' first, or delete the cluster.` The details carry
  `reason: cluster_member`, `cluster_id`, `cluster_name` and `role`.
- Duplicate address: the details carry `reason: address_in_use` and the address.
- The UI shows the message in the error toast. The menu labels a cluster member's actions
  "Remove (node of prod)" and "Destroy (node of prod)", and disables them.
- Tests: `test_busy_machine_refusal_names_the_operation` (address change and removal),
  `test_busy_cluster_refusal_says_its_the_cluster`,
  `test_cluster_member_removal_names_the_cluster`,
  `test_duplicate_address_refusal_names_the_reason`; kept:
  `test_active_operation_blocks_address_change`,
  `test_duplicate_address_does_not_change_machine`.

**Removal is record-only (06c):**
- `test_removal_never_contacts_the_host`: removing a machine makes no connection, login attempt
  or command on its (fake) server, and the removal is audited.
- The dialog says: "The platform forgets this machine, its facts and its pinned host key. It
  does not connect to the server: nothing is changed on the server itself, and its software and
  data stay as they are. Registering it again trusts its host key anew."
- The success toast repeats that nothing was changed on the server.

**Destroy (06d), existing guards kept and mapped:**
- Only `provisioned` machines can be destroyed: `test_registered_servers_cannot_be_destroyed`.
- The provider refuses resources without its marker: Local Docker's `io.kplatform.local-node`
  label (`test_local_refuses_unmanaged_containers`) and Proxmox
  (`test_proxmox_never_adopts_or_deletes_foreign_vms`).
- Type-to-confirm on the server: 428 without `confirm` (`test_provision_power_destroy`). In the
  UI, the destroy dialog needs the name typed.
- Cluster nodes are refused, naming the cluster.

**Finding the actions:**
- The ⋯ column of the machine list is pinned to the right edge (`sticky right-0 bg-card`, with
  the row's hover color). The header is labelled "Actions" for screen readers.
- Actions and dialogs moved into `useMachineActions`, which the list and the machine page
  (`/infrastructure/machines/<id>`) share. After removal, the page returns to the list.

**Checks:**
- **Backend:**
  - `test_phase3_connectivity.py`: 16 tests.
  - The affected suites (`test_machine_health`, `test_machine_addresses`,
    `test_phase3_inventory`, `test_provisioning_api`, `test_phase3_inspection`): 74 passed.
  - **Full suite: 1671 passed** (run alone; 1655 before plus the 16 new tests). Ruff, format and Mypy clean.
- **Frontend:** typecheck, lint, **155 Vitest tests** (1 new) and the production build. The image
  `kplatform-test-ui:phase3-step6` passed the same checks in Linux.
- **Browser:** the new `scripts/check-phase3-connectivity.py` passed for platform-admin,
  operator and viewer. At a 1,000 px window (the table overflows), it checks:
  - the source line and operation link, and a stale result reading as unknown;
  - the separate node fact;
  - the pinned ⋯ staying at the right edge before and after scrolling sideways;
  - the same menu on the machine page, with a cluster member's removal disabled;
  - the record-only removal wording;
  - a refused removal showing the operation, with the dialog left open;
  - the accepted removal returning to the list;
  - for viewers, no actions.

  `check-phase3-machines.py` (updated: the machine page now links the cluster twice),
  `check-phase3-inspection.py` and `check-phase3-credentials.py` passed again on the same image.
- **Local stack (rolled out with Thomas's approval):**
  - Idle check: 0 active operations and 0 enabled schedules, with the live database at `0027`.
  - `0028` was applied to the live database (2 machines; both new columns empty until the next
    probe). On the test database, `0028` was also downgraded and upgraded again.
  - The API, worker and beat were restarted: pids 48291, 48292 and 48293. Readiness reports the
    database at head `0028`.
  - The first monitor cycle wrote `reachable` with source `monitor` for worker1 and tsnode1. Read
    from the database, nothing was changed on either host.
  - :3000 now runs `kplatform-test-ui:phase3-step6`. The Help check and the Phase 1 UI suite
    passed for all roles.
  - Afterwards: 0 active operations, 0 enabled schedules.
  - No live drill: nothing in this step needs a real host beyond that check (see the Step 6
    record in the plan).

## Step 7 completion evidence — December 17, 2026

**Results view (07a):**
- Every target gets an outcome:
  - `ssh` (an SSH greeting);
  - `refused`;
  - `timed_out`;
  - `unreachable` (no route or another network error);
  - `not_ssh` (it accepted the connection but sent no SSH greeting);
  - `skipped` (not probed).

  Before, only the SSH servers found were kept.
- The result holds `hosts`, every other target as `address:port` by outcome (`targets`),
  `counts`, `scanned`, `total` and `complete`.
- Found servers carry the banner's OS hint (labelled "a hint only") and any inventory match:
  - **endpoint**: a machine is registered at this address and port;
  - **address**: the address is known for a machine, reached on another endpoint.

  Each match links to the machine. Before, a match needed the exact SSH endpoint.
- The page has outcome filters with counts. Other targets are listed (the first 500, with the
  rest in the operation result).
- A scan that did not probe every target shows a **Partial** label and "This scan was stopped
  after 8 of 40 probes. The results below are partial. 32 targets were not probed".
- Older scans, without outcomes, still display.
- Tests: `test_every_target_has_an_outcome` (a real SSH greeting, an HTTP server, a silent
  listener and a closed port on loopback; timeouts and no route simulated) and
  `test_scan_result_matches_the_inventory`. Vitest: "labels a stopped scan with results as
  partial, not empty" and "reads scans made before outcomes were recorded".

**Cancellation (07b):**
- **Found and fixed:**
  - Cancelling discarded everything the scan had found. The partial result is now stored on
    the cancelled operation, with `complete: false` and `stopped: "cancelled"`. The log says
    "Stopped after 8/40 probes (…); the results so far are kept".
  - The scan checked for cancellation only every 512 probes: with the 10 s timeout, up to about
    80 s. Probes now run in rounds of one per worker (128), checked between rounds. A scan stops
    within one round, at most two probe timeouts.
  - The UI had no cancel. Writers now have **Cancel scan** while a scan runs, which shows
    "Stopping…" until the scan ends.
- Tests: `test_stop_request_ends_the_scan_within_one_round` (4 probes at once and a stop after
  the first round: exactly 4 probed, 16 listed as not probed) and
  `test_cancelled_scan_keeps_the_results_so_far` (cancelled during the second round of 4: 8 of
  40 probed, the server found kept, 32 not probed, nothing probed after that round).

**Register from a result (07c):**
- **Register** opens the normal registration dialog with only the address, port and a name
  suggested from the reverse DNS name filled in. A note says the banner is not verified,
  nothing is trusted from it, and the host key is checked at first contact. The expected
  fingerprint field stays empty.
- The scan result holds no key material, and the registered machine's key is pinned by its own
  first contact: `test_registering_a_found_server_trusts_nothing_from_the_scan`.
- Endpoints already registered have no **Register** button. The column is pinned to the right
  edge.

**Bounds, audit and per-user limit (07d):**
- `GET /network-discovery/limits` publishes the bounds:
  - 8,192 probes, 32 ranges, 8 ports;
  - a 0.2–10 s timeout (default 1.5 s);
  - 128 probes at once;
  - 1 running scan per user;
  - whether public ranges are allowed;
  - and that no credentials are sent.

  The page shows them, and estimates the probes before scanning: "254 addresses × 1 port =
  254 probes". It disables **Scan** above the limit or for a timeout out of range.
- The server enforces the same bounds:
  - public ranges and malformed ranges are refused;
  - so are more than 8,192 probes ("4094 addresses on 3 port(s) make 12282 probes (max 8192)"),
    33 ranges, 9 ports, port 0, and timeouts of 0.1 s or 11 s;
  - none of these starts an operation.

  Tests: `test_target_parsing`, `test_bounds_are_enforced` (7 cases) and
  `test_limits_are_published`.
- **New:**
  - `DISCOVERY_CONCURRENCY` (default 128, 1–128).
  - `DISCOVERY_SCANS_PER_USER` (default 1, 1–8). A second scan is refused with 409: "You
    already have a scan running ("Network discovery …"). Wait for it to finish or cancel it,
    then start another (limit: 1 running scan per user)." The details carry
    `reason: scan_limit`. Requests take turns under a per-user database lock, and other users'
    scans do not count. Test: `test_one_running_scan_per_user`.
- The audit record `network.discover` already existed. It now carries the full range list,
  address and probe counts, ports, timeout and whether public ranges were allowed. Cancelling is
  audited as `operation.cancel`. Test: `test_scans_are_audited`.
- Viewers can open the page read-only: the scans, results and limits, with no scan, cancel or
  register controls. The page used to need `infrastructure.write`. On the server, viewers
  still cannot start or cancel a scan:
  `test_viewers_read_scans_but_cannot_start_or_cancel_them`.

**Only the machine's own addresses (planned from the Step 5 drill):**
- `detect.sh` (now version 3) leaves out addresses on pod-network, tunnel and virtual-bridge
  interfaces:
  - Kubernetes CNIs: `cali*`, `tunl*`, `vxlan*`, `flannel*`, `cni*`, `cilium*`, `weave`,
    `kube-ipvs*`, `kube-bridge`, `nodelocaldns`;
  - Docker: `docker*`, `br-*`, `veth*`;
  - libvirt: `virbr*`;
  - LXC/LXD: `lxcbr*`, `lxdbr*`;
  - Podman: `podman*`.

  A plain bridge such as `br0` that carries the host's own address is kept. Documented in
  [`machine-inspection.md`](machine-inspection.md).
- `test_inspection_records_only_the_machines_own_addresses` runs the script's own function
  against a stub `ip` listing 17 interfaces. Only the 3 real addresses are recorded.
- The real `detect.sh` ran again in all 14 OS containers (`scripts/check-phase3-detect.py`):
  each was classified as before, with no filesystem change.
- Existing machines keep their recorded addresses until they are next inspected.

**Checks:**
- **Backend:**
  - `test_phase3_discovery.py`: 18 tests. `test_scan_finds_ssh_servers_only` was updated for
    the outcomes.
  - The affected suites passed: `test_provisioning_api`, `test_infrastructure_providers` and
    `test_phase3_inspection`.
  - **Full suite: 1689 passed** (run alone; 1671 before plus the 18 new tests). Ruff, format
    and Mypy clean.
- **Frontend:** typecheck, lint, **161 Vitest tests** (6 new in `discovery-model.test.ts`) and
  the production build. The image `kplatform-test-ui:phase3-step7` passed the same checks in
  Linux.
- **Browser:** the new `scripts/check-phase3-discovery.py` passed for platform-admin, operator
  and viewer at a 1,000 px window. It checks:
  - the published limits;
  - a complete scan's servers, OS hints and both kinds of inventory match;
  - each outcome's targets;
  - a partial scan's label, counts and the targets never probed;
  - for writers: the running scan's cancel, the probe estimate and its limit, the timeout
    bound, a second scan refused with the reason, the pinned **Register** column, and the
    registration dialog prefilled with only the address and port;
  - for viewers: no scan, cancel or register controls.

  The first runs failed on three mistakes in the check itself: a button name matched as a
  substring, Next.js's hidden route announcer counted as a second alert, and the page was
  write-only for viewers. That last one was a product decision, now changed and recorded
  above.
- The connectivity, machines, inspection and credentials checks passed again on the same
  image.
- **Local stack (rolled out with Thomas's approval):**
  - Idle check: 0 active operations and 0 enabled schedules, with the database at `0028`.
  - The API and worker were restarted: pids 53991 and 53992 (beat 48293 unchanged). Readiness is
    ok, and `GET /network-discovery/limits` is served (401 without a session).
  - :3000 now runs `kplatform-test-ui:phase3-step7`. The Help check and the Phase 1 UI suite
    passed for all roles.
  - Afterwards: 0 active operations, 0 enabled schedules.

**Level 1 live drill (authorized by Thomas; 33 checks, all passed on the first run):**
- **A, the machines' own addresses on real hosts:** worker1 and tsnode1 were re-inspected with
  `detect.sh` v3. This is read-only: the sudo `true` probe and the script.
  - worker1 dropped Calico's `10.244.235.128`.
  - tsnode1 dropped libvirt's `virbr0` `192.168.122.1` and Calico's `10.244.192.0`.

  Each now records only its primary address (`192.168.18.8`, `192.168.18.11`), and every own
  address from before is kept. Both inspections succeeded, not partial. Lifecycle state and host
  keys are unchanged. The only other change was worker1's free disk on / (1 → 2 GB). The machine
  details no longer show a pod-network address.
- **B, a scan of just the two hosts:** a scan of `192.168.18.11` and `192.168.18.8` on port 22,
  through the live worker:
  - It was complete (2 of 2 probes) and found both: `SSH-2.0-OpenSSH_10.5` and `_10.6`, hinted
    "Linux/Unix (OpenSSH)". Fedora's banners name no distribution.
  - Each was matched to its machine by endpoint.
  - It was audited with its ranges and probe count of 2.
  - The page showed both as "Registered at this address and port", linked to the machines, with
    the published limits.

  The scan read only the SSH greeting: no credential was sent. The scan operation stays in the
  Default organization's history.
- **Postflight:** the Default organization's machines (apart from the refreshed addresses),
  credentials and connections are unchanged. Both nodes are Ready, active pods are unchanged, and
  there are 0 enabled schedules and 0 active operations. The drill created nothing to clean up.
- Driver: `.tools/phase3-live/level1_step7.py`, with its report `level1_step7.json` (both
  gitignored).

**Follow-up: "Existing Kubernetes" knows the platform's own clusters (asked by Thomas after the
drill):**
- Both live machines showed "Existing Kubernetes: this machine already belongs to a Kubernetes
  cluster; it must be reset before joining a new one", although they are nodes of `test-cluster`,
  which the platform installed (assigned since November 11, unchanged). The check looked only for
  `kubelet.conf` or `admin.conf`. It was a warning, not an error: both machines stayed ready.
- The inspection now passes the machine's platform cluster assignment to the check:
  - **A node of a platform cluster passes**, naming the cluster and role: "worker node of cluster
    'prod', which the platform manages".
  - **Kubernetes configuration anywhere else still warns** with the old message, because the
    machine belongs to a cluster the platform does not manage.
  - A new cluster still refuses a machine that already has `kubelet.conf` (unchanged).
- The published rule was updated in `facts.py` and
  [`machine-inspection.md`](machine-inspection.md). The document test keeps them in step.
- Tests: `test_phase3_existing_kubernetes.py` (3 tests). They cover the rule, a cluster's nodes
  passing while a machine joined elsewhere warns and is refused by a new cluster, and
  re-inspection after joining the platform's cluster.
- Full backend suite after the change: **1692 passed** (37 min 52 s); Ruff, format and Mypy clean.
  Deployed December 17: API and worker restarted after an idle check (no active operations).
- Confirmed live by Thomas: after re-inspection, worker1 and tsnode1 show "Existing Kubernetes"
  passing as nodes of `test-cluster`.
- Stored checks change at a machine's next inspection.

## Step 8 completion evidence — December 18, 2026

**What a connection shows (08a):**
- `GET /provider-connections` and `/{id}` now return, besides status and machine count:
  - `credential`: `{id, name, kind}`, never the value;
  - `endpoint`, `tls_mode` and `tls_detail`, from a summary each provider declares
    (`connection_summary`): Local Docker names its socket and network (`local_socket`); Proxmox
    its URL and node, with `pinned` (the fingerprint), `ca_bundle` or `system_trust` (a pin wins
    over a CA, as in `http.py`); AWS, Azure and GCP their region, subscription or project
    (`system_trust`); vSphere its server, `not_verified` when `verify_tls` is off;
  - `validation`: the latest `provider.validate` run (operation, status, times);
  - on `/{id}`, `machines`: those that belong to the connection, with whether each is
    platform-created.
- The list shows the provider and preview badge, credential, endpoint and TLS badge, and links
  each connection to its own page. The page shows the validation (with the failure's
  explanation), what it reached, the identity fields, access details, owned machines and the
  provider's machines. The list row and the page share their actions (`useConnectionActions`);
  the actions column is pinned to the right edge.
- **Found and fixed:** any connection never validated showed a spinning "Validating". It now
  shows "Validating" only while a validation operation runs, and "Not validated" otherwise; the
  list polls only while a validation runs.
- Tests: `test_a_connection_shows_provider_credential_endpoint_tls_validation_and_machines` and
  `test_every_provider_summarizes_its_endpoint_and_tls_and_declares_real_identity_fields`.
  Vitest: `connection-model.test.ts` (5 tests).

**Validation errors (08b):**
- A validation runs once and is never retried. A failure sets `status: error` and a
  `status_code`: `auth_failed`, `tls_failed`, `unreachable`, `rejected` (reached and
  authenticated but not usable, such as an offline node), `identity_changed` or `failed`. The UI
  labels each and explains what to do. TLS failures are now a separate error
  (`ProviderTlsError`), not "unreachable".
- **Found and fixed:** an error that was not a provider error (a provider bug or unexpected
  response) left the connection "unknown" with no explanation. It is now recorded as a failure.
- The stored message, the operation's error and result, and its logs are scrubbed of the
  credential. Tested with a provider that quotes the token in its error.
- Tests: `test_validation_failures_say_why_and_never_contain_the_secret` (Proxmox: refused
  token, offline node, TLS, unreachable, an echoed secret, five runs each its own operation) and
  `test_cloud_validation_failures_are_explained` (Azure refused secret; AWS account recorded).

**Identity, re-validation and delete (08c):**
- Each provider declares `identity_fields`: Local Docker `docker_host`, `network`, `subnet`;
  Proxmox `api_url`, `node`; AWS `region`, `assume_role_arn`; Azure `tenant_id`,
  `subscription_id`, `resource_group`; GCP `project_id`; vSphere `server`, `datacenter`. A key
  or token rotation (a new AWS access key ID, Proxmox token ID or Azure client) is not an
  identity change.
- While machines belong to the connection, a change to one is refused with 409
  `identity_change`, naming the fields and machines. Without machines it is allowed, the recorded
  identity starts over, and the connection is validated again. The audit record carries the
  changed keys and the identity values before and after.
- Validation records what it reached (`identity_details`: AWS `account`, GCP `project`, Local
  Docker `engine_id`) in `validated_identity`. While machines exist, reaching another one (for
  example after a credential swap) fails with `identity_changed` and keeps the recorded identity.
- Provisioning needs a passing latest validation; before, only a failed one was refused.
- Delete is refused while machines belong to the connection (naming up to five and the count)
  and while an operation runs on it, before asking for the name.
- The editor locks the identity fields while machines exist and announces an identity change
  otherwise.
- Migration `0029` adds `status_code` and `validated_identity` to `provider_connections`.
- Tests: `test_identity_cannot_change_while_the_connection_owns_machines`,
  `test_provisioning_needs_a_passing_validation`,
  `test_validation_that_reaches_another_engine_or_account_does_not_adopt_it` and
  `test_delete_is_refused_with_the_reason`.

**Discovery and import never adopt (08d):**
- Discovery reports `managed` (the platform's ownership marker) for every provider: the
  Local Docker label, the Proxmox `kplatform` tag, the AWS and Azure tags, the GCP label and the
  vSphere guest setting. Its result records the connection's identity fields.
- An import must match the connection's latest successful discovery made with its current
  identity (409 `not_discovered` otherwise). Whether the machine is platform-owned
  (`provisioned`) comes from that result, never from the request.
- **Found and fixed:** power and network changes did not check ownership, so an imported Proxmox
  VM the platform never created could be powered on and off. They now need a platform-owned
  machine (409 `not_platform_owned`); destroy already did. The machine menu offers power only
  for those.
- Tests: `test_import_uses_the_discovery_result_and_only_marked_machines_get_lifecycle_control`
  and `test_a_discovery_from_before_an_identity_change_cannot_be_imported`;
  `test_import_discovered_machine` now discovers first.

**Checks:**
- **Backend:** `test_phase3_connections.py`: 10 tests. **Full suite: 1707 passed** in 6 min 47 s
  on the new Apple Silicon machine (1692 before, plus 5 tool-lock tests and the 10 new ones).
  Ruff, format and Mypy clean.
- **Frontend:** typecheck, lint, **166 Vitest tests**, and the image
  `kplatform-test-ui:phase3-step8` (the same checks and the production build in Linux).
- **Browser:** the new `scripts/check-phase3-connections.py` passed for platform-admin, operator
  and viewer. The machines, credentials, inspection, connectivity and discovery checks passed
  again on the same image; the machines check's connection fixture gained the new fields. The
  first runs failed because macOS had not yet let `chrome-headless-shell` into the Documents
  folder (see [setup on a new machine](setup-on-new-machine-requirements.md)).
- **Local stack (rolled out with Thomas's approval):**
  - Idle check: 0 active operations.
  - Migration `0029` applied to the live database.
  - The API and worker were restarted: pids 21086 and 21087 (beat 10446 unchanged). Readiness is
    ok with the database at `0029`.
  - :3000 now runs `kplatform-test-ui:phase3-step8`; `phase3-step7` is kept as the one backup
    image. The Help check, the Phase 1 UI suite and the Step 8 check passed for all roles.

**Level 1 live drill through the UI (authorized by Thomas; 34 checks, all passed):**
- Run in the retained "Phase 3 live tests" organization with real Keycloak sign-ins
  (platform-admin, a temporary operator and viewer); the database was only read.
- **A, Local Docker on this Mac:** added in the UI with a socket that does not exist: "Not
  reachable", with "Cannot reach the Docker daemon" and the explanation on its page. Edited in
  the UI to Docker Desktop's socket (an identity field, allowed without machines, with the
  editor's notice): connected, the reached engine ID equal to `docker info`, the change audited
  from and to. Discovery on the connection's own network found nothing and recorded the identity
  it ran with; no Docker container or network was created.
- **B, Proxmox with a dummy token:** an endpoint answering without TLS (this Mac's UI port) gave
  "Certificate not trusted"; the row showed the preview badge and the credential, and
  "Provision (validate first)" disabled; the API refused provisioning (`not_validated`). After
  an endpoint change to `192.0.2.10` (TEST-NET-1): "Not reachable". Each validation was its own
  operation, and the dummy secret appeared in no response, operation, log or page.
- **C:** the viewer saw the connections with no actions, and a write was refused (403). The
  operator deleted both connections in the UI.
- **Run 1** stopped at its first check: it assumed this Mac had no default Docker socket, but
  docker-py reached Docker Desktop through it, so the connection validated. The drill was
  corrected to use a socket path that does not exist; its cleanup and postflight were clean.
- **Not covered live:** the identity guard while machines exist and the import rules need
  machines, which this drill may not create; the automated tests cover them.
- **Cleanup and postflight:** the connections, the credential and the temporary memberships are
  gone (the organization keeps only its built-in SSH connection). The Default organization's
  machines, credentials and connections, Docker's containers and networks, the cluster's nodes
  (both Ready) and active pods are unchanged; 0 enabled schedules and 0 active operations.
- Driver: `.tools/phase3-live/level1_step8.py`, with `level1_step8.json` and
  `level1_step8-output.txt` (run 1: `level1_step8-run1*`), all gitignored.

## Step 9 completion evidence — December 18, 2026

**Host requirements (09a):**
- [`local-docker.md`](local-docker.md) documents Docker Engine or Docker Desktop (Linux
  containers), privileged containers (with what that means for the host), cgroup v2, memory,
  disk, internet for the first image build, the address pool and fixed ports, restart behavior,
  the provider check's codes and the failure codes.
  `test_host_requirements_are_documented_and_match_the_code` and
  `test_failure_codes_in_the_document_are_the_providers` keep it in step with `local.py`.
- Validation checks what Docker reports: an engine running Windows containers is refused;
  cgroup v1 and less than 4096 MB of memory are warnings in the message and details.
  Test: `test_validation_checks_what_docker_reports`.

**After a Docker or worker restart (09b):**
- Containers have `unless-stopped`, fixed addresses (label `io.kplatform.ip`) and fixed host
  ports, and keep their SSH host keys in `/etc`. `test_after_a_docker_restart_machines_keep_address_ports_and_container`
  restarts the fake engine: same container, address and ports; the check finds nothing.
- **New provider check** (`provider_check.py`): a machine's provider state is compared with its
  record and stored as `provider_checked_at` and `provider_problems` (migration `0030`). Codes:
  `port_in_use` and `start_failed` (Docker's `State.Error` quoted), `address_changed`,
  `network_detached`, `ssh_endpoint_changed`, `api_endpoint_changed`, `missing`,
  `provider_unreachable`, `check_failed`. A stopped machine is not a problem; its power state and
  time are updated.
  - Background: `machines.provider_check` every 60 s (expires rather than queues) for Local
    Docker connections, with 10 s Docker calls and a half-interval budget.
  - On demand: `POST /provider-connections/{id}/check` (`provider.check`, read-only) for any
    provider with the `status` capability.
- Tests: `test_a_port_taken_during_the_restart_is_reported_and_recovers` (reported, power stopped,
  start fails with `port_in_use`, the retried operation succeeds once the port is free, same
  ports), `test_changed_address_endpoint_and_missing_container_need_attention`,
  `test_the_background_check_covers_local_connections_and_an_unreachable_daemon`,
  `test_a_provision_resumed_after_a_worker_restart_reuses_its_container` and
  `test_the_background_check_is_scheduled_every_minute_and_never_queues_up`.
- The UI shows "Needs attention" with the reason under the machine's lifecycle state (list and
  page), a "Provider check" line in its details, and each owned machine's check on the
  connection's page, with **Check machines** for writers.

**Failures (09c):**
- Docker errors are classified (`LocalDockerError`): `disk_full` ("no space left on device"),
  `port_in_use`, `image_pull_failed` (the base image cannot be downloaded) and
  `image_build_failed`. Each message says what to do; the code reaches the operation's error.
  Before, a full disk and a pull failure surfaced as raw Docker text with a generic code.
- The failed operation is retried from the operation page once the cause is fixed; provisioning
  resumes and reuses what it created. Tests: `test_a_full_disk_fails_clearly_and_the_operation_can_be_retried`,
  `test_image_failures_are_explained_and_retryable` (3 cases) and `test_a_missing_image_is_built_again`.
- Port conflicts while provisioning were already retried with new ports
  (`test_local_retries_when_a_parallel_provision_took_the_address`).

**Destroy and discovery (09d):**
- Only a container with the platform's label is removed (unchanged, `test_local_refuses_unmanaged_containers`).
- **New:** destroy also removes the network once no container uses it, only when it carries the
  platform's label; it returns a cleanup report (`removed`, `left_behind`) kept in the
  operation's result, with a warning in its log for anything left behind. Before, the network
  stayed and nothing was reported. Tests:
  `test_destroy_removes_container_volume_and_the_unused_network_and_reports_it` (a network kept
  while an unrelated container uses it; a volume in use reported as left behind) and
  `test_destroy_never_removes_a_network_the_platform_did_not_create`.
- Discovery's result lists `missing_from_provider`: inventory machines whose container is gone,
  shown on the connection's page. Test: `test_discovery_lists_inventory_machines_the_provider_no_longer_has`.

**Checks:**
- **Backend:** `test_phase3_local_docker.py`: 17 tests. **Full suite: 1724 passed** (7 min 3 s;
  1707 before plus the 17 new ones). Ruff, format and Mypy clean.
- **Frontend:** typecheck, lint, **168 Vitest tests** (2 new for the provider check summary), and
  the image `kplatform-test-ui:phase3-step9`.
- **Browser:** the new `scripts/check-phase3-local-docker.py` passed for platform-admin, operator
  and viewer, and the six earlier Phase 3 checks passed again on the same image.
- **Local stack (rolled out with Thomas's approval):**
  - Idle check: 0 active operations. Migration `0030` applied to the live database.
  - API, worker and beat restarted (beat for the new schedule): pids 24591, 24592 and 24593.
    Readiness ok; the first `machines.provider_check` ran (no Local Docker connection yet).
  - :3000 now runs `kplatform-test-ui:phase3-step9`; `phase3-step8` is the one backup image and
    `phase3-step7` was removed. The Help check, the Phase 1 UI suite and the Step 8 and Step 9
    checks passed for all roles.

**Level 1 live drill through the UI (authorized by Thomas; 35 checks, all passed on the first run):**
- Run in the retained "Phase 3 live tests" organization on this Mac's Docker Desktop 29.10.2, as a
  temporary operator; the platform database was only read.
- **A:** a Local Docker connection on its own network (`kplatform-l1-<run>`), added and validated
  in the UI.
- **B:** one machine provisioned from the provisioning page. The node image did not exist and was
  built (about 230 MB, from `ubuntu:24.04`); the machine became ready, inspected (Ubuntu 24.04.5)
  with its host key pinned, on its fixed address `172.28.0.10` with SSH and the API published on
  fixed `127.0.0.1` ports.
- **C:** `docker restart` of its container: same container, address and ports; re-inspection from
  the machine page succeeded against the pinned host key; **Check machines** found it matching.
- **D:** Stop and Start from the machine page: the power state followed, nothing needed attention,
  and the address and ports stayed the same.
- **E:** `docker network disconnect`: the check reported `network_detached`, and the machine page
  showed "Needs attention" with the reason; after reconnecting with its fixed address the check was
  clean.
- **F:** destroyed from the machine page: the result reported the container, its volume and the
  network removed and nothing left behind; Docker confirmed all three gone, and the machine left
  the inventory.
- **Cleanup and postflight:** the connection, the key credential and the temporary membership are
  gone. Docker's containers, networks and volumes are exactly as before; the new node image and the
  `ubuntu:24.04` base stay cached (expected, as for any first provision). The Default
  organization's records, the cluster's nodes (both Ready) and active pods are unchanged; 0 enabled
  schedules and 0 active operations.
- Driver: `.tools/phase3-live/level1_step9.py`, with `level1_step9.json` and
  `level1_step9-output.txt` (gitignored).

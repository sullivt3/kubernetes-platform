# Phase 3 completion plan

Recorded December 14, 2026, against baseline `6bbbe3a` (Phase 2 closed).
**Status: Steps 1–9 complete ([acceptance checklist](phase-3-acceptance-checklist.md): 36 of 48 criteria verified); Steps 10–12 unstarted.** Phases 1 and 2 remain closed within their
documented contracts ([Phase 1](phase-1-closure.md), [Phase 2](phase-2-closure.md)).
Do not restart the project, replace the provider/host-execution architecture or begin
Step 1 without Thomas's instruction. Each step needs its own authorization, as in Phase 2.

The plan has **12 focused steps to finish Phase 3 and harden it for the first supported
deployment**. Most of the backend, providers and UI already exist and some of it has live
evidence. The work is to make it consistent, safe and demonstrably complete: an
acceptance contract, then targeted fixes, then automated and live evidence, then a closure
record. This is a delivery sequence, not a time estimate or a promise to finish in one turn.

## Original requirements and closure scope

The roadmap's Phase 3 is recorded in the [README](../README.md) and
[architecture](architecture.md#providers-in-phase-3) as:

- SSH machines: register existing Linux servers by address, with encrypted credentials and a
  pinned host key.
- Inspection: OS, hardware and Kubernetes prerequisites over SSH.
- Network discovery: scan address ranges for SSH servers to register.
- Local Docker provider: provision, power, destroy and discover container machines.
- Proxmox VE (preview, **future development**): clone, configure, power, delete, discover and
  network VMs.
- Cloud foundations (preview, **future development**): AWS, Azure and GCP connection validation and read-only
  instance inventory.

The [loose-ends table](phases-1-8-loose-ends.md) adds a carryover: preview integrations need
real-environment validation. The [production-readiness review](production-readiness-review.md)
gates PR-09 (per-integration qualification) and PR-10 (credential lifecycle, least privilege)
also apply to this surface.

**In scope:** everything up to a machine being "ready": inventory, trust, credentials,
inspection, connectivity health, address changes, removal, discovery, provider connections,
and the machine lifecycle of the Local Docker provider. Proxmox and cloud work is
[future development](#future-development-not-in-this-plan): there is no Proxmox host or cloud
account to support it now.

**Outside this phase:** these belong to Phases 4–5 and keep their own boundaries:
- installing Kubernetes on machines (kubeadm, K3s, RKE2, Kind, k3d);
- node add/remove and upgrades;
- cloud VM provisioning;
- managed EKS/AKS/GKE;
- AWS load balancers;
- vSphere.

This phase may touch shared code they depend on (the machine model, `host_access`, the
provider registry), but it must not change their behavior without saying so and testing it.

Completion means that a user with the right role can:
- register, trust, inspect, monitor, move and remove machines;
- discover candidate servers;
- manage provider connections;
- provision and operate Local Docker machines;

all through clear, authorized and recoverable flows with honest states. Proxmox and the cloud
providers keep their existing code, simulator tests and **preview** label unchanged. This phase
neither qualifies nor removes them; their contract work is future development.

## Inspected starting point

This table comes from reading the source, not from a new runtime test or a production claim.

| Area | Implemented starting point | Completion work |
|---|---|---|
| Machine inventory | **Infrastructure → Machines** list and `/infrastructure/machines/[id]` detail. Status, connectivity, facts, prerequisite checks, provider and cluster assignment. Routes: list, register, get, inspect, address change, delete, power, network, destroy. | Consistent URL state, filters, detail identity and coverage, matching the Phase 1/2 workspaces. Clear states for requested, provisioning, ready, failed, unreachable and stale. |
| SSH trust | Paramiko executor. The host key is **pinned on first contact (trust on first use)** and the fingerprint is shown afterwards. Re-trust is a type-to-confirm "Accept new host key" action. Address moves reject a different host key. Monitoring never establishes first trust. | Let users supply or verify the expected fingerprint *before* first trust. Report a changed key distinctly and audit re-trust. Review algorithm/key-type policy and the connect timeout. |
| Credentials | Encrypted SSH key/password, Proxmox token, vSphere password, AWS, Azure and GCP credential types. Create, list, get, replace secret, delete. Deleting a credential in use is already refused, naming its users; `rotated_at` and `last_used_at` are recorded. | Show where a credential is used before any delete attempt. Re-check after rotation. Confirm secret values never reach the browser, logs or operation output. |
| Inspection | `facts.py` runs a detection script and evaluates OS, network, DNS and other checks with pass/warn/fail. Fedora 43–45 have DNF5/zram handling. Re-inspect is an operation. | Publish the supported OS matrix and the meaning of each check. Show how old the facts are and mark failed inspections distinctly. Make sure re-inspection after an OS change works and explains itself. |
| Connectivity health | Background probe (default every 30 s). Stale results become unknown. One offline machine does not stop the fleet. Reused-IP and auth-failure cases are covered by tests. | Show freshness and source in the UI. Keep power state separate from SSH liveness. Bound probe concurrency for larger fleets. |
| Address change / removal | Address moves keep identity and re-inspect; a different host key, a duplicate address or active work refuses the move. Removal is type-to-confirm and only forgets the machine; destroy applies only to provisioned machines. | Make the effect on cluster membership and on the server explicit in the UI. Name the blocking operation when a move or removal is refused. |
| Network discovery | TCP connect plus SSH banner read; no credentials are sent. Private, loopback and link-local ranges only, unless `DISCOVERY_ALLOW_PUBLIC_RANGES` is set. At most 8,192 probes. Results live in the operation result and are matched to inventory. | A results view with explicit partial/timeout/refused states, cancellation, and register-from-result that runs normal trust and inspection. Make the bounds visible. |
| Provider connections | Create, update, delete, validate and discover. Machines can be provisioned and imported from a connection. HTTPS with TLS always verified; Proxmox can supply a CA bundle or a SHA-256 pin. Vendor SDKs are not used (SigV4, Azure client credentials, GCP JWT). | Show validation freshness and a clear status. Refuse or explain deleting a connection that still owns machines. Credential binding and rotation. Explicit preview labels. |
| Local Docker | Privileged systemd containers on the worker's Docker host: own network, fixed IPs, fixed loopback ports, content-hashed image. Ownership label; refuses unmanaged containers. Verified live once (single-node kubeadm). | Recovery after a Docker or worker restart; handling of resource limits and a full disk; destroy cleanup; discovery consistency; documented host requirements. |
| Proxmox (preview; future development) | Full-clone cloud-init template, CPU/memory/user/key/network, disk grow, guest-agent IP. Never adopts or deletes foreign VMs. Simulator `tests/fake_proxmox.py`. | Check simulator parity against the documented API, task failure and timeout paths, and guest-agent absence. Live gate only if an environment exists. |
| Cloud foundations (preview; future development) | AWS, Azure and GCP validate and discover (read-only inventory pages), with recorded-style responses. Provisioning code exists but is Phase 5. | Inventory pagination, regions and limits; error explanations; read-only UI states. Live gate only if an account is supplied. |
| Operations | Provisioning workflow: create (idempotent) → address → SSH → pin key → inspect. The machine row exists from the start, so failures are visible and retryable. | Check crash recovery, cancellation, retry identity and target exclusivity for every machine/provider operation, and that interrupted work is reported honestly. |
| Tests | Backend: providers (29), registry (9), addresses (8), health (9), provisioning API (6), plus lifecycle tests that use machines. | **No frontend unit tests and no browser runner for infrastructure.** No route-wide authorization test for Phase 3 routes. No acceptance map. |

Primary source anchors:

- [Machine routes](../backend/app/api/routes/machines.py),
  [provider connection routes](../backend/app/api/routes/provider_connections.py),
  [credential routes](../backend/app/api/routes/credentials.py).
- [Machine service](../backend/app/modules/infrastructure/service.py),
  [SSH executor](../backend/app/modules/infrastructure/ssh.py),
  [host access](../backend/app/modules/infrastructure/access.py),
  [inspection facts](../backend/app/modules/infrastructure/facts.py),
  [health](../backend/app/modules/infrastructure/health.py),
  [discovery](../backend/app/modules/infrastructure/discovery.py),
  [connections](../backend/app/modules/infrastructure/connections.py),
  [provider workflows](../backend/app/modules/infrastructure/provider_workflows.py).
- [Provider registry](../backend/app/modules/providers/registry.py),
  [base contract](../backend/app/modules/providers/base.py),
  [HTTP client](../backend/app/modules/providers/http.py) and
  [implementations](../backend/app/modules/providers/implementations/).
- [Machines UI](../frontend/features/infrastructure/machines.tsx),
  [connections](../frontend/features/infrastructure/connections.tsx),
  [provisioning](../frontend/features/infrastructure/provisioning.tsx),
  [discovery](../frontend/features/infrastructure/discovery.tsx),
  [inventory](../frontend/features/infrastructure/inventory.tsx).
- [Architecture](architecture.md#providers-in-phase-3), [Fedora hosts](fedora.md),
  [cluster integrations](cluster-integrations.md#machine-networking-and-power).

## Twelve-step delivery plan

1. **Establish the Phase 3 acceptance checklist**

   Write `phase-3-acceptance-checklist.md` in the same form as Phase 2's. Map each
   requirement and carryover to measurable criteria, an owning step and the evidence needed.
   Suggested groups:
   - P3-01 machine inventory workspace;
   - P3-02 SSH trust;
   - P3-03 credentials;
   - P3-04 inspection;
   - P3-05 connectivity health;
   - P3-06 address change and removal;
   - P3-07 network discovery;
   - P3-08 provider connections;
   - P3-09 Local Docker;
   - P3-10 operations and recovery;
   - P3-11 authorization and tenancy;
   - P3-12 qualification and closure.

   Record the per-provider capability matrix, limits (probe caps, timeouts, sizes) and the
   environmental gates. Proxmox and cloud are listed as preview / future development, with no
   criteria in this phase.

   Inspect source and tests only. No implementation, live run or infrastructure change.

   **Done when:** every requirement has criteria with an owner and evidence type, and the
   open environmental decisions are listed.

   Completed December 15, 2026: [phase-3-acceptance-checklist.md](phase-3-acceptance-checklist.md)
   defines 48 criteria in twelve groups (P3-01–P3-12) with owning steps.

   It records, read from source:
   - the provider capability matrix;
   - the role-to-permission mapping;
   - the destructive-action guards;
   - the limits.

   Source showed that deleting a credential in use is already refused, so this plan's
   credential row was corrected.

   One read-only database query found that worker1 (and tsnode1) are already registered in
   the Default organization as `test-cluster` nodes. Names and addresses are unique per
   organization, so the live run will register worker1 in a disposable organization and
   never change the existing record.

   Thomas decided (December 15) to keep the current tenancy model; Step 2 states and tests it
   as the contract. (Step 1 described that model wrongly as organization-wide. Step 2 found it
   is project-scoped, with an entire-organization view; see the
   [checklist tenancy section](phase-3-acceptance-checklist.md).)

   No code, tests, services or infrastructure changed.

2. **Make the machine inventory a consistent workspace**

   Apply the Phase 1/2 workspace rules to machines:
   - URL-held filters (provider, status, connectivity, cluster, project);
   - UID-pinned detail and tabs, with Back/Forward history;
   - explicit loading, empty, denied, failed and last-known states;
   - observation time on facts and connectivity.

   Distinguish lifecycle status, inspection result, SSH liveness and provider power state. Do
   not merge them into one "health" colour. Link machines to their cluster assignment and
   provider connection, and the reverse. Keep viewer controls read-only.

   **Done when:** fixture browser checks for three roles cover filters, pinned detail,
   history and every state, and backend tests cover tenancy on list and detail.

   Completed December 15, 2026: the machine inventory keeps filters and the open
   machine in the URL, with Back/Forward and reload. It shows lifecycle, inspection, SSH
   liveness and power as separate timed facts, and has distinct loading, empty,
   filtered-empty, denied, failed and last-known states. A missing or filtered-out selection is
   reported, never swapped. Machines link to clusters and connections and back, and viewers
   have no mutating controls.

   The work found a real defect: registering from a project returned a 500. Thomas chose
   uniqueness per project, so migration `0024` makes connection names unique per project, and
   machine names and addresses stay organization-wide with a clear 409. Tenancy was corrected
   to project-scoped.

   Power now has its own observation time: migration `0025` adds `power_observed_at`,
   written wherever the provider reports power.

   Checks: backend 1571 tests, frontend 146 tests and build, and the new
   `check-phase3-machines.py` for three roles. `0024` and `0025` were applied to the live
   database, the API, worker and beat were restarted, and the :3000 UI was swapped. A Level 1
   live run on worker1 passed 35 of 35 checks.

   See the [Step 2 evidence](phase-3-acceptance-checklist.md#step-2-completion-evidence--december-15-2026).

3. **Harden SSH trust**

   Let registration take an **optional** expected host-key fingerprint (Thomas's decision,
   December 14, 2026; a required fingerprint was considered and not chosen):
   - if it is given, refuse a mismatch before any credential is used;
   - if it is not, keep trust on first use but show the pinned fingerprint and the time of
     first contact, and say how to verify it.

   Report a changed host key as its own state, separate from an unreachable host or an
   authentication failure, with a clear next action.

   Re-trust:
   - stays type-to-confirm;
   - is audited with the old and new fingerprints;
   - must never happen automatically, including from the monitor, an address move or
     provisioning retries.

   Review the accepted key types and algorithms, the connect and command timeouts, and the
   rule that SSH secrets go to installers over stdin only.

   **Done when:** tests cover a supplied match, a supplied mismatch, trust on first use, a
   changed key, a re-trust audit, and the monitor and retries never trusting. The UI shows
   each state for all roles.

   Completed December 15, 2026:
   - Registration takes an optional SHA-256 fingerprint. It is checked during key exchange,
     before authentication, so a mismatch pins nothing and sends no credential (proven against
     a real paramiko server).
   - Trust on first use records how and when (migration `0026`), and the UI says how to verify.
   - A changed key and a refused login are their own states. The monitor, inspections, address
     moves and retries only record the presented key.
   - Re-trust names the exact new fingerprint, needs the typed name, and is audited on request
     and again when the key is pinned.
   - SHA-1 `ssh-rsa` and DSA are disabled. Key types and timeouts are documented.

   Checks: backend 1588 tests, frontend 148 tests and build, and the extended
   `check-phase3-machines.py` for three roles. Rolled out live together (migration `0026`, API,
   worker, beat and UI) after an idle check. A Level 1 drill on worker1 passed 38 checks: wrong
   fingerprint, refused login, verified registration, changed key, re-trust guards and recovery.
   It was cleaned up, and the Default records were unchanged. See the
   [Step 3 evidence](phase-3-acceptance-checklist.md#step-3-completion-evidence--december-15-2026).

4. **Complete the credential lifecycle**

   Show where each credential is used (machines, provider connections, clusters) before any
   delete attempt.
   - Deleting a credential in use stays refused, naming the users (already implemented).
   - Replacing a secret re-validates the affected connections or machines, or offers to.
   - Unused and failing credentials are visible.

   Confirm with tests that secret values never appear in API responses, logs, operation
   output, audit records or the browser. Confirm credentials are scoped to the
   organization/project and that a viewer cannot read metadata beyond what the role
   allows.

   This stays within the existing encrypted store; Vault and external stores remain
   outside the phase.

   **Done when:** usage, deletion guards and rotation have backend tests and UI states,
   and the redaction tests cover every credential type.

   Completed December 15, 2026:
   - Every credential lists its users (machines, provider connections, clusters and notification
     destinations), each with the state of its last check. The list has usage badges and a
     filter for unused, refused and needs-a-check credentials.
   - Deleting a credential in use shows its users. Notification destinations now count, so their
     link is no longer silently cleared.
   - Replace works for every kind and offers to re-validate the users with their own operations.
     A refusal shows on the credential and on the user.
   - Redaction is tested for all nine kinds across responses, logs and every database row,
     including against a provider that echoes the request. This found a provider error stored
     unmasked as a connection's status message; it is fixed, and the executor now also masks
     stored step outputs and results.
   - Scope, viewer limits and audit are tested.

   No migration. Rolled out live (API, worker, beat and UI) after idle checks. A Level 1 drill
   on worker1 passed 53 checks: usage, guards, rotation to a refused key and back, audit, the
   organization boundary and redaction. It was cleaned up, and the Default records were
   unchanged. See the
   [Step 4 evidence](phase-3-acceptance-checklist.md#step-4-completion-evidence--december-15-2026).

5. **Make inspection and prerequisites explainable**

   Publish the supported OS matrix (Fedora 43–45 and the other detected families) and what
   each check means, with its pass, warn and fail thresholds.

   Facts carry their inspection time, and a failed or partial inspection never shows the
   last good facts as current. Re-inspection after an OS change or upgrade updates support
   status and says why. Inspection stays read-only on the host and never installs anything.

   **Done when:** parser and evaluation tests cover each supported family and the edge
   cases (unknown OS, missing sudo, swap, low resources, no DNS). The UI shows check
   explanations and the age of the facts.

   Completed December 17, 2026:
   - The OS matrix and every check's meaning and pass/warn/fail rule come from one source in
     `facts.py`. They are published in [machine-inspection.md](machine-inspection.md) (a test
     keeps it in step), served at `GET /catalog/machine-inspection`, and shown in the machine
     details next to each warning or failure.
   - Each machine records its latest inspection (succeeded, partial or failed, with its time
     and error) separately from the age of the facts. Unreadable facts are never read as zero
     or kept from an older inspection; a failed inspection says the facts may be out of date;
     an address change clears the old facts.
   - Re-inspection lists what changed since the previous one, with the reason for each check
     whose status changed, so an OS upgrade explains why the machine became supported.
   - Inspection is read-only: through the API it runs only the sudo probe and `detect.sh`, and
     the real script left no filesystem change in containers of all 14 tested images.

   Migration `0027`, applied to the live database with Thomas's approval, and rolled out live
   (API, worker, beat and UI) after an idle check. A Level 1 drill re-inspected worker1 and
   tsnode1 and tested a failed inspection on the live worker. It found and fixed one wording
   bug (a check missing from a pre-Step-5 record read as "none" instead of "pass"), then passed
   38 checks. See the
   [Step 5 evidence](phase-3-acceptance-checklist.md#step-5-completion-evidence--december-17-2026).

6. **Make connectivity health and address/removal lifecycle clear**

   Show probe freshness and source. Keep SSH liveness separate from provider power state and
   from Kubernetes node state. Bound probe concurrency and measure it with a fixture fleet,
   such as 200 machines.

   Address change and removal:
   - name the blocking operation or cluster assignment when they are refused;
   - say exactly what changes, which is only the platform record, never the server.

   Destroy stays limited to machines the platform provisioned, with type-to-confirm.

   Make removal easy to find (noted by Thomas, December 17, 2026): pin the row-actions column
   (⋯) to the right edge of the machine list so it is visible without scrolling sideways,
   and give the machine's own page (`/infrastructure/machines/<id>`) its actions too. The same
   rule applies to every table's actions column; the others are tracked in
   [phases-1-8-loose-ends.md](phases-1-8-loose-ends.md).

   **Done when:** tests cover freshness, separation of the states, bounded probing,
   refusals with reasons, and that removal never contacts the host destructively.

   Completed December 17, 2026:
   - Each SSH result records its source: the monitor, or the operation (inspection, re-trust,
     install) that produced it, linked from the machine list and page. An address change clears
     the old result. A result older than its window still reads as unknown.
   - SSH liveness, provider power and Kubernetes node readiness are separate: the monitor never
     changes lifecycle or power (tested), and the machine page shows the Kubernetes node as its
     own fact, saying readiness comes from Kubernetes on the cluster's page.
   - Probing is bounded: 4 machines at once by default (`MACHINE_PROBE_CONCURRENCY`, capped at
     half the database pool), least recently checked first, no new probe after half the
     interval, and a cycle that cannot start within one interval expires. Measured with a
     200-machine fixture fleet (20 offline): one cycle took 6.7 s with at most 4 probes and 7
     pooled connections at once, and an operation ran alongside it without waiting.
   - Refusals name the reason in the message and the error details: the blocking operation
     (title and status), cluster membership (cluster and role) or an address already in use.
   - Removal states that only the platform record changes and the server is never contacted
     (tested: no command reaches the host). Destroy keeps its guards.
   - The ⋯ column is pinned to the right edge of the machine list, and the machine page has the
     same actions through a shared hook; after removal it returns to the list.

   Migration `0028` (`connectivity_source`, `connectivity_operation_id`), applied to the live
   database with Thomas's approval, and rolled out live (API, worker, beat and UI) after an idle
   check; the first monitor cycle recorded its source on both live machines. No live drill was
   needed. See the
   [Step 6 evidence](phase-3-acceptance-checklist.md#step-6-completion-evidence--december-17-2026).

7. **Finish network discovery**

   Give scan results a proper view:
   - each target is listed as SSH found, refused, timed out or skipped, with the banner's OS
     hint and any inventory match;
   - a scan whose probes did not all finish is labelled partial;
   - a running scan can be cancelled and stops promptly.

   **Register from result** opens normal registration, so trust and inspection run as in
   Step 3, with nothing trusted from the banner.

   Keep these rules and make them visible:
   - private ranges only, unless the setting is on;
   - at most 8,192 probes;
   - no credentials are sent.

   Add a per-scan rate or concurrency bound, a per-user limit on concurrent scans, and audit
   records for scans.

   Record only the machine's own addresses (added by Thomas, December 17, 2026, from the Step 5
   drill). Inspection currently lists every global IPv4 address as an "internal" address, so a
   cluster node also shows its pod-network tunnel address (Calico 10.244.x.x), and a libvirt host
   its `virbr0` bridge (192.168.122.1). Filter CNI, tunnel and virtual-bridge interfaces
   (for example `cali*`, `tunl*`, `vxlan*`, `flannel*`, `cni*`, `cilium*`, `docker*`, `virbr*`,
   `kube-ipvs*`) in `detect.sh`, so that inventory matching and search use real addresses only.

   **Done when:** tests cover target parsing, the bounds, cancellation, partial results,
   registering from a result, and that pod-network and bridge addresses are not recorded. Fixture browser checks cover the results view for three roles.

   Completed December 17, 2026:
   - Every target now has an outcome: SSH found, refused, timed out, unreachable, no SSH
     greeting, or not probed. The results view lists the servers found (port, banner OS hint,
     inventory match by endpoint or by known address, linked) and every other target by outcome.
   - Cancel is in the UI. Probes now run in rounds of one per worker instead of batches of 512, so
     a cancelled scan stops within one round. It keeps the results so far and is labelled partial,
     with the probes done and the targets never probed.
   - Register from a result opens the normal registration with only the address and port filled
     in, and says that nothing is trusted from the banner.
   - The bounds are published (`GET /network-discovery/limits`) and shown on the page, with a
     probe estimate before scanning. New: `DISCOVERY_CONCURRENCY` (128 at once) and
     `DISCOVERY_SCANS_PER_USER` (1 running scan per user; a second is refused, naming the
     running one). The scan audit record now carries the ranges, ports, probe count and timeout.
   - Viewers can open the page read-only (results, no scan, cancel or register controls); it
     used to be write-only. The Register column is pinned.
   - Inspection no longer records pod-network, tunnel and virtual-bridge addresses (`detect.sh`
     version 3), so inventory matching and search use the machine's own addresses.

   No migration. Rolled out live (API, worker and UI) with Thomas's approval after an idle
   check. A Level 1 drill passed 33 checks: re-inspecting worker1 and tsnode1 dropped their Calico
   and `virbr0` addresses, and a scan of just their two addresses found both, matched to their
   machines. See the
   [Step 7 evidence](phase-3-acceptance-checklist.md#step-7-completion-evidence--december-17-2026).

8. **Make provider connections a managed lifecycle**

   Each connection shows:
   - its provider and preview status;
   - its credential, endpoint and TLS mode (CA bundle or pin);
   - when it was last validated and the result;
   - the machines it owns.

   Behavior:
   - validation is explicit, with clear errors that contain no secrets;
   - a connection that still owns machines cannot be deleted without an explanation;
   - updates that change identity (endpoint, account, project) are refused or need explicit
     re-validation;
   - discovery and import show the ownership marker and never adopt foreign resources.

   **Done when:** every provider's connection flow has tests for validate, update, delete
   guards and error explanations, and the UI makes preview status and validation age
   visible.

   Completed December 18, 2026:
   - Each connection shows its provider and preview badge, its credential (name and kind; the
     value never reaches the browser), its endpoint and TLS mode (system CAs, supplied CA, pinned
     certificate, not verified, local socket), its latest validation (time, result, linked
     operation) and the machines it owns. Each provider declares its own endpoint and TLS summary.
     Connections have their own page (`/infrastructure/providers/connections/<id>`) with the same
     actions as the list row, and the actions column is pinned.
   - The status says what is true: Validating only while a validation operation runs (it used to
     spin for any connection never validated), Not validated, Connected, or the failure's reason.
   - Validation runs once per request and is never retried. A failure is classified (credential
     refused, certificate not trusted, not reachable, not usable, different account or engine,
     other), stored as `status_code` with a message scrubbed of the credential, and explained in
     the UI. An unexpected provider error is recorded as a failure instead of leaving the
     connection unvalidated. TLS failures are now told apart from unreachable endpoints
     (`ProviderTlsError`).
   - Each provider declares its identity fields (Local Docker: socket, network, subnet; Proxmox:
     endpoint, node; AWS: region, role; Azure: tenant, subscription, resource group; GCP:
     project; vSphere: server, datacenter). Changing one is refused while machines belong to the
     connection, naming them; without machines it is allowed and validated again. Rotating a key
     or token is not an identity change. Validation also records what it reached (AWS account,
     GCP project, Docker engine ID) and fails with `identity_changed`, keeping the recorded
     identity, when a credential swap reaches another one while machines exist. The editor locks
     these fields while machines exist and announces a change otherwise.
   - Provisioning needs a connection whose latest validation passed (it used to be refused only
     after a failure). Delete is refused while machines belong to the connection, naming them,
     and while an operation runs on it, before the name confirmation.
   - Discovery reports each machine's ownership marker for every provider and records the
     connection's identity. An import must match the latest discovery made with the current
     identity, and takes the marker from it, never from the request. Only a marked machine gets
     power, network and destroy; an unmarked one is inspected and used over SSH. (Before, an
     imported Proxmox VM without the marker could be powered on and off.)

   Migration `0029` (`status_code`, `validated_identity` on provider connections), applied to the
   live database with Thomas's approval, and rolled out live (API, worker and UI; beat unchanged)
   after an idle check. A Level 1 drill through the UI passed 34 checks: Local Docker on this
   Mac's real Docker (an unreachable socket explained, then the real socket, its engine ID
   recorded, discovery finding nothing and creating nothing), Proxmox with a dummy token (a real
   TLS failure, then an unreachable endpoint, provisioning refused, the secret in no page or
   log), viewer read-only, deletes in the UI. The identity guard with machines and import
   adoption are covered by the automated suite only. See the
   [Step 8 evidence](phase-3-acceptance-checklist.md#step-8-completion-evidence--december-18-2026).

9. **Harden the Local Docker provider**

   - Write down the host requirements: Docker Desktop or Engine, privileged containers,
     resources and the address pool.
   - After a Docker or worker restart, provisioned machines keep their fixed IPs, ports and
     SSH identity, or are reported as needing attention.
   - Handle failure cases with clear states and retryable operations: a full disk, a port
     already in use, a missing image or a build failure.
   - Destroy removes only labelled containers and their network once unused, and reports
     anything left behind.
   - Discovery matches the inventory.

   **Done when:** fake-engine tests cover restart, conflict and cleanup paths. A bounded
   live check on the local Docker host (Step 11) provisions, power-cycles, inspects and
   destroys an owned machine with cleanup verified.

   Completed December 18, 2026:
   - The host requirements are written down in [Local Docker](local-docker.md): Docker Engine,
     or Docker Desktop in Linux-containers mode; privileged containers; cgroup v2; about 2 GB of
     memory per machine; disk for each machine's `/var` volume; internet for the first image
     build; the address pool (a `/24` in `172.28.0.0/14`, machines on `.10–.199`, `.200–.254`
     for virtual IPs) and the fixed `127.0.0.1` ports. A test keeps the page and the code in
     step. Validation refuses an engine running Windows containers and warns on cgroup v1 and on
     less than 4096 MB of memory.
   - Restarts: Docker brings the machines back with their fixed address, ports and host key, and
     the platform now checks it instead of assuming it. Every minute a background task compares
     each Local Docker machine with its container, and **Check machines** (`provider.check`) does
     the same on demand for any provider that reports status. A start failure (such as a port
     taken while Docker was down), a changed address, a detached network, a moved SSH or API
     port, a missing container or an unreachable daemon is recorded on the machine and shown as
     "Needs attention" with the reason and the time of the check. A stopped machine is not a
     problem. Before, nothing compared machines with Docker after a restart.
   - Failures say why, with a code, and the operation can be retried once the cause is fixed:
     `disk_full`, `port_in_use`, `image_pull_failed` (the base image cannot be downloaded) and
     `image_build_failed`. A missing node image is built again.
   - Destroy removes the labelled container and its volume, and now also the network once nothing
     uses it, only if the platform created it. The operation's result and log list what was
     removed and anything left behind. Discovery lists inventory machines whose container is gone.

   Migration `0030` (`provider_checked_at`, `provider_problems` on machines), applied to the live
   database with Thomas's approval, and rolled out live (API, worker, beat for the new schedule,
   and UI) after an idle check. A Level 1 drill through the UI passed 35 checks on this Mac's
   Docker Desktop: a machine provisioned from the UI (building the node image), its container
   restarted with the same address, ports and host key, stopped and started, disconnected from its
   network (reported as needing attention, then cleared), and destroyed with its container, volume
   and network removed and reported. See the
   [Step 9 evidence](phase-3-acceptance-checklist.md#step-9-completion-evidence--december-18-2026).

10. **Make machine and provider operations recoverable**

    For every operation (inspect, address move, provision, power, network, destroy, discover,
    scan), check:
    - target exclusivity: one active mutating operation per machine or connection;
    - idempotent retry with the same identity;
    - cancellation that stops at safe points;
    - recovery after a worker crash, resuming or reporting an honest "unknown";
    - logs and outputs carry no secrets.

    Reuse the existing operation engine; do not add a second one.

    **Done when:** crash/retry/cancel tests exist for each operation type, using the
    existing fakes, and the UI shows interrupted and unknown outcomes clearly.

11. **Add automated acceptance coverage, then run an isolated live validation**

    Automated:
    - an acceptance map like Phase 2's, so that every criterion names its tests;
    - a route-wide authorization test with real principals for every Phase 3 route
      (machines, credentials, provider connections, discovery), checking that another
      project or organization gets 404 before any host or provider contact and that viewers
      are refused writes;
    - frontend unit tests for the infrastructure features;
    - a fixture browser runner for three roles (`scripts/check-phase3-*.py`), added to a
      combined runner.

    Live, in an owned and labelled scope with UID or ID-checked cleanup:
    - register worker1 through the new trust flow;
    - inspect it, check health, and move and restore its address where it is safe;
    - scan only 192.168.18.11 and 192.168.18.8;
    - provision, power and destroy a Local Docker machine;
    - check viewer denials.

    Proxmox and cloud are not part of this run; they are future development.

    Preflight and postflight must show that the existing machines, cluster and credentials
    are unchanged and that backup schedules are still paused.

    **Done when:** the map has no unmapped criteria; the backend, frontend and browser checks
    pass; and the live run passes with cleanup verified. Environmental gaps are recorded
    honestly.

12. **Close Phase 3 in documentation**

    Write `phase-3-closure.md`, like the Phase 1 and 2 closures. It should cover:
    - the requirement/evidence matrix;
    - the per-provider capability and qualification matrix (available, live-tested, or preview /
      future development);
    - trust and credential contracts;
    - limits;
    - usage;
    - the work that remains outside Phase 3.

    Reconcile README, architecture, loose ends, AGENTS, STATUS and the in-app Help (through
    `scripts/generate-help-guide.py`). Mark Phase 3 complete only when no required item is
    open. Proxmox and cloud are recorded as preview / future development, not as
    silently deferred. Production readiness gates stay separate.

    **Done when:** Phase 3 has a reviewable closure record with implemented behavior,
    evidence and remaining work unambiguous.

## Future development (not in this plan)

Moved out of the plan on December 14, 2026, at Thomas's direction: there is no Proxmox host or
cloud account to support this work now. The existing Proxmox, AWS, Azure and GCP code, simulator
tests and inventory pages stay as they are, labelled **preview**. Phase 3 does not qualify them,
and its closure records them as future development rather than a silently deferred requirement.
Take these up as their own plan when an environment exists.

### Proxmox VE preview: documented contract

Check the simulator against Proxmox's documented API for:
- clone, configure, resize, start and stop, delete and task status;
- guest-agent IP lookup;
- network change;
- CA and fingerprint TLS.

Cover these paths:
- a failed or long task, with a bounded wait and a clear state;
- a missing guest agent;
- an IP that never appears;
- storage or template errors;
- insufficient permissions on the token.

Confirm it never adopts, changes or deletes VMs without the ownership marker.

Document the required token privileges and the template preparation. Keep the label
**preview** until a real Proxmox environment is available for a live run.

**Done when:** simulator tests cover each path and the user guide states the contract
and limits. Live qualification needs a real Proxmox environment.

### Cloud foundations preview (AWS, Azure, GCP): documented contract

For AWS, Azure and GCP: validate a connection and list instances read-only.
- Lists are paginated, cover the chosen regions or locations, and mark partial results.
- Throttling and errors are explained without secrets.
- Least-privilege permissions are documented for each provider.

Inventory pages say "read-only" and how old the data is. Cloud VM provisioning, managed
Kubernetes and load balancers stay in Phase 5 and are not changed here, beyond shared
code that must keep their tests green.

**Done when:** recorded-response tests cover pagination, multiple regions, throttling and
permission errors for each provider. Live validation needs a real account with
read-only access.

## Decisions

Decided:

- **Host-key policy (December 14, 2026):** an expected fingerprint is **optional** at
  registration. When given, a mismatch is refused before any credential is used. When
  omitted, trust on first use continues, with the pinned fingerprint shown (Step 3).

- **Live scope on the lab (December 14, 2026):** the Step 11 live run may re-register and
  inspect **worker1** (192.168.18.8) only. Re-registration, inspection and any address move
  change only the platform's records; on the host itself the run only reads over SSH.
  Network discovery may scan **only 192.168.18.11 and 192.168.18.8**, port 22, with no
  credentials sent. No wider range is authorized, and tsnode1 is scanned but not
  re-registered.
  Step 1 preflight (December 15) found worker1 already registered in the Default organization
  as a `test-cluster` worker. The run therefore registers it in a disposable, owned
  **organization**, because machine names and addresses are unique per organization (also
  after Step 2). The run never changes the existing record. The positive address move
  runs only if a second address reaches worker1; otherwise only the refusal case is tested.

- **Project separation (December 15, 2026):** keep the current model (project-scoped with an
  entire-organization view); see the [checklist decisions](phase-3-acceptance-checklist.md#decisions).
- **Cross-project conflicts (December 15, 2026):** uniqueness per project for connection names
  (migration `0024`); machine names and addresses stay unique per organization with a clear 409.

No decisions are outstanding.

## Boundaries and checkpoints

- Steps 1–2 establish the contract and the shared workspace. Steps 3–8 fix one area at a
  time. Step 9 is the Local Docker provider. Step 10 is cross-cutting recovery. Step 11 is the
  evidence and Step 12 the closure.
- Every step keeps these rules:
  - preserve SSH host-key pinning and TLS verification;
  - provider ownership markers are never relaxed, so the platform never adopts or destroys
    unrelated resources;
  - destructive actions need type-to-confirm on both server and UI;
  - secrets never reach the browser, logs or command lines;
  - server-side authorization is checked before any host or provider contact.
- **Do not**, without explicit authorization:
  - touch the existing lab cluster's nodes beyond read-only SSH inspection;
  - reboot or power off hosts;
  - change firewall or network settings;
  - provision in a real cloud or Proxmox.
- Run tests only against the `kplatform_test` database, one pytest run at a time. Keep
  backup schedules paused. Commit or push only on instruction.
- Each completed step gets a "Completed <date>:" paragraph here and an evidence section in
  the checklist, as in Phase 2.

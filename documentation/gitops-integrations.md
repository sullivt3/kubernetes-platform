# GitOps rendering, push notifications and external controllers

The GitOps page has two delivery modes. Native applications fetch an immutable
Git commit and render plain manifests, a Helm chart, or a Kustomize overlay into
the existing encrypted review and sync flow. External controller registrations
observe and control an existing Argo CD Application or Flux Kustomization.
Each destination namespace has one mode: controller registration refuses native
applications and retained native resources of supported workload kinds; native
application creation refuses a controller reservation. Only an organization
administrator can register or mutate external controllers or configure webhooks.
Cluster/project membership and current permissions are checked on every request.

## Native rendering

Choose **Source renderer** when adding or editing a native GitOps application.
The directory selects plain manifests, a chart, or an overlay respectively.
For Helm, enter a release name and optional values file paths relative to the
chart directory, one per line. Values are read from the reviewed Git commit;
inline values and rendered manifest contents are never returned in review/history
responses. Rendered Secrets remain in encrypted review snapshots. This is manifest
delivery, not a Helm release: use the separate Helm page for Helm release history.

The API/worker host requires Git 2.46+, Helm **4.3.2**, and kubectl **1.37.2**
(containing Kustomize **5.8.1**). The backend Docker image installs checksum-pinned
binaries; source `scripts/dev-env.sh` for local tools. `backend/tools/install_kubectl.py`
supports Linux/macOS and amd64/arm64. Restart native API/worker processes after
updating code/tool paths.

Rendering uses a private temporary tree, an empty kubeconfig and isolated tool
homes without repository credentials, SSH capabilities or user plugins. Limits:
120 seconds shared with fetch, 1 MiB per Git blob, 16 MiB/1,000 tree entries,
4 MiB rendered output and 100 Kubernetes objects. Symlinks/submodules are refused.
Helm hooks/tests are excluded; chart dependencies must be vendored, have exact
versions and match Chart.lock. No dependency downloads run during rendering.
Kustomize accepts local overlays/bases within the pinned repository. Remote bases,
exec/container plugins, Helm inflation and custom schemas are refused; the tool's
root load restriction remains enabled. These tools do not execute repository code.
Rendered inventories pass the same namespace, ownership, dry-run, identity,
immutable review, pruning protection and automation checks as plain manifests.
Source edits pause automation and invalidate old reviews.

## Signed push webhooks

Open an application's **Push webhook** panel. Select GitHub, GitLab or generic,
enter a random secret of at least 32 characters and save. Configure the displayed
endpoint path on the provider, prefixed by the deployment's public HTTPS address.
The provider must reach the API or the frontend API proxy. Localhost cannot receive
internet pushes without an independently configured ingress/tunnel.

GitHub: choose push events and JSON; configure the same secret. The platform checks
`X-Hub-Signature-256` over exact raw bytes and `X-GitHub-Delivery`.
GitLab: configure push events, the same secret token, and HTTPS with certificate
verification; `X-Gitlab-Token` and `X-Gitlab-Event-UUID` are required.

Generic senders provide a JSON object with `ref: "refs/heads/main"` and
`repository: {"clone_url": "https://.../repository.git"}`; include a changed commit
identifier in each distinct push payload. Supply:

- `X-Kplatform-Delivery`: unique 1–128 character identifier (`A–Z`, `a–z`, digits, `_`, `-`).
- `X-Kplatform-Timestamp`: Unix seconds, at most five minutes from server time.
- `X-Kplatform-Signature`: `sha256=` followed by hex HMAC-SHA256 of
  `timestamp + "." + exact_raw_body`, keyed by the shared secret.

Provider delivery IDs and payload hashes are deduplicated for seven days, even
when automation is paused. A 1 MiB body limit applies. Secrets are encrypted,
write-only and rotatable; disabling the hook rejects deliveries. Valid pushes must
match the configured repository host/path and branch, and only advance an already
enabled, generation-approved reconciliation policy. They never approve a review,
enable automation or directly apply resources. The existing scheduler/worker checks
approval identity and scope again, records operations, and retries scheduling after
queue outages. Unknown event types, deleted branches and unrelated sources are ignored.

## Argo CD and Flux

Install/configure controllers through your normal infrastructure process first.
Installation is a separate infrastructure operation; registering in the platform
does not install, upgrade or uninstall controllers. Their repository credentials
and TLS/SSH trust remain in their existing controller installation. Platform Git
credentials are never copied to them. The management cluster credential
 authenticates Kubernetes API requests; no Argo server token is required.

Supported control APIs: Argo `argoproj.io/v1alpha1` Application/AppProject; Flux
`kustomize.toolkit.fluxcd.io/v1` Kustomization and
`source.toolkit.fluxcd.io/v1` GitRepository. Flux HelmRelease delivery and Argo
ApplicationSets/multi-source/plugin applications are outside this integration.
Registration requires existing objects. Create them declaratively through their
own installation using the restricted [Argo](examples/gitops/argocd.yaml) or
[Flux](examples/gitops/flux.yaml) examples, then **Discover Argo CD / Flux resources**
and register. These examples intentionally allow only ConfigMaps; add explicit
supported workload kinds/verbs to the project or local Role when needed.

Argo requires one Git repository, one exact in-cluster destination, a dedicated
AppProject, no cluster-resource grants, explicit supported namespace kinds and
`FailOnSharedResource=true`. The workload namespace must differ from the Application's
namespace. Force/replace/create-namespace options, remote chart sources, broad
projects and controller pruning are rejected. Flux requires the source, service
account, Kustomization and destination in one workload namespace, local Role grants
limited to supported workload kinds, and no cluster/other-namespace workload grants.
Default read-only Kubernetes discovery grants are allowed after inspection.
Remote kubeconfigs, decryption and controller pruning are rejected. Keep controller
runtime privileges and workload namespaces separate. The platform validates grants
at registration and each action; it cannot prevent an independent administrator
from subsequently reconfiguring the external installation.

Actions first perform a Kubernetes server dry-run of the control-resource patch,
then store an encrypted, author-bound review expiring after 15 minutes. Execution
requires typing the resource name. UID, specification, annotations and authority changes invalidate a review.
Status-only changes are allowed; a final resourceVersion test guards concurrent writes. A durable review marker makes repeated confirmation
idempotent, including recovery after Kubernetes accepts a patch before the database
result commits. The UI reports **accepted**, then polls actual controller status;
this dry-run does not preview every downstream workload change.

Argo supports hard refresh, automatic-sync suspension/resume, and explicit sync of
the immutable commit in its current source comparison. Suspend auto-sync before
reviewing an explicit sync; refresh first when the source changed. Flux supports
source refresh, reconcile, suspension and resume. Source refresh requires a dedicated
GitRepository; sources shared with another Kustomization, Helm consumer or included repository
must refresh through Flux source tooling. Flux reconcile requests the
controller's current artifact; it is ongoing delegated delivery, not the native
platform's frozen commit plan. Suspension stops future automatic work; requests
already executing may finish. Resume explicitly authorizes the existing source and
controller policy. Pruning stays disabled in this integration; native opt-in pruning
continues to have its existing resource protections.

Registration release is allowed only once the external Application/Kustomization
is absent. Delete it through its owning installation with the appropriate retention
policy first. The platform retains the namespace reservation while it exists,
never removes finalizers, and never deletes controller-owned workloads on release.
Removing/forgetting a registration cannot silently hand active resources to a second
reconciler. Controller uninstall and retained resource cleanup remain operator tasks.

Reference semantics: [Argo projects](https://argo-cd.readthedocs.io/en/stable/user-guide/projects/),
[Argo automated sync](https://argo-cd.readthedocs.io/en/stable/user-guide/auto_sync/),
[Flux Kustomization](https://fluxcd.io/flux/components/kustomize/kustomizations/).
Git write-back remains a separately deferred capability.

## Validation — 2026-11-30

- Final focused runs passed **68 GitOps integration/automation/rendering/schema
  checks** and **49 native GitOps/SSH regressions**. A separate overlapping
  **65-case shared custom-resource/integration/schema run** also passed.
- Real Helm/Kustomize execution covers values files, local overlays/bases, locked
  vendored dependency archives, tree/archive escapes, symlinks, remote/plugin
  refusal and bounded output. Webhook tests cover all three providers, source/ref
  matching, signatures, paused/replayed deliveries, key rotation, OIDC permissions
  and scheduled receipt expiry. Controller tests cover changed authority/spec/UID,
  status-only updates, expiry, namespace reservations, review-category separation,
  new source consumers and retained resources.
- Full Mypy passed for 185 backend files, with GitOps/routes untyped bodies also
  checked for 15 files. Ruff/format, frontend type/lint and all 29 frontend tests
  passed. Both production Docker builds passed; packaged GitOps source hashes
  matched the final checkout. Pinned tools ran successfully as the non-root
  Linux backend user.
- Actual Argo CD **3.6.3** and Flux **2.9.6** ran on disposable Kind Kubernetes
  **1.37.0**, using a local smart-HTTP Git fixture and a separate temporary database.
  Both passed initial delivery, drift repair, suspend/resume across new commits,
  source failure and release/retention checks. Testing found and fixed status-only
  review invalidation and compatibility with standard public discovery/trust-bundle
  grants. The temporary database, Git server and cluster were removed afterward.
- Real Keycloak/browser checks against the local platform and Fedora cluster
  passed Helm/Kustomize form persistence, write-only webhook configuration, valid
  paused and forged push requests through the frontend proxy, discovery and viewer
  restrictions. Controller review/confirmation UI was checked with browser-only
  fixtures; actual controller behavior was validated independently above.
  Temporary native application registrations were removed without applying workloads.
- Local migration `0019` is applied; API/worker/beat and the refreshed UI are running.
  Both Fedora nodes remain Ready and all 17 active pods are Ready. Controllers were
  not installed on Fedora. Private local value scans found no matches in changed
  files. Implementation was validated locally before publication.

This is bounded local integration evidence. It does not certify controller upgrades,
HA controller operation, every repository provider or production deployments.

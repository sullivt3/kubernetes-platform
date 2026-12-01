# Generated CRD conversion services

In **Configuration → Custom resources**, select a platform-installed CRD, reveal
its YAML, and open **Generated conversion service**. This complements the existing
[conversion configuration and storage migration](crd-operations.md). It does not
install third-party operators or infer application conversion semantics.

## Supported contract and sample

The supported generator uses exactly two declared CRD versions and an explicit,
complete, one-to-one mapping of scalar `spec` fields. Strings, integers, numbers,
and booleans are supported. Mapped type, nullable setting, enum, minimum/maximum,
string length bounds, default and requiredness must agree. Other schema portions
must be identical. Nested structures, arrays, CEL, regex/format transforms,
additional arbitrary properties, additional versions, dropping fields, splitting
or merging fields and incompatible defaults are refused. Use an application-owned
conversion server through the existing Service configuration for other semantics.

The repository includes [a two-version Message CRD](../infrastructure/conversion/sample-crd.yaml)
and [explicit mapping](../infrastructure/conversion/sample-mapping.json):

| v1alpha1 field | v1 field | Semantics |
|---|---|---|
| `spec.message` | `spec.text` | Same bounded nonempty string |
| `spec.count` | `spec.replicas` | Same integer 1–10, default 1 |

Install the sample through the existing definition review/typed confirmation.
Generate its converter with source `v1alpha1`, target `v1`, and mapping
`{"message":"text","count":"replicas"}`. Choose an active non-system namespace
and an unused Service name. Keep resource creation/readers paused until conversion
is separately configured; None conversion does not rename these differing fields.

Conversion preserves kind, metadata, status, object order and identities; only
`apiVersion` and mapped spec field names change. Unknown spec/root fields,
unsupported versions/kinds, wrong types, missing required fields and out-of-bound
values fail the entire batch with a static error. Optional absent spec/fields
remain absent. The converter does not invent defaults: Kubernetes applies the
identical declared schema defaults. Two-way conversion retains present values.
This follows the [Kubernetes ConversionReview contract](https://kubernetes.io/docs/tasks/extend-kubernetes/custom-resources/custom-resource-definition-versioning/).

## Review, source and deployment

Each lifecycle action needs organization/platform administrator and cluster write
permission, an expiring encrypted review, and typed full-CRD-name confirmation.
Current grants, definition ownership/UID/content and namespace UID are checked
again by the worker. Operators/viewers can read safe inventory/history but cannot
manage these services. Editing inputs invalidates the UI review.

The reviewed package consists of dependency-free Python source, a compiled
contract, immutable ConfigMap and serving TLS Secret, Deployment and ClusterIP
Service. **Reveal source and public CA** is audited and offers a downloadable JSON
source/contract bundle. It never returns a private key. Full manifests, mappings,
CA key and serving key remain encrypted in platform reviews; Kubernetes receives
only the serving certificate/key, not the signing key.

Review exposes source/contract SHA-256, certificate expiry, replica count and exact
runtime image. The bundled default is a digest-pinned official multi-architecture
`docker.io/library/python` image. Other input must use that official repository
with an explicit SHA-256 digest. Administrators review image trust/provenance; the
platform does not build/push an image, fetch code from a repository, or run a shell.
Source is mounted from the immutable reviewed ConfigMap. A changed source/image
requires its own review; source bundles return that review's frozen source.

Pods run as non-root UID/GID 65532, with read-only root filesystem, no capabilities,
no privilege escalation, RuntimeDefault seccomp, token automount disabled, bounded
CPU/memory and read-only source/TLS mounts. No Kubernetes RBAC is created and the
runtime makes no outbound requests. TLS 1.2+ serves `/convert` and readiness on
9443; the Service exposes 443. Parsing allows at most 1 MiB and 100 objects per
batch, rejects duplicate JSON keys/non-finite numbers and limits concurrent
handlers to eight with socket timeouts. Payloads and parser errors are not logged.
Larger Kubernetes conversion batches fail rather than being partially converted.

Strict server dry runs reject injected runtime behavior. Known Kubernetes defaults
are normalized; provisional dry-run Service IPs are left to actual allocation.
Accepted Service UID and behavior are bound, while only allocator-managed
clusterIP/clusterIPs are excluded from hashes. Other resource identities/content
and resource versions remain guarded. Recorded Deployment/Service and retained-asset
UIDs persist across later reviews; same-content replacements are refused. Installation never adopts name collisions.

## Enable conversion separately

Wait for **ServiceReady**, then reveal its public CA and use **Use Service and CA
in webhook form**. Open **Storage migration & conversion webhooks** and separately
review/confirm configuration. Deployment alone never patches CRD conversion or
changes its storage version. The existing configuration workflow waits for API
cache observation, probes served versions, and conditionally restores the previous
configuration on failure. With zero instances it reports no protocol proof.

Validate real reads and writes through both versions. For the sample, write
`message/count` through v1alpha1 and read `text/replicas` through v1; then create
through v1 and read through v1alpha1. Check UID, values, defaults and round trips.
Run a conversion probe with actual instances. Service readiness alone does not
prove conversion correctness or API-server TLS trust.

## Renewal, scaling, rollback and removal

- **Scale:** reviewed 1–3 replicas, default 2. Uses a zero-unavailable, positive-surge
  rolling strategy; spare capacity is required for rollout. One replica provides
  no redundancy. Topology/HA/provider certification remains separate.
- **Renew serving certificate:** creates a new 90-day certificate/immutable Secret
  with the same private CA and rolls the Deployment. Old assets are retained for
  rollback. Renewal is explicit, not an unattended scheduled action.
- **CA replacement:** the CA lasts one year. With fewer than 91 days remaining,
  serving renewal is refused. Install a parallel Service with a fresh CA, separately
  review/probe the CRD cutover, then remove the old unreferenced Service. This keeps
  the old server/trust available for the configuration workflow's rollback.
- **Rollback:** select an explicit previously accepted revision. It must bind the
  same definition, contract, namespace/Service and CA, retain unchanged runtime
  assets, and have a valid serving certificate. Restores its Deployment spec;
  does not roll back CRD configuration or storage.
- **Remove:** refuses any CRD reference, including references from other definitions.
  Inventories must be complete. Removal pins owned resource UIDs/content at review,
  rechecks references and uses UID/resourceVersion deletion preconditions. Retained
  revision assets are checked against encrypted approved review bindings. Finalizers
  are preserved. Pause external definition writers; references and Kubernetes
  deletions cannot be made atomic across resources.
- **Interrupted installs:** if no Deployment/Service exists, choose the interrupted
  install review in the remove form. Cleanup reviews only exact owned retained
  assets; a previously absent resource appearing later blocks execution.
- **After CRD removal:** open **Installed generated converters** and review orphaned
  converter removal. Original definition absence and all CRD references are checked
  again before deleting resources. A reappearing definition blocks cleanup.

Each write records intent durably. Retry adopts the exact accepted owned result;
known UID replacement/drift fails. An uncertain attempt whose exact result is
absent refuses another write and requires a fresh review/cleanup. Completed
resources remain on timeout/cancellation/failure; there is no automatic deletion
or forceful compensation. The original rollout wait timer survives retry. History
and Operations distinguish accepted deployment from separate CRD protocol proof.

No migration is added; database head remains **0021**. Deploy updated API, worker,
scheduler and frontend. Existing encrypted review/operation records are reused.
Native storage migration certification, physical etcd encoding inspection, API
version retirement and application-specific transforms remain separate operations.

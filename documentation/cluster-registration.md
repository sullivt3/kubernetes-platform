# Registering and reconnecting an existing cluster

Open **Kubernetes → Clusters → Import cluster**. Paste a self-contained kubeconfig
or choose **Load from file**. The limit is 512 KiB, measured as UTF-8 bytes.
Read the contexts, select a supported one, and enter a lowercase DNS-label name
(up to 63 characters). An optional description is limited to 1,000 characters.
File and paste inputs use the same inspection and server-side validation.
Editing the input discards its previous context selection; a delayed inspection
response cannot restore a selection for an earlier input.

The platform accepts verified HTTPS with embedded CA data and either an embedded
bearer token or embedded client certificate and private key. Only the selected
context, cluster and user are stored, encrypted. Public responses do not return
the kubeconfig. Use dedicated Kubernetes access with permissions appropriate to
the features you intend to use; registration does not grant additional access.
Bearer-token renewal is your responsibility.

Generic import refuses external authentication plugins (`exec` and
`auth-provider`), external credential/CA file paths, basic or anonymous access,
impersonation, `proxy-url`, HTTP and disabled TLS verification. Unsupported
contexts show a reason and cannot be selected. A self-contained export can be
prepared with `kubectl config view --raw --minify --flatten`; protect that output
because it contains credentials. Do not put it in source control or screenshots.

**Import and connect** creates a registration and a tracked `cluster.connect`
operation. Follow the operation to see connection and inventory verification.
Registration acceptance (HTTP 202) is not proof of a working connection: rejected
credentials, insufficient Kubernetes permissions, unavailable endpoints and TLS
errors can fail the operation. Correct the connection and use **Test connection**
to retry; a failed connection does not require importing again.
For an HTTP 401 failure, check the supplied credential and its expiration. For
HTTP 403, check the Kubernetes identity's RBAC permissions for the reported path.
Both currently use the `cluster_auth_failed` error code; the message includes the
HTTP status. A TLS verification failure requires correcting trust/name settings,
not disabling verification.

## Addresses and verified TLS

Under the import form's optional connection section, or the imported cluster's
**Settings**, supply an **API server override** when the stored address cannot be
reached by the platform. It must be an HTTPS address. Set **TLS server name** to
the name/IP covered by the server certificate when reaching it through a different
address. Verification against the embedded CA remains enabled. Saving connection
settings queues verification; **Test connection** retests the existing settings.
These actions change the platform connection, not node networking or certificates.

## Replacing stored access credentials

1. Open **Security → Credentials**. Imported credentials are normally named
   `cluster-<registration-name>-kubeconfig`.
2. Choose that kubeconfig credential's **Replace** action. Paste the new
   self-contained kubeconfig and type the credential name to confirm.
3. Choose **Replace secret**, then return to the cluster's **Settings → Test
   connection** and follow the operation.

The replacement dialog is write-only. For a credential linked to a cluster, the
server validates and minifies the replacement before saving it. Its selected
current context becomes the stored context. Invalid input leaves the old encrypted
value intact. Saving a structurally valid replacement does not prove that the
remote server accepts it. A rejected or expired token must be replaced with valid
access, then tested again.

Replacement preserves the registration ID, updates its stored endpoint/context,
and invalidates cached clients. Explicit address/TLS overrides remain in effect;
review them if the new kubeconfig targets another endpoint. Earlier health is
cleared and the UI requests connection verification. Periodic probing can also
refresh that state. A legacy shared credential updates every linked registration.
The API requires both credential-write and cluster-write permission for linked
credentials; viewer accounts cannot make these changes. The typed credential-name
confirmation is a browser safeguard; the existing credential API remains
`PUT /credentials/{id}/secret` with `{secret_value}`.

Connection changes, linked credential replacement and unregistering are blocked
while a cluster operation or Command Center session/cleanup is active. Wait for
completion. Administrator-reviewed same-cluster endpoint recovery is a separate
path for pending cleanup; see [connection recovery](command-center-connection-recovery.md).

## Duplicate registrations and unregistering

Names are unique within an organization; duplicate names return HTTP 409. The
same underlying cluster can be registered under different names. Each normal
import owns a separate stored credential and connection operation. These are
independent registrations, not automatically deduplicated views.

To forget an imported cluster, open **Settings → Unregister**, type its registration
name, and confirm. This removes the platform registration and its credential when
no other reference uses it. A legacy shared credential is retained while another
registration/provider/machine still references it. Unregistering does not delete
Kubernetes workloads, reset hosts, revoke the supplied remote identity or disrupt
another independent registration. Revoke remote access separately when appropriate.
Clusters created by the platform use the distinct **Delete** lifecycle instead.

## Validation scope

The Step 2 implementation is covered by registration, TLS/transport, API,
credential, session, connection-recovery and tenant/role regressions. The
[Phase 1 acceptance checklist](phase-1-acceptance-checklist.md) records the final
check results and bounded live evidence. Health freshness was subsequently
completed in Step 3; see [cluster health and freshness](cluster-health.md).
Inventory consistency was subsequently completed in [Step 4](cluster-inventory.md).
Broader dashboard/utilization and resource search remain subsequent Phase 1 steps.
These milestones do not establish production or HA readiness.

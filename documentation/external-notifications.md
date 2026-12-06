# External alert notifications

Administrators configure destinations under **Operations → Alerts → External notifications**. Operators and viewers cannot read destination configuration/history or send messages. A destination is bound to its organization, project, cluster and approving administrator.

## Configure and approve

1. Create an encrypted **Generic token** credential if authentication is required. SMTP credentials contain a JSON object with exactly `username` and `password`. Webhook credentials contain one bearer token. Keep actual values out of public metadata, issue reports and Git.
2. Add a destination. Email requires a single sender/recipient, SMTP host, port and either required STARTTLS or implicit TLS. Webhooks require HTTPS, without userinfo, query strings or fragments; the URL path is encrypted and is not returned by inventory.
3. Select warning/critical severity, alert sources, a sustain interval, resolved messages and the hourly attempt budget. Select **Enable ongoing delivery** only when you intend to authorize recurring messages. A paused destination still permits an explicitly confirmed test.
4. **Verify transport and review** resolves and reviews the destination addresses, verifies TLS/SMTP without sending a message, and freezes encrypted configuration and credentials for 15 minutes. Read the destination, pinned addresses and payload fields, then repeat its name to approve. Editing or re-enabling requires a fresh review; changes cancel queued deliveries.
5. Use **Send test**, then inspect delivery history and the receiver. A successful SMTP acknowledgement is transport acceptance, not proof that a public inbox displayed the message.

The worker rechecks the approver's current grants and cluster scope. Disabled users, revoked access, moved clusters, deleted/rotated credentials or narrowed network trust stop delivery. Credential rotation requires a fresh destination review. No management kubeconfig or source credential is sent to a receiver.

## Message and delivery contract

Payloads contain a schema version, unique delivery `event_id`, opaque episode `alert_id`, firing/resolved/test status, severity, source, fixed alert summary, cluster name and observation time. Resource names, evidence, annotations, guidance, logs and receiver replies are excluded. Resolved events share their firing episode's ID and require a successful, non-truncated observation of that source. Missing metrics or unavailable rules do not prove recovery. Repeated observations are deduplicated; escalation can produce a new event within an episode.

Supported sources are Kubernetes nodes/pods/deployments/events/API, verified API certificate expiry, Prometheus CPU/memory/disk/network/scrape targets and firing Prometheus rules. Rule names are used only for internal identity; annotation contents are not exported. Sustain checks default to 60 seconds, in addition to any Prometheus rule duration.

The `backups` source adds fixed summaries for failed/cancelled scheduled monitoring
backups, missing/stale recovery points on enabled schedules and authority requiring
reapproval. It uses database/repository observations, including during cluster API
outages, and exports no namespace/schedule identities or archive contents. Select
this source explicitly or use all sources. Destinations remain separately approved;
creating a backup schedule never enables a notification destination. See
[schedule behavior](observability-schedules.md).

The scheduler observes enabled destinations and dispatches due messages every 30 seconds. The durable database outbox has a 500-message limit per destination and at most 20 destinations per cluster. One destination lock serializes sending, pausing and configuration changes. Attempts are at least 30 seconds apart and constrained by a fixed one-hour attempt window. Transient, confirmed failures use exponential backoff, up to five attempts. Pending events expire after 24 hours. Terminal history is retained for 30 days and inventory shows the latest 100 deliveries.

A lost acknowledgement or interrupted send is **uncertain**, and is not silently resent. **Review retry** requires the destination name and acknowledges possible duplication. SMTP retries retain their Message-ID; webhook retries retain their Idempotency-Key. Receivers must implement idempotency if they need duplicate suppression. Exactly-once email delivery cannot be guaranteed. Deleting a destination removes its encrypted configuration and history; audit metadata remains.

## Outbound network trust

Public unicast addresses are permitted by default. Private destinations require deployment-owner approval through comma-separated `NOTIFICATION_ALLOWED_CIDRS`, applied consistently to the API and worker. Link-local metadata addresses, unspecified and multicast addresses remain refused. Review rejects mixed allowed/forbidden DNS answers. Delivery connects directly to reviewed numeric addresses while verifying TLS against the original hostname; it never follows redirects or environment proxies. DNS changes require another review. `NOTIFICATION_CA_FILE` can add a private CA to system trust; certificate verification is always enabled.

## Local SMTP capture

Start the optional service:

```sh
bash scripts/test-services.sh --profile notifications up -d mailpit
```

Mailpit listens only on loopback: SMTP `127.0.0.1:11025`, inbox `http://localhost:18025`. No relay is configured. Set `NOTIFICATION_ALLOWED_CIDRS=127.0.0.1/32` and `NOTIFICATION_ALLOW_TEST_SMTP=true` in the private development backend configuration and restart API/worker/scheduler. Choose **Local test SMTP**, port 11025, and no authentication. Plaintext test SMTP is limited to loopback in development/test; enabling it in staging/production prevents startup. Configure the requested recipient privately through the UI; the sample configuration intentionally contains no personal email address.

Mail captured here is not delivery to Gmail or another public mailbox. Real delivery requires an approved SMTP relay, appropriate sender identity and encrypted credentials.

## Verification

Automated coverage includes encrypted reviews, expiry and stale revisions, organization/project/role denial, credential rotation, source coverage, sustain/escalation, episode correlation, deduplication, retry budgets/backoff, interrupted delivery and network/TLS/redirect refusal. Live validation passed local SMTP capture, real firing/resolved alerts from an isolated Fedora CrashLoop fixture, retry after an SMTP outage, HTTPS bearer delivery with a lost acknowledgement and explicit idempotent retry, and administrator/viewer/operator browser authorization. Only the local SMTP sink was used; public mailbox delivery remains untested by choice.

"""Authenticated push notifications only advance an already approved reconciler."""

import hashlib
import hmac
import json
import re
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from app.core.errors import InvalidStateError, NotFoundError, PermissionDeniedError
from app.core.principal import Principal
from app.core.secrets import SealedSecret
from app.modules.auditing import service as audit
from app.modules.gitops import service as gs
from app.modules.gitops.models import GitOpsApplication, GitOpsWebhook, GitOpsWebhookReceipt
from app.modules.gitops.source import split_url
from app.modules.organizations.policy import require


class HookInput(BaseModel):
    provider: Literal["github", "gitlab", "generic"]
    secret: SecretStr | None = Field(default=None, min_length=32, max_length=256)
    enabled: bool = True


def public(row):
    return {"id": row.id, "provider": row.provider, "enabled": row.enabled, "path": f"/api/v1/gitops/hooks/{row.id}"}


def configure(service, principal, cluster_id, application_id, body):
    require(principal, "organization.manage")
    _, app = gs.application(service, principal, cluster_id, application_id)
    service.session.refresh(app, with_for_update=True)
    row = service.session.scalar(select(GitOpsWebhook).where(GitOpsWebhook.application_id == app.id))
    if row is None:
        if body.secret is None:
            raise InvalidStateError("Supply a random webhook secret of at least 32 characters")
        row = GitOpsWebhook(organization_id=app.organization_id, project_id=app.project_id, application_id=app.id)
        service.session.add(row)
    elif row.provider != body.provider and body.secret is None:
        raise InvalidStateError("Replace the secret when changing webhook providers")
    if body.secret:
        sealed = service.secret_store.seal(body.secret.get_secret_value().encode())
        row.key_id, row.ciphertext = sealed.key_id, sealed.ciphertext
    row.provider, row.enabled = body.provider, body.enabled
    service.session.flush()
    audit.record(
        service.session,
        principal=principal,
        action="gitops.webhook.configure",
        resource_type="gitops_application",
        resource_id=app.id,
        details={"provider": row.provider, "enabled": row.enabled},
    )
    service.session.commit()
    return public(row)


def identity(url):
    parsed, path = split_url(url)
    return (parsed.hostname or "").lower(), path.strip("/").removesuffix(".git")


def receive(session, store, hook_id, headers, raw):
    hook = session.get(GitOpsWebhook, hook_id)
    if hook is None or not hook.enabled:
        raise NotFoundError("Webhook not found")
    verified_ciphertext = hook.ciphertext
    secret = store.unseal(SealedSecret(hook.key_id, hook.ciphertext))
    digest = hmac.new(secret, raw, hashlib.sha256).hexdigest()
    if hook.provider == "github":
        authenticated = hmac.compare_digest(
            headers.get("x-hub-signature-256", "").encode(), ("sha256=" + digest).encode()
        )
        delivery, event = headers.get("x-github-delivery", ""), headers.get("x-github-event", "")
        push = event == "push"
    elif hook.provider == "gitlab":
        authenticated = hmac.compare_digest(headers.get("x-gitlab-token", "").encode(), secret)
        delivery, event = headers.get("x-gitlab-event-uuid", ""), headers.get("x-gitlab-event", "")
        push = event == "Push Hook"
    else:
        stamp = headers.get("x-kplatform-timestamp", "")
        if not re.fullmatch(r"[0-9]{10,11}", stamp) or abs(time.time() - int(stamp)) > 300:
            raise PermissionDeniedError("Invalid webhook authentication")
        signed = hmac.new(secret, stamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
        authenticated = hmac.compare_digest(
            headers.get("x-kplatform-signature", "").encode(), ("sha256=" + signed).encode()
        )
        delivery, event = headers.get("x-kplatform-delivery", ""), "push"
        push = True
    if not authenticated:
        raise PermissionDeniedError("Invalid webhook authentication")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", delivery):
        raise InvalidStateError("Supply a bounded provider delivery identifier")
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError()
    except (ValueError, UnicodeError, RecursionError):
        raise InvalidStateError("Webhook requires a JSON object") from None
    app = session.scalar(select(GitOpsApplication).where(GitOpsApplication.id == hook.application_id).with_for_update())
    if app is None:
        raise NotFoundError("Webhook application not found")
    session.refresh(hook, with_for_update=True)
    if not hook.enabled or hook.ciphertext != verified_ciphertext:
        raise PermissionDeniedError("Webhook authentication changed; retry with current credentials")
    now = datetime.now(UTC)
    session.execute(delete(GitOpsWebhookReceipt).where(GitOpsWebhookReceipt.created_at < now - timedelta(days=7)))
    result = session.execute(
        insert(GitOpsWebhookReceipt)
        .values(hook_id=hook.id, delivery_id=delivery, payload_hash=hashlib.sha256(raw).hexdigest(), created_at=now)
        .on_conflict_do_nothing()
        .returning(GitOpsWebhookReceipt.delivery_id)
    ).scalar()
    if result is None:
        session.commit()
        return {"status": "duplicate", "scheduled": False}
    repository = payload.get("repository") if hook.provider != "gitlab" else payload.get("project")
    urls = (
        [repository.get(k) for k in ("clone_url", "ssh_url", "git_http_url", "git_ssh_url", "http_url", "url")]
        if isinstance(repository, dict)
        else []
    )
    matched = any(isinstance(url, str) and identity(url) == identity(app.configuration["url"]) for url in urls)
    scheduled = bool(
        push
        and matched
        and payload.get("ref") == "refs/heads/" + app.configuration["branch"]
        and not payload.get("deleted")
        and app.automation.get("enabled")
        and app.automation.get("approved_generation") == app.generation
    )
    if scheduled:
        app.next_reconcile_at = now
    audit.record(
        session,
        principal=replace(Principal.system(app.organization_id, "gitops-webhook"), project_id=app.project_id),
        action="gitops.webhook.receive",
        resource_type="gitops_application",
        resource_id=app.id,
        details={"provider": hook.provider, "scheduled": scheduled},
    )
    session.commit()
    return {"status": "accepted" if scheduled else "ignored", "scheduled": scheduled}

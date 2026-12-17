"""Open connections to registered machines from workflow steps.

This is the only place where machine credentials are decrypted. Secrets are
registered for log redaction before any command runs.
"""

from __future__ import annotations

import shlex
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.secrets import SecretStore
from app.modules.auditing.models import AuditEvent, AuditOutcome
from app.modules.credentials.models import Credential, CredentialKind
from app.modules.credentials.service import CredentialService
from app.modules.infrastructure.host_access import (
    CommandOptions,
    CommandResult,
    HostAccessError,
    HostAuthenticationError,
    HostEndpoint,
    HostExecutor,
    HostKey,
    HostKeyMismatchError,
    HostUnreachableError,
    open_host,
)
from app.modules.infrastructure.models import ConnectivitySource, HostKeyTrust, Machine, MachineConnectivity
from app.modules.infrastructure.ssh import SshAuth
from app.orchestration.context import StepContext
from app.orchestration.models import Operation
from app.orchestration.workflow import RetryableStepError, StepFailedError


@dataclass(frozen=True)
class MachineTarget:
    machine_id: uuid.UUID
    name: str
    endpoint: HostEndpoint
    auth: SshAuth


def load_target(
    session: Session, secret_store: SecretStore, organization_id: uuid.UUID, machine_id: uuid.UUID
) -> MachineTarget:
    machine = session.get(Machine, machine_id)
    if machine is None or machine.organization_id != organization_id:
        raise StepFailedError(f"Machine {machine_id} no longer exists", code="machine_not_found")
    if not machine.ssh_host or machine.access_credential_id is None:
        raise StepFailedError(f"Machine '{machine.name}' has no SSH access configured", code="no_access")
    credential = session.get(Credential, machine.access_credential_id)
    if credential is None:
        raise StepFailedError(f"The credential for machine '{machine.name}' was deleted", code="no_access")
    secret = CredentialService(session, secret_store).reveal(organization_id, credential.id).decode()
    username = machine.ssh_username or credential.public_metadata.get("username") or "root"
    if credential.kind is CredentialKind.SSH_PRIVATE_KEY:
        auth = SshAuth(username=username, private_key=secret)
    elif credential.kind is CredentialKind.SSH_PASSWORD:
        auth = SshAuth(username=username, password=secret)
    else:
        raise StepFailedError(
            f"Credential '{credential.name}' is a {credential.kind.value}, not an SSH credential",
            code="wrong_credential_kind",
        )
    host_key = (
        HostKey(machine.host_key_type, machine.host_key_data, machine.host_key_fingerprint or "")
        if machine.host_key_type and machine.host_key_data
        else None
    )
    expected = machine.host_key_expected_fingerprint if host_key is None else None
    endpoint = HostEndpoint(machine.ssh_host, machine.ssh_port, username, host_key, expected)
    return MachineTarget(machine.id, machine.name, endpoint, auth)


def _audit_retrust(ctx: StepContext, session, machine: Machine, previous: str | None, new: str) -> None:
    """Audit the moment a changed key is actually pinned, as the user who requested it."""
    op = session.get(Operation, ctx.operation_id)
    session.add(
        AuditEvent(
            organization_id=machine.organization_id,
            actor_id=op.requested_by_id if op else None,
            actor_subject=op.requested_by_subject if op else "system",
            action="machine.host_key.retrusted",
            resource_type="machine",
            resource_id=str(machine.id),
            resource_name=machine.name,
            outcome=AuditOutcome.SUCCESS,
            details={"previous_fingerprint": previous, "new_fingerprint": new, "operation_id": str(ctx.operation_id)},
        )
    )


def connect(ctx: StepContext, machine_id: uuid.UUID, *, accept_fingerprint: str | None = None) -> HostExecutor:
    """Connect to a machine, enforcing its pinned host key.

    With no pinned key the first contact pins the presented key (trust on first use), or only
    the fingerprint given at registration. ``accept_fingerprint`` replaces a pinned key, but only
    with a key of exactly that fingerprint (an explicit, confirmed re-trust), so a retry can never
    trust anything else. A refused key is recorded as presented; no credential is sent to it.
    """
    with ctx.db() as session:
        target = load_target(session, ctx.secret_store, ctx.organization_id, machine_id)
    if target.auth.password:
        ctx.redact(target.auth.password)

    endpoint = target.endpoint
    if accept_fingerprint is not None:
        endpoint = HostEndpoint(endpoint.host, endpoint.port, endpoint.username, None, accept_fingerprint)
    try:
        executor = open_host(endpoint, target.auth)
    except HostKeyMismatchError as exc:
        now = datetime.now(UTC)
        with ctx.db() as session:
            machine = session.get(Machine, machine_id)
            if machine is not None:
                machine.host_key_presented_fingerprint = exc.observed.fingerprint
                machine.host_key_presented_at = now
                if machine.host_key_fingerprint:
                    machine.connectivity_status = MachineConnectivity.HOST_KEY_CHANGED
                    machine.connectivity_checked_at = now
                    machine.connectivity_source = ConnectivitySource.OPERATION
                    machine.connectivity_operation_id = ctx.operation_id
                    machine.connectivity_error = (
                        f"SSH host key changed: the server presented {exc.observed.fingerprint}"
                    )
        code = "host_key_unexpected" if endpoint.host_key is None else "host_key_mismatch"
        raise StepFailedError(str(exc), code=code) from exc
    except HostUnreachableError as exc:
        raise RetryableStepError(f"{target.name}: {exc}") from exc
    except HostAuthenticationError as exc:
        with ctx.db() as session:
            machine = session.get(Machine, machine_id)
            if machine is not None and machine.host_key_fingerprint:
                machine.connectivity_status = MachineConnectivity.AUTH_FAILED
                machine.connectivity_checked_at = datetime.now(UTC)
                machine.connectivity_source = ConnectivitySource.OPERATION
                machine.connectivity_operation_id = ctx.operation_id
                machine.connectivity_error = "SSH login was refused; check the saved credential and username"
        raise StepFailedError(f"{target.name}: {exc}", code="ssh_auth_failed") from exc
    except HostAccessError as exc:
        raise StepFailedError(f"{target.name}: {exc}", code="ssh_error") from exc

    observed = executor.observed_host_key
    if endpoint.host_key is not None:
        # The pinned key verified again: a previously presented different key is no longer current.
        with ctx.db() as session:
            machine = session.get(Machine, machine_id)
            if machine is not None and machine.host_key_presented_fingerprint is not None:
                machine.host_key_presented_fingerprint = None
                machine.host_key_presented_at = None
    if observed is not None and endpoint.host_key is None:
        with ctx.db() as session:
            machine = session.get(Machine, machine_id)
            assert machine is not None
            previous = machine.host_key_fingerprint
            if previous == observed.fingerprint and accept_fingerprint is None:
                pass  # concurrent first contact already pinned this key
            else:
                machine.host_key_type = observed.key_type
                machine.host_key_data = observed.data
                machine.host_key_fingerprint = observed.fingerprint
                machine.host_key_trusted_at = datetime.now(UTC)
                if accept_fingerprint is not None:
                    machine.host_key_trust = HostKeyTrust.RETRUSTED
                    if previous != observed.fingerprint:
                        _audit_retrust(ctx, session, machine, previous, observed.fingerprint)
                elif endpoint.expected_fingerprint is not None:
                    machine.host_key_trust = HostKeyTrust.VERIFIED
                else:
                    machine.host_key_trust = HostKeyTrust.FIRST_USE
                machine.host_key_expected_fingerprint = None
                machine.host_key_presented_fingerprint = None
                machine.host_key_presented_at = None
            trust = machine.host_key_trust
        how = (
            {
                HostKeyTrust.FIRST_USE: "Trusted on first use",
                HostKeyTrust.VERIFIED: "Verified against the expected fingerprint and trusted",
                HostKeyTrust.RETRUSTED: "Accepted the confirmed NEW",
            }.get(trust, "Recorded")
            if trust
            else "Recorded"
        )
        ctx.info(f"{target.name}: {how} SSH host key {observed.key_type} {observed.fingerprint}")
    return executor


def run_script(
    executor: HostExecutor,
    script: str,
    *,
    env: dict[str, str] | None = None,
    sudo: bool = True,
    timeout_seconds: float = 1800.0,
    on_output: Callable[[str], None] | None = None,
) -> CommandResult:
    """Run a bash script on the host. The script travels on stdin (never on a command line)."""
    header = "".join(f"export {key}={shlex.quote(value)}\n" for key, value in (env or {}).items())
    body = (header + script).replace("\r\n", "\n")
    try:
        return executor.run(
            "bash -s", CommandOptions(sudo=sudo, stdin=body, timeout_seconds=timeout_seconds), on_output
        )
    except HostUnreachableError as exc:
        raise RetryableStepError(str(exc)) from exc
    except HostAccessError as exc:
        raise StepFailedError(str(exc), code="ssh_error") from exc


def tail(result: CommandResult, lines: int = 12) -> str:
    text = "\n".join(filter(None, [result.stdout.strip(), result.stderr.strip()]))
    return "\n".join(text.splitlines()[-lines:])

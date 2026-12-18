"""Celery application: operation execution and periodic recovery.

Run a worker:     celery -A app.orchestration.celery_app worker --loglevel=INFO
                  (on Windows add --pool=solo; prefork is unsupported there)
Run scheduler:    celery -A app.orchestration.celery_app beat --loglevel=INFO
"""

from __future__ import annotations

import logging
import uuid

from celery import Celery
from celery.signals import setup_logging, worker_process_init

from app.core.config import get_settings
from app.core.logging import configure_logging

settings = get_settings()

celery_app = Celery("kplatform", broker=settings.redis_url)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    task_ignore_result=True,
    # Acknowledge only after the task finishes so a crashed worker's message is redelivered.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    task_default_queue="operations",
    beat_schedule={
        "recover-operations": {"task": "operations.recover", "schedule": 30.0},
        "probe-clusters": {"task": "clusters.probe", "schedule": 60.0},
        # A cycle that cannot start within one interval (worker busy) is dropped, not queued up.
        "probe-machines": {
            "task": "machines.probe",
            "schedule": float(settings.machine_probe_interval_seconds),
            "options": {"expires": float(settings.machine_probe_interval_seconds)},
        },
        # Local Docker machines against their containers (address, ports, start failures).
        "check-provider-machines": {
            "task": "machines.provider_check",
            "schedule": 60.0,
            "options": {"expires": 60.0},
        },
        "schedule-workflows": {"task": "workflows.schedule", "schedule": 30.0},
        "schedule-monitoring-backups": {"task": "observability.schedule", "schedule": 30.0},
        "reconcile-gitops": {"task": "gitops.reconcile", "schedule": 30.0},
        "cleanup-command-sessions": {"task": "command.sessions.reap", "schedule": 10.0},
        "external-notifications": {"task": "notifications.tick", "schedule": 30.0},
        "scan-remediation": {"task": "remediation.scan", "schedule": 60.0},
    },
    timezone="UTC",
)

logger = logging.getLogger(__name__)


@setup_logging.connect
def _configure_logging(**_: object) -> None:
    configure_logging(settings.log_level, settings.log_json)


@worker_process_init.connect
def _reset_connections(**_: object) -> None:
    # Never share DB connections across forked worker processes.
    from app.db.session import get_engine

    get_engine().dispose(close=False)


@celery_app.task(name="operations.execute")
def execute_operation(operation_id: str) -> str | None:
    from app.orchestration.runtime import build_executor

    status = build_executor().execute(uuid.UUID(operation_id))
    return status.value if status else None


@celery_app.task(name="operations.recover")
def recover() -> dict[str, list[str]]:
    from app.db.session import get_session_factory
    from app.orchestration.runtime import get_dispatcher, get_publisher, load_workflows
    from app.orchestration.service import recover_operations
    from app.orchestration.workflow import workflow_registry

    load_workflows()
    report = recover_operations(
        get_session_factory(),
        registry=workflow_registry,
        dispatcher=get_dispatcher(),
        publisher=get_publisher(),
        settings=get_settings(),
    )
    summary = report.as_dict()
    if any(summary.values()):
        logger.warning("Operation recovery: %s", summary)
    return summary


@celery_app.task(name="clusters.probe")
def probe_clusters() -> dict[str, int]:
    """Observe the health of every connected cluster and record it."""
    from app.core.secrets import get_secret_store
    from app.db.session import get_session_factory
    from app.modules.kubernetes.service import probe_clusters as run_probe
    from app.orchestration.runtime import load_workflows

    load_workflows()
    return run_probe(get_session_factory(), get_secret_store())


@celery_app.task(name="machines.probe")
def probe_machines() -> dict[str, int]:
    from app.core.secrets import get_secret_store
    from app.db.session import get_session_factory
    from app.modules.infrastructure.health import probe_machines as run_probe
    from app.orchestration.runtime import load_workflows

    load_workflows()
    return run_probe(get_session_factory(), get_secret_store())


@celery_app.task(name="machines.provider_check")
def check_provider_machines() -> dict:
    from app.core.secrets import get_secret_store
    from app.db.session import get_session_factory
    from app.modules.infrastructure.provider_check import check_local_connections
    from app.orchestration.runtime import load_workflows

    load_workflows()
    return check_local_connections(get_session_factory(), get_secret_store())


@celery_app.task(name="remediation.scan")
def scan_remediation() -> dict:
    from app.core.secrets import get_secret_store
    from app.db.session import get_session_factory
    from app.modules.kubernetes.remediation import scan_all
    from app.orchestration.runtime import load_workflows

    load_workflows()
    return scan_all(get_session_factory(), get_secret_store())


@celery_app.task(name="gitops.reconcile")
def reconcile_gitops() -> dict:
    from app.db.session import get_session_factory
    from app.modules.gitops.automation import tick
    from app.orchestration.runtime import load_workflows

    load_workflows()
    return tick(get_session_factory())


# `celery -A app.orchestration.celery_app` looks for `app` or `celery` attributes.
app = celery_app


@celery_app.task(name="command.sessions.cleanup")
def cleanup_command_session(session_id: str):
    from app.modules.command_center.sessions import cleanup

    return cleanup(uuid.UUID(session_id))


@celery_app.task(name="command.sessions.reap")
def reap_command_sessions():
    from app.modules.command_center.sessions import reap

    return reap()


@celery_app.task(name="workflows.schedule")
def schedule_workflows() -> dict:
    from app.db.session import get_session_factory
    from app.modules.custom_workflows.scheduling import tick
    from app.orchestration.runtime import load_workflows

    load_workflows()
    return tick(get_session_factory())


@celery_app.task(name="notifications.tick")
def deliver_notifications() -> dict:
    from app.core.secrets import get_secret_store
    from app.db.session import get_session_factory
    from app.modules.notifications.service import tick
    from app.orchestration.runtime import load_workflows

    load_workflows()
    return tick(get_session_factory(), get_secret_store())


@celery_app.task(name="observability.schedule")
def schedule_observability() -> dict:
    from app.db.session import get_session_factory
    from app.modules.observability.scheduling import tick
    from app.orchestration.runtime import load_workflows

    load_workflows()
    return tick(get_session_factory())

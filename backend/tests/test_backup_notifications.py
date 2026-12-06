"""Backup alert delivery stays independent of target API availability."""

import json

from sqlalchemy import select

from app.core.secrets import get_secret_store
from app.db.session import get_session_factory
from app.modules.notifications import service
from app.modules.notifications.models import NotificationDelivery
from app.modules.observability import scheduling
from tests.test_notifications import create, setup  # noqa: F401


def test_backup_failure_delivered_during_cluster_api_outage(setup, monkeypatch):
    dest = create(setup, sources=["backups"])

    def offline(*args):
        raise ConnectionError("private-api-error-secret")

    monkeypatch.setattr(service, "api_for", offline)
    monkeypatch.setattr(
        scheduling,
        "notification_report",
        lambda *_: {
            "coverage": {"backups": "ok"},
            "findings": [
                {
                    "source": "backups",
                    "namespace": "private-namespace",
                    "name": "private-schedule-id",
                    "title": "Scheduled monitoring backup failed",
                    "severity": "critical",
                }
            ],
        },
    )
    captured = []
    monkeypatch.setattr(service.transport, "deliver", lambda config, payload, key: captured.append(payload))
    report = service.tick(get_session_factory(), get_secret_store())
    assert report["checked"] == 1
    assert len(captured) == 1 and captured[0]["source"] == "backups"
    assert all(
        x not in json.dumps(captured) for x in ["private-namespace", "private-schedule-id", "private-api-error-secret"]
    )
    with get_session_factory()() as session:
        delivery = session.scalar(select(NotificationDelivery).where(NotificationDelivery.destination_id == dest.id))
        assert delivery.status == "sent"

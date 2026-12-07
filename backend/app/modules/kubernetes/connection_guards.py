"""Shared guards for changing credentials/connectivity or forgetting a cluster."""

import uuid

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError
from app.modules.command_center.session_models import require_closed_sessions
from app.orchestration.models import ACTIVE_STATUSES, Operation


def require_connection_idle(session: Session, cluster_id: uuid.UUID) -> None:
    require_closed_sessions(session, cluster_id)
    value = str(cluster_id)
    busy = session.scalar(
        select(Operation.id)
        .where(
            Operation.status.in_(ACTIVE_STATUSES),
            or_(
                Operation.params["cluster_id"].as_string() == value,
                (Operation.target_type == "cluster") & (Operation.target_id == value),
            ),
        )
        .limit(1)
    )
    if busy:
        raise ConflictError("An operation is in progress for this cluster; wait before changing its connection")

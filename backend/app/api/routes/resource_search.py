"""Metadata-only search for the subsequent global-search UI."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from pydantic import StringConstraints
from sqlalchemy.orm import Session

from app.api.auth import get_principal
from app.api.deps import get_db
from app.core.principal import Principal
from app.core.secrets import get_secret_store
from app.modules.resource_search.service import KINDS, Kind, Report, search

router = APIRouter(prefix="/search", tags=["resource search"])


@router.get("/resources", response_model=Report)
def resources(
    response: Response,
    q: Annotated[str, StringConstraints(strip_whitespace=True), Query(min_length=2, max_length=128)],
    cluster_id: uuid.UUID | None = None,
    kind: Annotated[list[Kind] | None, Query(max_length=7)] = None,
    namespace: Annotated[
        str | None, Query(min_length=1, max_length=63, pattern=r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    principal: Principal = Depends(get_principal),
    session: Session = Depends(get_db),
) -> Report:
    response.headers["Cache-Control"] = "no-store"
    return search(
        session,
        get_secret_store(),
        principal,
        query=q,
        cluster_id=cluster_id,
        kinds=list(dict.fromkeys(kind if kind is not None else KINDS)),
        namespace=namespace,
        limit=limit,
    )

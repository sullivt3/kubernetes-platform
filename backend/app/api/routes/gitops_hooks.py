"""Public ingress authenticated exclusively by the configured provider signature."""

import uuid

from fastapi import APIRouter, Request, Response
from starlette.concurrency import run_in_threadpool

from app.core.errors import InvalidStateError
from app.core.secrets import get_secret_store
from app.db.session import get_session_factory
from app.modules.gitops.webhooks import receive

router = APIRouter(prefix="/gitops/hooks", tags=["GitOps webhooks"])


@router.post("/{hook_id}", status_code=202)
async def ingress(hook_id: uuid.UUID, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 1024 * 1024:
            raise InvalidStateError("Webhook body exceeds 1 MiB")
        raw.extend(chunk)

    def process():
        with get_session_factory()() as session:
            return receive(session, get_secret_store(), hook_id, request.headers, bytes(raw))

    return await run_in_threadpool(process)

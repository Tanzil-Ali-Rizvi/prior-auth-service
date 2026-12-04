"""HTTP API.

POST /v1/prior-auth            FHIR Bundle in, decision out (201; 422 with a safe message if the bundle is unusable)
GET  /v1/prior-auth/{id}       a stored decision
GET  /v1/policies              the policies that require prior authorization
GET  /v1/audit                 the audit trail (no PHI)
GET  /health
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Query

from . import phi
from .fhir import FhirError, parse_bundle
from .models import Decision, Outcome
from .rules import decide, load_policies
from .store import AuditEvent, Store

log = logging.getLogger("priorauth")
phi.install(log)

fastapi_app = FastAPI(title="Prior Authorization Service", version="0.1.0")
store = Store()

# A caller-supplied X-Request-ID is echoed back only when it is 1-64 characters of
# A-Z a-z 0-9 . _ : -; anything else (control characters, log-injection text, ...)
# is replaced with a generated UUID so it cannot reach the logs.
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


def _resolve_request_id(raw: str | None) -> str:
    if raw is not None and _REQUEST_ID_RE.match(raw):
        return raw
    return str(uuid.uuid4())


class RequestIdMiddleware:
    """Plain ASGI middleware that attaches X-Request-ID to every response.

    It wraps the FastAPI instance so it runs outside Starlette's
    ServerErrorMiddleware, meaning even an unhandled-exception 500 carries the
    header. The FastAPI instance is kept for routes; the wrapped app is what the
    server serves.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope.get("headers", [])}
        request_id = _resolve_request_id(headers.get("x-request-id"))

        async def send_wrapper(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = list(message.get("headers", [])) + [
                    (b"x-request-id", request_id.encode("latin-1"))
                ]
            await send(message)

        await self.app(scope, receive, send_wrapper)


@fastapi_app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@fastapi_app.post("/v1/prior-auth", status_code=201)
def submit(bundle: dict[str, Any] = Body(...)) -> Decision:  # noqa: B008
    try:
        req = parse_bundle(bundle)
    except FhirError as e:
        log.info("rejected bundle: %s", e)
        raise HTTPException(status_code=422, detail=str(e)) from e
    if not req.request_id:
        raise HTTPException(status_code=422, detail="Claim.id is required")
    if store.exists(req.request_id):
        raise HTTPException(status_code=409, detail=f"request {req.request_id} was already submitted")
    decision = decide(req)
    store.save(decision)
    log.info("decision %s for %s: %s", decision.outcome.value, req.request_id, [r.code for r in decision.reasons])
    return decision


@fastapi_app.get("/v1/prior-auth")
def list_by_outcome(outcome: str = Query(...)) -> list[Decision]:
    try:
        o = Outcome(outcome)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"unknown outcome: {outcome}") from None
    return store.list_by_outcome(o)


@fastapi_app.get("/v1/prior-auth/{request_id}")
def get_decision(request_id: str) -> Decision:
    decision = store.get(request_id)
    if decision is None:
        raise HTTPException(status_code=404, detail="not found")
    return decision


@fastapi_app.get("/v1/policies")
def policies() -> list[dict[str, Any]]:
    return [{"id": p.id, "name": p.name, "codes": p.codes} for p in load_policies()]


@fastapi_app.get("/v1/audit")
def audit() -> list[AuditEvent]:
    return store.audit()


# The wrapped app is what the server serves (e.g. `uvicorn priorauth.api:app`);
# `fastapi_app` remains the FastAPI instance used for routes.
app = RequestIdMiddleware(fastapi_app)

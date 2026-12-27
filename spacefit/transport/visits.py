from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
from starlette.concurrency import run_in_threadpool

from spacefit.domain.calendar import Slots
from spacefit.domain.collaboration import Email
from spacefit.domain.model import Identifier
from spacefit.domain.search import Scope
from spacefit.domain.views import SessionInfo, Snapshot, Started
from spacefit.domain.visits import (
    Assignment,
    ChannelStatus,
    Contact,
    Decision,
    Lead,
    Outcome,
    Proof,
    Sale,
    SalesPage,
    SalesQuery,
    Submission,
)
from spacefit.domain.widget import Choice
from spacefit.service.identity import privileged
from spacefit.transport.context import Services, editable, read_bytes, session
from spacefit.transport.contract import signed_body


def sales(request: Request) -> Scope:
    return privileged(session(request), "admin", "sales")


Sales = Annotated[Scope, Depends(sales)]
Buyer = Annotated[Scope, Depends(editable)]
Key = Annotated[
    str, Header(alias="Idempotency-Key", min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9._-]+$")
]
Timestamp = Annotated[str, Header(alias="X-SpaceFit-Time")]
Signature = Annotated[str, Header(alias="X-SpaceFit-Signature")]


def visit_routes(s: Services) -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    leads = s.leads

    @router.get("/leads/status")
    def status(scope: Buyer) -> ChannelStatus:
        return leads.status(scope)

    @router.post("/leads/slots")
    def availability(
        scope: Buyer, user: Annotated[SessionInfo, Depends(session)], body: Choice
    ) -> Slots:
        s.accounts.throttle("slots/" + scope.actor, 60)
        return leads.slots(scope, user, body)

    @router.post("/contacts", status_code=202)
    def code(scope: Buyer, body: Email, request: Request) -> Started:
        s.accounts.throttle("address/" + body.email.casefold(), 3, 600)
        s.accounts.throttle("contact/" + scope.actor, 4, 600)
        s.accounts.throttle(
            "mail-ip/" + (request.client.host if request.client else "unknown"), 30, 600
        )
        return leads.send(scope, body.email)

    @router.post("/contacts/verify")
    def verify(scope: Buyer, body: Proof) -> Contact:
        return leads.verify(scope, body)

    @router.post("/leads", status_code=201)
    def submit(
        scope: Buyer, user: Annotated[SessionInfo, Depends(session)], body: Submission, key: Key
    ) -> Lead:
        s.accounts.throttle("visits/" + scope.actor, 15, 600)
        return leads.submit(scope, user, body, key)

    @router.get("/leads")
    def mine(scope: Buyer) -> tuple[Lead, ...]:
        return leads.repo.mine(scope)

    @router.delete("/leads/{identifier}/notifications")
    def silence(scope: Buyer, identifier: Identifier) -> Lead:
        return leads.repo.silence(scope, identifier)

    @router.post("/leads/{identifier}/cancel")
    def cancel(scope: Buyer, identifier: Identifier, expected: Annotated[int, Query(ge=1)]) -> Lead:
        return leads.repo.decide(
            scope, identifier, Decision(expected=expected, stage="cancelled", minutes=0), True
        )

    @router.get("/sales")
    def board(scope: Sales) -> tuple[Sale, ...]:
        return leads.repo.board(scope)

    @router.post("/sales/query")
    def list_visits(scope: Sales, filters: SalesQuery) -> SalesPage:
        s.accounts.throttle("sales/" + scope.actor, 120)
        return leads.repo.query(scope, filters)

    @router.put("/sales/{identifier}/assignment")
    def assign(scope: Sales, identifier: Identifier, body: Assignment) -> Sale:
        s.accounts.throttle("assign/" + scope.actor, 120)
        return leads.repo.assign(scope, identifier, body)

    @router.get("/sales/{identifier}/layout")
    def layout(scope: Sales, identifier: Identifier) -> Snapshot:
        return leads.repo.layout(scope, identifier)

    @router.put("/sales/{identifier}")
    def change(scope: Sales, identifier: Identifier, body: Decision) -> Lead:
        return leads.repo.decide(scope, identifier, body)

    @router.post("/sales/{identifier}/retry", status_code=202)
    def retry(scope: Sales, identifier: Identifier) -> Started:
        s.accounts.throttle("retry/" + scope.actor, 30)
        return Started(id=leads.repo.retry(scope, identifier))

    @router.post("/hooks/crm/{org}/{channel}", openapi_extra=signed_body(Outcome))
    async def outcome(
        request: Request,
        org: Identifier,
        channel: Identifier,
        timestamp: Timestamp,
        signature: Signature,
    ) -> Started:
        body = await read_bytes(request, 65536)
        event = leads.profiles.decode(Outcome, org, channel, body, timestamp, signature)
        return Started(id=await run_in_threadpool(leads.repo.record, org, channel, event))

    return router

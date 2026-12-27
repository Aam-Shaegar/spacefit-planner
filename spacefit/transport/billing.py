from typing import Annotated

from fastapi import APIRouter, Depends, Request
from starlette.concurrency import run_in_threadpool

from spacefit.domain.billing import (
    Availability,
    Balance,
    Billing,
    Offer,
    Order,
    PaymentEvent,
    Purchase,
    Quote,
    StatementInput,
)
from spacefit.domain.model import Identifier
from spacefit.domain.search import Scope, SearchQuery
from spacefit.domain.views import Started
from spacefit.service.errors import Forbidden
from spacefit.transport.catalog import Admin
from spacefit.transport.context import Services, editable, read_bytes, session
from spacefit.transport.contract import signed_body
from spacefit.transport.visits import Key, Signature, Timestamp


def account(request: Request) -> Scope:
    user = session(request)
    if not user.email or user.widget_complex:
        raise Forbidden("Для оплаты войдите по почте")
    return Scope(org=user.org, actor=user.actor, project="account")


Account = Annotated[Scope, Depends(account)]


def billing_routes(s: Services) -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    payments = s.payments

    @router.get("/balance")
    def balance(scope: Account) -> Balance:
        return payments.balance(scope)

    @router.post("/comparisons/quote")
    def quote(body: SearchQuery, scope: Annotated[Scope, Depends(editable)]) -> Quote:
        return payments.repo.quote(scope, body)

    @router.post("/orders", status_code=201)
    def create(body: Offer, key: Key, scope: Account) -> Purchase:
        s.accounts.throttle("buy/" + scope.actor, 15, 600)
        return payments.start(scope, body, key)

    @router.get("/orders/{identifier}")
    def order(identifier: Identifier, scope: Account) -> Order:
        return payments.repo.find(scope, identifier)

    @router.post("/orders/{identifier}/resume")
    def resume(identifier: Identifier, scope: Account) -> Purchase:
        s.accounts.throttle("resume/" + scope.actor, 15, 600)
        return payments.checkout(scope, payments.repo.find(scope, identifier))

    @router.post("/hooks/payment/{org}/{channel}", openapi_extra=signed_body(PaymentEvent))
    async def payment(
        request: Request,
        org: Identifier,
        channel: Identifier,
        timestamp: Timestamp,
        signature: Signature,
    ) -> Started:
        raw = await read_bytes(request, 65536)
        event = payments.profiles.decode(PaymentEvent, org, channel, raw, timestamp, signature)
        return Started(id=await run_in_threadpool(payments.repo.receive, org, channel, event))

    @router.put("/admin/complexes/{identifier}")
    def change_complex(identifier: Identifier, scope: Admin, body: Availability) -> Started:
        return Started(id=payments.repo.change_complex(scope, identifier, body))

    @router.get("/admin/billing")
    def overview(scope: Admin) -> Billing:
        return payments.repo.billing(scope)

    @router.post("/admin/billing", status_code=204)
    def statement(scope: Admin, body: StatementInput) -> None:
        payments.repo.record(scope, body)

    return router

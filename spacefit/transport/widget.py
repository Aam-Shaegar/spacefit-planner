from typing import Annotated

from fastapi import APIRouter, Depends, Request

from spacefit.domain.model import Identifier
from spacefit.domain.pilot import Analysis
from spacefit.domain.search import Unit
from spacefit.domain.views import SessionInfo, Started
from spacefit.domain.widget import (
    Campaign,
    Choice,
    TrialBoard,
    TrialCost,
    WidgetRequest,
    WidgetSession,
)
from spacefit.service.errors import Unavailable
from spacefit.service.identity import authorize
from spacefit.transport.catalog import Admin
from spacefit.transport.context import Services, session

User = Annotated[SessionInfo, Depends(session)]


def widget_routes(s: Services) -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    widgets = s.widgets

    @router.post("/widget", status_code=201)
    def enter(body: WidgetRequest, request: Request) -> WidgetSession:
        s.accounts.throttle("widget/" + (request.client.host if request.client else "unknown"), 120)
        entry = widgets.connect(body)
        request.state.org = entry.session.org
        return entry

    @router.get("/identity")
    def current(user: User) -> SessionInfo:
        return user

    @router.get("/widget/units")
    def listings(user: User) -> tuple[Unit, ...]:
        return widgets.ordinary(authorize(user, None), user)

    @router.post("/choices", status_code=204)
    def choose(body: Choice, user: User, request: Request) -> None:
        scope = authorize(user, request.headers.get("X-Project-Id"), write=True)
        s.accounts.throttle("choice/" + scope.actor, 120)
        widgets.repo.choose(scope, body, user)

    @router.get("/admin/trials")
    def dashboard(scope: Admin) -> TrialBoard:
        return widgets.repo.dashboard(scope)

    @router.get("/admin/trials/{identifier}/analysis")
    def analysis(identifier: Identifier, scope: Admin) -> Analysis:
        return widgets.repo.analysis(scope, identifier)

    @router.post("/admin/trials", status_code=201)
    def start(body: Campaign, scope: Admin) -> Started:
        state = s.leads.status(scope)
        if not state.enabled or not state.email_ready or state.internal:
            raise Unavailable(
                "До начала эксперимента подключите CRM и почту для подтверждения записи"
            )
        return Started(id=widgets.start(scope, body))

    @router.post("/admin/trials/{identifier}/stop", status_code=204)
    def stop(identifier: Identifier, scope: Admin) -> None:
        widgets.repo.stop(scope, identifier)

    @router.put("/admin/trials/{identifier}/costs", status_code=204)
    def costs(identifier: Identifier, body: TrialCost, scope: Admin) -> None:
        widgets.repo.costs(scope, identifier, body)

    return router

from fastapi import APIRouter, Request

from spacefit.domain.model import Identifier
from spacefit.domain.team import Claim, Confirm, Enrollment, Issued, NewMember, TeamList
from spacefit.transport.catalog import Admin
from spacefit.transport.context import Services
from spacefit.transport.workspace import User


def team_routes(s: Services) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    @router.get("/admin/staff-invites")
    def list_staff_invites(scope: Admin) -> TeamList:
        return s.team.listing(scope)

    @router.post("/admin/staff-invites", status_code=201)
    def create_staff_invite(body: NewMember, scope: Admin) -> Issued:
        s.accounts.throttle("invite/" + scope.org + "/" + scope.actor, 30)
        return s.team.issue(scope, body)

    @router.delete("/admin/staff-invites/{key}", status_code=204)
    def cancel_staff_invite(key: Identifier, scope: Admin) -> None:
        s.team.repo.cancel(scope, key)

    @router.post("/auth/register")
    def register_factor(body: Claim, user: User, request: Request) -> Enrollment:
        s.accounts.throttle("enroll/" + user.actor, 5, 300)
        return s.team.start(user, request.cookies[request.app.state.cookie], body.code)

    @router.post("/auth/register/confirm", status_code=204)
    def confirm_factor(body: Confirm, user: User, request: Request) -> None:
        s.accounts.throttle("confirm/" + user.actor, 5, 300)
        s.team.complete(user, request.cookies[request.app.state.cookie], body)

    return router

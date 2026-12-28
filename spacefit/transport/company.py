from typing import Annotated

from fastapi import APIRouter, Path, Response

from spacefit.domain.company import Appearance, ChangeSettings, Configuration, Setup
from spacefit.domain.launch import LaunchChange, LaunchStatus
from spacefit.domain.model import Identifier
from spacefit.domain.quality import Digest
from spacefit.transport.catalog import Admin
from spacefit.transport.context import Services
from spacefit.transport.contract import binary_response


def company_routes(s: Services) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    @router.get("/admin/launch")
    def launch(scope: Admin) -> LaunchStatus:
        return s.company.launch(scope)

    @router.put("/admin/launch")
    def change_launch(change: LaunchChange, scope: Admin) -> LaunchStatus:
        s.accounts.throttle("launch/" + scope.org + "/" + scope.actor, 30)
        return s.company.launch(scope, change)

    @router.get("/admin/setup")
    def setup(scope: Admin) -> Setup:
        return s.company.report(scope)

    @router.post("/admin/appearance")
    def preview(style: Appearance, scope: Admin) -> Appearance:
        s.accounts.throttle("appearance/" + scope.org + "/" + scope.actor, 30)
        return s.company.preview(style)

    @router.put("/admin/setup")
    def update_setup(change: ChangeSettings, scope: Admin) -> Setup:
        s.accounts.throttle("setup/" + scope.org + "/" + scope.actor, 30)
        return s.company.save(scope, change)

    @router.get("/admin/setup/{version}")
    def previous_setup(
        scope: Admin, version: Annotated[int, Path(ge=0, le=2**63 - 1)]
    ) -> Configuration:
        return s.company.repo.previous(scope, version)

    @router.get(
        "/brand/{org}/{digest}", response_class=Response, responses=binary_response("image/png")
    )
    def company_logo(org: Identifier, digest: Digest) -> Response:
        return Response(s.company.repo.logo(org, digest), media_type="image/png")

    return router

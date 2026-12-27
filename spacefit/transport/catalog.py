from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.concurrency import run_in_threadpool

from spacefit.domain.catalog import (
    AccessChange,
    Annotation,
    Applied,
    AssignmentChange,
    Board,
    ChangeSet,
    CsvInput,
    Example,
    Inventory,
    NewUnit,
    Organization,
    PlanDraft,
    Preview,
    Publication,
    Published,
    ReviewAction,
)
from spacefit.domain.model import Identifier, PlanRevision
from spacefit.domain.search import Scope
from spacefit.domain.views import Started
from spacefit.service.drawings import MAX_ZIP
from spacefit.service.errors import Unavailable
from spacefit.service.identity import privileged
from spacefit.transport.context import Services, catalog_scope, read_bytes, session
from spacefit.transport.contract import binary_response


def administration(request: Request) -> Scope:
    return privileged(session(request), "admin")


def annotator(request: Request) -> Scope:
    return privileged(session(request), "annotator")


Edit = Annotated[Scope, Depends(catalog_scope)]
Admin = Annotated[Scope, Depends(administration)]
Check = Annotated[Scope, Depends(annotator)]


def catalog_routes(s: Services) -> APIRouter:
    router = APIRouter(prefix="/api/v1/admin")
    catalog = s.catalog

    @router.get("")
    def board(scope: Edit) -> Board:
        return catalog.repo.board(scope)

    @router.post("/imports", status_code=201)
    def preview(body: CsvInput, scope: Edit) -> Preview:
        s.accounts.throttle("import/" + scope.actor, 20)
        return catalog.preview(scope, body.csv)

    @router.get("/imports/{identifier}")
    def details(identifier: Identifier, scope: Edit) -> Preview:
        return catalog.repo.report(scope, identifier)

    @router.post("/imports/{identifier}/confirm", status_code=202)
    def confirm(identifier: Identifier, scope: Edit) -> Started:
        return Started(id=catalog.repo.confirm(scope, identifier))

    @router.post(
        "/drawings",
        status_code=202,
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}},
            }
        },
    )
    async def drawings(request: Request, scope: Edit) -> Started:
        if not s.drawings:
            raise Unavailable("Не подключено хранилище")
        await run_in_threadpool(s.accounts.throttle, "archive/" + scope.actor, 5)
        data = await read_bytes(request, MAX_ZIP)
        return Started(id=await run_in_threadpool(s.drawings.start, scope, data))

    @router.post("/units", status_code=201)
    def create_unit(body: NewUnit, scope: Edit) -> Applied:
        s.accounts.throttle("changes/" + scope.actor, 60)
        return catalog.create_unit(scope, body)

    @router.post("/changes")
    def update(body: ChangeSet, scope: Edit) -> Applied:
        s.accounts.throttle("changes/" + scope.actor, 60)
        return catalog.apply(scope, list(enumerate(body.rows, 1)), previous_at=body.previous_at)

    @router.post("/inventory", status_code=202)
    def inventory(body: Inventory, scope: Edit) -> Started:
        return Started(id=catalog.repo.inventory(scope, body))

    @router.post("/inventory/{identifier}/start", status_code=204)
    def early(identifier: Identifier, scope: Edit) -> None:
        catalog.repo.accelerate(scope, identifier)

    @router.get("/plans/{identifier}")
    def plan(identifier: Identifier, scope: Edit) -> PlanRevision:
        return catalog.repo.plan(scope, identifier)

    @router.post("/plans", status_code=201)
    def draft(body: PlanDraft, scope: Edit) -> Started:
        return catalog.draft(scope, body)

    @router.post("/publications", status_code=201)
    def publish(body: Publication, scope: Edit) -> Published:
        return catalog.publish(scope, body)

    @router.put("/issues/{identifier}", status_code=204)
    def assign(identifier: Identifier, body: AssignmentChange, scope: Edit) -> None:
        catalog.repo.assign(scope, identifier, body.assignee, body.resolve)

    @router.put("/access")
    def access(body: AccessChange, scope: Admin) -> Started:
        return Started(id=catalog.repo.change_access(scope, body))

    @router.put("/organization", status_code=204)
    def organization(body: Organization, scope: Admin) -> None:
        s.accounts.throttle("setup/" + scope.org + "/" + scope.actor, 30)
        s.company.configure(scope, body)

    @router.get("/annotations")
    def examples(scope: Check) -> tuple[Annotation, ...]:
        return catalog.repo.annotations(scope)

    @router.get("/annotations/{project}/{plan_id}")
    def example(project: Identifier, plan_id: Identifier, scope: Check) -> Example:
        return catalog.repo.example(scope, project, plan_id)

    @router.get(
        "/annotations/{project}/{plan_id}/page",
        response_class=Response,
        responses=binary_response("image/png"),
    )
    def page(project: Identifier, plan_id: Identifier, scope: Check) -> Response:
        if not s.assets:
            raise Unavailable("Не подключено хранилище")
        source = catalog.repo.annotation_source(scope, project, plan_id)
        data = s.assets.annotation(scope.model_copy(update={"project": project}), source)
        return Response(data, media_type="image/png")

    @router.post("/annotations", status_code=204)
    def annotate(body: ReviewAction, scope: Check) -> None:
        catalog.repo.annotate(scope, body)

    return router


Key = Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer(scheme_name="StockFeed"))]


def stock_routes(s: Services) -> APIRouter:
    router = APIRouter(prefix="/api/v1/sync")

    @router.post("/changes")
    def changes(body: ChangeSet, key: Key) -> Applied:
        scope = s.catalog.for_feed(key.credentials, {row.source for row in body.rows})
        s.accounts.throttle("feed/" + scope.org + "/" + scope.actor, 120)
        return s.catalog.apply(scope, list(enumerate(body.rows, 1)), previous_at=body.previous_at)

    @router.post("/snapshots", status_code=202)
    def snapshots(body: Inventory, key: Key) -> Started:
        scope = s.catalog.for_feed(key.credentials, {body.source})
        s.accounts.throttle("snapshot/" + scope.org + "/" + scope.actor, 10)
        return Started(id=s.catalog.repo.inventory(scope, body))

    return router

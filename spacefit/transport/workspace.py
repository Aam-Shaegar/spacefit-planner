from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from starlette.concurrency import run_in_threadpool

from spacefit.domain.assets import Asset
from spacefit.domain.collaboration import (
    Factor,
    Invitation,
    JobInfo,
    LoginEmail,
    MagicToken,
    Note,
    PlanEdit,
    ProjectName,
    Shared,
    ShareRequest,
    Workspace,
)
from spacefit.domain.model import Identifier
from spacefit.domain.search import Scope
from spacefit.domain.views import SessionInfo, Snapshot, Started
from spacefit.service.assets import MAX_FILE
from spacefit.service.errors import Unavailable
from spacefit.transport.context import (
    Services,
    document,
    editable,
    editing,
    project,
    read_bytes,
    session,
)
from spacefit.transport.contract import binary_response

Read = Annotated[Scope, Depends(project)]
Write = Annotated[Scope, Depends(editable)]
User = Annotated[SessionInfo, Depends(session)]


def routes(s: Services) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    @router.post("/auth/email", status_code=202)
    def email(body: LoginEmail, user: User) -> dict[str, bool]:
        s.accounts.request(user, body.email, body.keep_draft)
        return {"sent": True}

    @router.post("/auth/verify")
    def verify(body: MagicToken, response: Response, request: Request) -> SessionInfo:
        token, info = s.accounts.verify(body.token)
        response.set_cookie(
            request.app.state.cookie,
            token,
            max_age=30 * 86400,
            httponly=True,
            secure=request.app.state.secure,
            samesite="lax",
        )
        return info.model_copy(update={"recognition_enabled": s.company.recognition})

    @router.post("/auth/factor", status_code=204)
    def factor(body: Factor, user: User, request: Request) -> None:
        s.accounts.elevate(user, request.cookies[request.app.state.cookie], body.code)

    @router.get("/workspace")
    def history(scope: Read) -> Workspace:
        return s.projects.repo.history(scope)

    @router.post("/projects", status_code=201)
    def create(body: ProjectName, user: User) -> Started:
        return s.projects.create(user, body.name)

    @router.delete("/project", status_code=202)
    def delete(scope: Write) -> Started:
        return Started(id=s.projects.repo.delete(scope))

    @router.post("/invitations", status_code=202)
    def invite(body: Invitation, user: User, scope: Write) -> dict[str, bool]:
        s.accounts.throttle("invite/" + user.actor, 10, 3600)
        s.projects.invite(user, scope, body)
        return {"sent": True}

    @router.post("/comments", status_code=201)
    def comment(body: Note, scope: Write) -> Started:
        return Started(id=s.projects.repo.comment(scope, body))

    @router.post("/plans", status_code=201)
    def save(body: PlanEdit, scope: Write) -> Started:
        return s.projects.append(scope, body)

    @router.post("/shares", status_code=201)
    def share(body: ShareRequest, scope: Write) -> Shared:
        return s.projects.share(scope, body)

    @router.delete("/shares/{identifier}", status_code=204)
    def revoke(identifier: Identifier, scope: Write) -> None:
        s.projects.repo.revoke_share(scope, identifier)

    @router.post("/shared")
    def shared(body: MagicToken) -> Snapshot:
        return s.projects.repo.shared(body.token)

    @router.post("/layouts/{identifier}/exports", status_code=202)
    def export(identifier: Identifier, scope: Read) -> Started:
        return s.projects.export(scope, identifier)

    @router.get("/jobs/{identifier}")
    def job(identifier: Identifier, scope: Annotated[Scope, Depends(document)]) -> JobInfo:
        return s.projects.repo.job(scope, identifier)

    @router.get(
        "/exports/{identifier}",
        response_class=Response,
        responses=binary_response("application/pdf"),
    )
    def download(identifier: Identifier, scope: Read) -> Response:
        data = s.projects.download(scope, identifier)
        return Response(
            data,
            media_type="application/pdf",
            headers={"Content-Disposition": "attachment; filename=layout.pdf"},
        )

    @router.post(
        "/assets",
        status_code=201,
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    mime: {"schema": {"type": "string", "format": "binary"}}
                    for mime in ["application/pdf", "image/png", "image/jpeg"]
                },
            }
        },
    )
    async def upload(request: Request, scope: Annotated[Scope, Depends(editing)]) -> Asset:
        if not s.assets:
            raise Unavailable("Хранилище недоступно")
        data = await read_bytes(request, MAX_FILE)
        return await run_in_threadpool(s.assets.ingest, scope, data)

    @router.get(
        "/assets/{identifier}/{page}",
        response_class=Response,
        responses=binary_response("image/png"),
    )
    def preview(
        identifier: Identifier,
        page: int,
        scope: Annotated[Scope, Depends(document)],
        thumb: bool = False,
    ) -> Response:
        if not s.assets:
            raise Unavailable("Хранилище недоступно")
        return Response(s.assets.preview(scope, identifier, page, thumb), media_type="image/png")

    return router

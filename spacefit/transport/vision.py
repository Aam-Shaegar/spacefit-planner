from typing import Annotated

from fastapi import APIRouter, Depends

from spacefit.domain.model import Identifier
from spacefit.domain.search import Extraction, Scope
from spacefit.domain.views import SessionInfo, Started
from spacefit.domain.vision import ExtractRequest, Measurements, Review, ScaleEstimate, Underlay
from spacefit.service.errors import Forbidden
from spacefit.transport.context import Services, document, editing, session

Read = Annotated[Scope, Depends(document)]
Write = Annotated[Scope, Depends(editing)]
User = Annotated[SessionInfo, Depends(session)]


def recognition_routes(services: Services) -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    vision = services.vision

    @router.post("/extractions", status_code=202)
    def recognize(body: ExtractRequest, scope: Write, user: User) -> Started:
        if user.widget_complex:
            raise Forbidden("Откройте личный проект")
        services.accounts.throttle("extract/" + scope.actor, 20)
        return vision.start(scope, body)

    @router.get("/extractions/{identifier}")
    def extraction(identifier: Identifier, scope: Read) -> Extraction:
        return vision.result(scope, identifier)

    @router.post("/extractions/{identifier}/scale")
    def scale(identifier: Identifier, body: Measurements, scope: Write) -> ScaleEstimate:
        return vision.estimate(scope, identifier, body)

    @router.post("/reviews", status_code=201)
    def review(body: Review, scope: Write, user: User) -> Started:
        return vision.review(scope, body, user.email is not None)

    @router.get("/plans/{identifier}/source")
    def source(identifier: Identifier, scope: Read) -> Underlay:
        return vision.repo.source(scope, identifier)

    @router.delete("/plans/{identifier}/training", status_code=204)
    def withdraw(identifier: Identifier, scope: Write) -> None:
        vision.repo.withdraw(scope, identifier)

    return router

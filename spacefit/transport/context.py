from dataclasses import dataclass

from fastapi import Request

from spacefit.domain.search import Scope
from spacefit.domain.views import SessionInfo
from spacefit.service.access import AccountService
from spacefit.service.assets import AssetService
from spacefit.service.identity import IdentityService, authorize
from spacefit.service.projects import ProjectService
from spacefit.service.search import SearchService
from spacefit.service.vision import VisionService


@dataclass(frozen=True)
class Services:
    identity: IdentityService
    searches: SearchService
    projects: ProjectService
    assets: AssetService | None
    accounts: AccountService
    vision: VisionService


def session(request: Request) -> SessionInfo:
    return request.app.state.services.identity.require(request.cookies.get("sf_session"))


def workspace(request: Request, write: bool = False) -> Scope:
    return authorize(session(request), request.headers.get("X-Project-Id"), write=write)


def project(request: Request) -> Scope:
    return workspace(request)


def editable(request: Request) -> Scope:
    return workspace(request, True)

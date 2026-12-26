from dataclasses import dataclass

from fastapi import Request

from spacefit.domain.search import Scope
from spacefit.domain.views import SessionInfo
from spacefit.service.access import AccountService
from spacefit.service.assets import AssetService
from spacefit.service.catalog import CatalogSync
from spacefit.service.drawings import DrawingImport
from spacefit.service.errors import BadInput
from spacefit.service.identity import IdentityService, authorize, privileged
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
    catalog: CatalogSync
    drawings: DrawingImport | None


def session(request: Request) -> SessionInfo:
    return request.app.state.services.identity.require(request.cookies.get("sf_session"))


def workspace(request: Request, write: bool = False) -> Scope:
    return authorize(session(request), request.headers.get("X-Project-Id"), write=write)


def project(request: Request) -> Scope:
    return workspace(request)


def editable(request: Request) -> Scope:
    return workspace(request, True)


def catalog_scope(request: Request) -> Scope:
    return privileged(session(request), "admin", "editor")


def document(request: Request) -> Scope:
    return (
        catalog_scope(request)
        if request.headers.get("X-Project-Id") == "catalog"
        else project(request)
    )


def editing(request: Request) -> Scope:
    return (
        catalog_scope(request)
        if request.headers.get("X-Project-Id") == "catalog"
        else editable(request)
    )


async def read_bytes(request: Request, limit: int) -> bytes:
    data = bytearray()
    async for part in request.stream():
        if len(data) + len(part) > limit:
            raise BadInput("file", f"Файл превышает {limit // 1024**2} МБ")
        data.extend(part)
    return bytes(data)

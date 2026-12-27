from dataclasses import dataclass

from fastapi import Request

from spacefit.domain.search import Scope
from spacefit.domain.views import SessionInfo
from spacefit.service.access import AccountService
from spacefit.service.assets import AssetService
from spacefit.service.billing import Payments
from spacefit.service.catalog import CatalogSync
from spacefit.service.company import CompanyService
from spacefit.service.drawings import DrawingImport
from spacefit.service.errors import BadInput, Forbidden, Unauthenticated
from spacefit.service.handoff import Permissions
from spacefit.service.identity import IdentityService, authorize, privileged
from spacefit.service.monitoring import Telemetry
from spacefit.service.operations import Operations
from spacefit.service.projects import ProjectService
from spacefit.service.search import SearchService
from spacefit.service.team import TeamService
from spacefit.service.vision import VisionService
from spacefit.service.visits import LeadService
from spacefit.service.widget import Widgets

WIDGET_ROUTES = frozenset(
    {
        "identity",
        "workspace",
        "searches",
        "layouts",
        "furniture",
        "choices",
        "contacts",
        "leads",
        "exports",
        "jobs",
        "widget",
    }
)


@dataclass(frozen=True)
class Services:
    company: CompanyService
    identity: IdentityService
    searches: SearchService
    projects: ProjectService
    assets: AssetService | None
    accounts: AccountService
    team: TeamService
    vision: VisionService
    catalog: CatalogSync
    drawings: DrawingImport | None
    widgets: Widgets
    leads: LeadService
    payments: Payments
    handoffs: Permissions
    operations: Operations
    telemetry: Telemetry


def session(request: Request) -> SessionInfo:
    header = request.headers.get("Authorization", "")
    widget = header.startswith("Widget ")
    token = header[7:] if widget else request.cookies.get(request.app.state.cookie)
    info = request.app.state.services.identity.require(token)
    request.state.org = info.org
    if bool(info.widget_complex) != widget:
        raise Unauthenticated("Неверная область сессии")
    if widget:
        route = request.url.path.removeprefix("/api/v1/").split("/")[0]
        if route not in WIDGET_ROUTES:
            raise Forbidden("Откройте полную версию сайта")
        if info.variant == "standard" and route in {
            "searches",
            "layouts",
            "furniture",
            "exports",
            "jobs",
        }:
            raise Forbidden("Выберите квартиру в каталоге")
    return info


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
            raise BadInput("file", f"Превышен допустимый размер данных ({limit // 1024} КиБ)")
        data.extend(part)
    return bytes(data)

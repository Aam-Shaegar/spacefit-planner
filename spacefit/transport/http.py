import asyncio
import logging
from collections.abc import Callable
from contextlib import asynccontextmanager
from time import perf_counter
from typing import Annotated

from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from spacefit.domain.model import FurnitureRevision, Identifier
from spacefit.domain.search import Scope, SearchQuery
from spacefit.domain.views import Progress, SessionInfo, Snapshot, Started
from spacefit.service.errors import (
    BadInput,
    Conflict,
    Forbidden,
    Missing,
    TooMany,
    Unauthenticated,
    Unavailable,
)
from spacefit.service.identity import authorize
from spacefit.service.notices import NoticeDelivery
from spacefit.transport.billing import billing_routes
from spacefit.transport.catalog import catalog_routes, stock_routes
from spacefit.transport.company import company_routes
from spacefit.transport.context import Services, editable, project, session
from spacefit.transport.contract import Failure, SpaceFitAPI
from spacefit.transport.operations import operations_routes
from spacefit.transport.team import team_routes
from spacefit.transport.vision import recognition_routes
from spacefit.transport.visits import visit_routes
from spacefit.transport.widget import widget_routes
from spacefit.transport.workspace import routes


def policy(ancestor: str = "'none'") -> str:
    return f"default-src 'self'; base-uri 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; frame-ancestors {ancestor}; object-src 'none'; form-action 'self'"


def create_app(
    services: Services,
    origin: str,
    ready: Callable[[], bool],
    *,
    cookie: str = "sf_session",
    notices: NoticeDelivery | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        closed = asyncio.Event()

        async def record():
            while not closed.is_set():
                try:
                    await asyncio.wait_for(closed.wait(), timeout=15)
                except TimeoutError:
                    await asyncio.to_thread(services.telemetry.flush)
            await asyncio.to_thread(services.telemetry.flush)

        async def deliver(dispatch: NoticeDelivery):
            while not closed.is_set():
                try:
                    if await asyncio.to_thread(dispatch.once):
                        continue
                except Exception as error:
                    logging.error("visit_notices=%s", type(error).__name__)
                try:
                    await asyncio.wait_for(closed.wait(), timeout=2)
                except TimeoutError:
                    continue

        tasks = [asyncio.create_task(record())]
        if notices:
            tasks.append(asyncio.create_task(deliver(notices)))
        try:
            yield
        finally:
            closed.set()
            await asyncio.gather(*tasks)

    app = SpaceFitAPI(
        responses={
            "default": {"model": Failure, "description": "Ошибка запроса или зависимого сервиса"}
        },
        title="SpaceFit",
        version="1.14.0",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.services = services
    app.state.cookie = cookie
    app.state.origin = origin
    app.state.secure = origin.startswith("https://")

    @app.middleware("http")
    async def policies(request: Request, call_next):
        if (
            request.method not in {"GET", "HEAD", "OPTIONS"}
            and request.headers.get("origin", origin) != origin
        ):
            return JSONResponse({"detail": "Запрос с чужого сайта отклонён"}, status_code=403)
        if request.headers.get("sec-fetch-site") == "cross-site" and request.method != "GET":
            return JSONResponse({"detail": "Недопустимый источник"}, status_code=403)
        start = perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
        finally:
            org = getattr(request.state, "org", None)
            route = getattr(request.scope.get("route"), "path", None)
            if org and route and route.startswith("/api/v1/"):
                services.telemetry.observe(
                    org, request.method + " " + route, status, 1000 * (perf_counter() - start)
                )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers.setdefault(
            "Content-Security-Policy",
            policy(),
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError):
        problems = [
            {"field": ".".join(str(item) for item in err["loc"]), "code": err["type"]}
            for err in exc.errors()
        ]
        return JSONResponse(
            {"detail": "Проверьте значения полей", "errors": problems}, status_code=422
        )

    async def rejected(request: Request, exc: Exception):
        data: dict = {"detail": str(exc)}
        if isinstance(exc, Conflict):
            data["current"] = exc.current
        if isinstance(exc, BadInput):
            data["errors"] = [{"field": exc.field}]
        return JSONResponse(data, status_code=errors[type(exc)])

    errors = {
        BadInput: 422,
        TooMany: 429,
        Conflict: 409,
        Forbidden: 403,
        Missing: 404,
        Unauthenticated: 401,
        Unavailable: 503,
    }
    for fault in errors:
        app.add_exception_handler(fault, rejected)

    @app.get("/health/live")
    def live() -> dict[str, bool]:
        return {"live": True}

    @app.get("/health/ready")
    def readiness() -> dict[str, bool]:
        if not ready():
            raise Unavailable("База ещё не готова")
        return {"ready": True}

    @app.post("/api/v1/session")
    def start_session(
        request: Request, response: Response, organization: Identifier | None = None
    ) -> SessionInfo:
        services.accounts.throttle(
            "guest/" + (request.client.host if request.client else "unknown"), 120
        )
        current = request.cookies.get(cookie)
        legacy = (
            request.cookies.get("sf_session")
            if cookie != "sf_session" and not app.state.secure and not current
            else None
        )
        token, info = services.identity.open(current or legacy, organization)
        if legacy and token == legacy:
            response.delete_cookie("sf_session", httponly=True, samesite="lax")
        request.state.org = info.org
        response.set_cookie(
            cookie,
            token,
            max_age=30 * 86400 if info.email else 86400,
            httponly=True,
            secure=app.state.secure,
            samesite="lax",
        )
        return info.model_copy(update={"recognition_enabled": services.company.recognition})

    @app.delete("/api/v1/session", status_code=204)
    def end_session(request: Request, response: Response) -> None:
        services.identity.sign_out(request.cookies.get(cookie))
        response.delete_cookie(cookie, secure=app.state.secure, httponly=True, samesite="lax")

    @app.post("/api/v1/furniture", status_code=201)
    def furniture(body: FurnitureRevision, scope: Annotated[Scope, Depends(editable)]) -> Started:
        return services.searches.save(scope, body)

    @app.post("/api/v1/searches", status_code=202)
    def search(
        body: SearchQuery,
        request: Request,
        key: Annotated[
            str,
            Header(
                alias="Idempotency-Key", min_length=1, max_length=100, pattern="^[a-zA-Z0-9._-]+$"
            ),
        ],
        info: Annotated[SessionInfo, Depends(session)],
    ) -> Started:
        scope = authorize(info, request.headers.get("X-Project-Id"), write=True)
        services.accounts.throttle("search/" + info.actor, 60)
        return services.searches.start(
            scope, body, key, info.widget_complex, request.headers.get("X-Comparison-Id")
        )

    @app.get("/api/v1/searches/{identifier}")
    def progress(identifier: Identifier, scope: Annotated[Scope, Depends(project)]) -> Progress:
        return services.searches.progress(scope, identifier)

    @app.get("/api/v1/layouts/{identifier}")
    def layout(identifier: Identifier, scope: Annotated[Scope, Depends(project)]) -> Snapshot:
        return services.searches.layout(scope, identifier)

    app.include_router(routes(services))
    app.include_router(company_routes(services))
    app.include_router(team_routes(services))
    app.include_router(operations_routes(services))
    app.include_router(widget_routes(services))
    app.include_router(visit_routes(services))
    app.include_router(billing_routes(services))
    app.include_router(catalog_routes(services))
    app.include_router(stock_routes(services))
    app.include_router(recognition_routes(services))
    return app

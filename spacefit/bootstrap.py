import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from psycopg import OperationalError
from psycopg_pool import PoolTimeout
from pydantic import TypeAdapter

from spacefit.adapters.inspector import ProcessInspector
from spacefit.adapters.mail import SmtpMail, TotpVerifier
from spacefit.adapters.partners import PaymentClient
from spacefit.adapters.preview import PreviewMail
from spacefit.adapters.recognition import HttpExtractor
from spacefit.adapters.s3 import S3Store
from spacefit.config import Settings
from spacefit.domain.catalog import Feed
from spacefit.domain.model import Identifier
from spacefit.domain.operations import Runtime
from spacefit.geometry.solver import CpSatSolver
from spacefit.geometry.validator import PolygonValidator
from spacefit.repository.accounts import PgAccounts
from spacefit.repository.assets import PgAssets
from spacefit.repository.billing import PgBilling
from spacefit.repository.catalog import PgCatalog
from spacefit.repository.collaboration import PgCollaboration
from spacefit.repository.company import PgCompanies
from spacefit.repository.db import Database
from spacefit.repository.drawings import PgDrawings
from spacefit.repository.handoff import PgHandoffs
from spacefit.repository.identity import PgIdentity
from spacefit.repository.leads import PgLeads
from spacefit.repository.management import PgManagement
from spacefit.repository.monitoring import PgMonitoring
from spacefit.repository.notices import PgNotices
from spacefit.repository.operations import PgOperations
from spacefit.repository.plans import PgPlanRepository
from spacefit.repository.search import PgSearchRepository
from spacefit.repository.team import PgTeam
from spacefit.repository.vision import PgVision
from spacefit.repository.widget import PgWidgets
from spacefit.service.access import AccountService
from spacefit.service.assets import AssetService
from spacefit.service.billing import Payments
from spacefit.service.catalog import CatalogSync
from spacefit.service.company import CompanyService
from spacefit.service.drawings import DrawingImport
from spacefit.service.errors import Forbidden
from spacefit.service.identity import IdentityService
from spacefit.service.monitoring import Telemetry
from spacefit.service.notices import NoticeDelivery
from spacefit.service.operations import Operations
from spacefit.service.partners import Profiles
from spacefit.service.placement import PlacementService
from spacefit.service.projects import ProjectService
from spacefit.service.search import SearchService, SearchWorker
from spacefit.service.team import TeamService
from spacefit.service.vision import VisionService, VisionWorker
from spacefit.service.visits import LeadService
from spacefit.service.widget import Widgets
from spacefit.transport.context import Services
from spacefit.transport.http import create_app, policy


def object_store(settings: Settings) -> S3Store | None:
    env = os.environ
    endpoint = env.get("SPACEFIT_S3_ENDPOINT")
    if not endpoint and settings.environment == "development":
        return None
    if not endpoint or (
        settings.environment != "development" and not endpoint.startswith("https://")
    ):
        raise ValueError("Нужен закрытый S3 через HTTPS")
    return S3Store(
        endpoint,
        env["SPACEFIT_S3_BUCKET"],
        env["SPACEFIT_S3_ACCESS"],
        env["SPACEFIT_S3_SECRET"],
        env.get("SPACEFIT_S3_REGION", "us-east-1"),
    )


def mail_service(settings: Settings) -> SmtpMail | PreviewMail:
    env = os.environ
    if env.get("SPACEFIT_PREVIEW_MAIL") == "1":
        return PreviewMail(settings)
    return SmtpMail(
        env.get("SPACEFIT_SMTP_HOST", ""),
        int(env.get("SPACEFIT_SMTP_PORT", 587)),
        env.get("SPACEFIT_SMTP_FROM", "spacefit@example.invalid"),
        env.get("SPACEFIT_SMTP_USER", ""),
        env.get("SPACEFIT_SMTP_PASSWORD", ""),
        settings.environment != "development" or env.get("SPACEFIT_SMTP_TLS", "1") == "1",
    )


def lead_service(db: Database, settings: Settings, mail: SmtpMail | PreviewMail) -> LeadService:
    return LeadService(
        PgLeads(db),
        Profiles(os.getenv("SPACEFIT_CRM_PROFILES", "[]"), settings.environment == "development"),
        os.getenv("SPACEFIT_CONTACT_KEY", ""),
        mail,
        bool(mail.host),
    )


def application(db: Database, settings: Settings) -> FastAPI:
    store = object_store(settings)
    env = os.environ
    mail = mail_service(settings)
    factor = TotpVerifier(
        json.loads(env.get("SPACEFIT_TOTP_KEYS", "{}")), env.get("SPACEFIT_ENROLLMENT_KEY", "")
    )
    runtime = Runtime(
        baseline=env.get("SPACEFIT_ML_VERSION") if env.get("SPACEFIT_ML_URL") else None,
        candidate=env.get("SPACEFIT_ML_CANDIDATE_VERSION")
        if env.get("SPACEFIT_ML_CANDIDATE_URL")
        else None,
        artifact=env.get("SPACEFIT_ML_CANDIDATE_SHA256") or None,
        development=settings.environment == "development",
    )
    leads = lead_service(db, settings, mail)
    payment_profiles = Profiles(
        env.get("SPACEFIT_PAYMENT_PROFILES", "[]"),
        settings.environment == "development",
        payment=True,
    )
    services = Services(
        company=CompanyService(
            PgCompanies(db),
            ProcessInspector(),
            leads.profiles,
            payment_profiles,
            storage=store is not None,
            email=bool(mail.host),
            inbox_ready=leads.inbox_ready,
            recognition=bool(runtime.baseline),
            environment=settings.environment,
            origin=settings.origin,
        ),
        handoffs=PgHandoffs(db),
        operations=Operations(PgOperations(db), runtime),
        telemetry=Telemetry(PgMonitoring(db)),
        payments=Payments(
            PgBilling(db),
            payment_profiles,
            PaymentClient(),
            settings.origin,
        ),
        widgets=Widgets(PgWidgets(db)),
        leads=leads,
        catalog=CatalogSync(
            PgManagement(db),
            PgPlanRepository(db),
            TypeAdapter(tuple[Feed, ...]).validate_json(env.get("SPACEFIT_STOCK_FEEDS", "[]")),
        ),
        drawings=DrawingImport(PgDrawings(db), store, ProcessInspector()) if store else None,
        vision=VisionService(
            PgVision(db),
            PgAssets(db),
            store,
            PgPlanRepository(db),
            runtime.baseline or "",
            runtime.candidate,
            runtime.artifact,
        ),
        team=TeamService(PgTeam(db), factor, bool(mail.host)),
        accounts=AccountService(PgAccounts(db), mail, factor, settings.origin),
        projects=ProjectService(
            PgCollaboration(db), PgPlanRepository(db), settings.origin, mail, store
        ),
        assets=AssetService(PgAssets(db), store, ProcessInspector()) if store else None,
        identity=IdentityService(PgIdentity(db), settings.tenant),
        searches=SearchService(PgSearchRepository(db), PgPlanRepository(db)),
    )

    def ready() -> bool:
        try:
            with db.transaction() as conn:
                return bool(
                    conn.execute(
                        "SELECT id FROM organizations WHERE id=%s AND enabled", (settings.tenant,)
                    ).fetchone()
                )
        except (OperationalError, PoolTimeout):
            return False

    cookie = "sf_session"
    if settings.environment == "development":
        cookie += "_" + str(urlsplit(settings.origin).port or 80)
    notices = NoticeDelivery(PgNotices(db), mail) if mail.host else None
    app = create_app(services, settings.origin, ready, cookie=cookie, notices=notices)
    directory = Path(env.get("SPACEFIT_WEB", "web/dist"))
    if (directory / "index.html").is_file():

        @app.get("/", include_in_schema=False)
        def homepage() -> FileResponse:
            return FileResponse(directory / "index.html", headers={"Cache-Control": "no-cache"})

        @app.get("/embed/{org}/{complex_id}", include_in_schema=False)
        def widget(org: Identifier, complex_id: Identifier, parent: str) -> HTMLResponse:
            if parent == settings.origin:
                raise Forbidden("Выберите отдельный сайт партнёра")
            mode = services.widgets.pilot_mode(org, complex_id, parent)
            marker = f'<meta name="spacefit-pilot" content="{mode}">'
            page = (directory / "index.html").read_text(encoding="utf-8")
            return HTMLResponse(
                page.replace("</head>", marker + "</head>", 1),
                headers={"Cache-Control": "no-store", "Content-Security-Policy": policy(parent)},
            )

        app.mount("/", StaticFiles(directory=directory), name="web")
    return app


def vision_worker(db: Database, settings: Settings, store: S3Store) -> VisionWorker:
    clients = []
    for prefix in ("SPACEFIT_ML", "SPACEFIT_ML_CANDIDATE"):
        if address := os.getenv(prefix + "_URL"):
            clients.append(
                HttpExtractor(
                    address,
                    os.environ["SPACEFIT_ML_KEY"],
                    os.environ[prefix + "_VERSION"],
                    settings.environment == "development",
                    os.getenv(prefix + "_SHA256"),
                )
            )
    return VisionWorker(PgVision(db), PgAssets(db), store, tuple(clients))


def search_worker(db: Database) -> SearchWorker:
    return SearchWorker(
        PgSearchRepository(db),
        PgPlanRepository(db),
        PgCatalog(db),
        PlacementService(CpSatSolver(), PolygonValidator()),
    )

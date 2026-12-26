from fastapi import FastAPI
from psycopg import OperationalError
from psycopg_pool import PoolTimeout

from spacefit.config import Settings
from spacefit.geometry.solver import CpSatSolver
from spacefit.geometry.validator import PolygonValidator
from spacefit.repository.catalog import PgCatalog
from spacefit.repository.db import Database
from spacefit.repository.identity import PgIdentity
from spacefit.repository.plans import PgPlanRepository
from spacefit.repository.search import PgSearchRepository
from spacefit.service.identity import IdentityService
from spacefit.service.placement import PlacementService
from spacefit.service.search import SearchService, SearchWorker
from spacefit.transport.context import Services
from spacefit.transport.http import create_app


def application(db: Database, settings: Settings) -> FastAPI:
    services = Services(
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

    return create_app(services, settings.origin, ready)


def search_worker(db: Database) -> SearchWorker:
    return SearchWorker(
        PgSearchRepository(db),
        PgPlanRepository(db),
        PgCatalog(db),
        PlacementService(CpSatSolver(), PolygonValidator()),
    )

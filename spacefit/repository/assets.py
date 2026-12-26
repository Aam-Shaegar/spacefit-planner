from psycopg.types.json import Jsonb

from spacefit.domain.assets import Asset
from spacefit.domain.search import Scope
from spacefit.repository.db import Database, access, audit
from spacefit.service.errors import BadInput, Missing


class PgAssets:
    def __init__(self, db: Database):
        self.db = db

    def allow_upload(self, scope: Scope) -> None:
        with self.db.transaction() as conn:
            access(conn, scope, True)

    def register(self, scope: Scope, asset: Asset) -> None:
        with self.db.transaction() as conn:
            access(conn, scope, True, lock=True)
            usage = conn.execute(
                "SELECT coalesce(sum(bytes),0) AS size FROM assets WHERE org=%s AND project=%s",
                (scope.org, scope.project),
            ).fetchone()
            if not usage or usage["size"] + asset.size > 200 * 1024**2:
                raise BadInput("file", "Лимит хранения проекта 200 МБ")
            conn.execute(
                """INSERT INTO assets(org,project,id,mime,bytes,sha256,pages,author)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    scope.org,
                    scope.project,
                    asset.id,
                    asset.mime,
                    asset.size,
                    asset.sha256,
                    Jsonb(asset.pages),
                    scope.actor,
                ),
            )
            audit(conn, scope, "asset.create", asset.id)

    def lookup(self, scope: Scope, asset_id: str) -> Asset:
        with self.db.transaction() as conn:
            access(conn, scope)
            row = conn.execute(
                "SELECT id,mime,bytes AS size,sha256,pages FROM assets WHERE org=%s AND project=%s AND id=%s",
                (scope.org, scope.project, asset_id),
            ).fetchone()
            if not row:
                raise Missing("Файл недоступен")
            return Asset.model_validate(row)

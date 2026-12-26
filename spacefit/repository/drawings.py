from datetime import UTC, datetime

from spacefit.domain.catalog import Drawing, RowIssue
from spacefit.domain.search import Job, Scope
from spacefit.repository.assets import save_asset
from spacefit.repository.db import Database
from spacefit.repository.jobs import lock_lease
from spacefit.repository.staff import staff
from spacefit.repository.stock import finish_batch, issue, save_batch, start_batch
from spacefit.service.errors import Missing


class PgDrawings:
    def __init__(self, db: Database):
        self.db = db

    def schedule(self, scope: Scope, batch: str, digest: str, count: int) -> str:
        with self.db.transaction() as conn:
            staff(conn, scope)
            save_batch(
                conn, scope, batch, "zip", {"sha256": digest}, {"count": count}, datetime.now(UTC)
            )
            return start_batch(conn, scope, batch)

    def pending(self, job: Job) -> tuple[str, set[str], dict | None]:
        with self.db.transaction() as conn:
            lock_lease(conn, job)
            staff(conn, job.scope)
            row = conn.execute(
                "SELECT payload,result FROM catalog_batches WHERE org=%s AND job=%s AND kind='zip'",
                (job.scope.org, job.id),
            ).fetchone()
            if not row:
                raise Missing("Пакет не найден")
            types = conn.execute(
                "SELECT type_id FROM plan_heads WHERE org=%s AND project='catalog'",
                (job.scope.org,),
            ).fetchall()
            return row["payload"]["sha256"], {t["type_id"] for t in types}, row["result"]

    def save(self, job: Job, items: list[Drawing], errors: list[RowIssue]) -> dict:
        with self.db.transaction() as conn:
            lock_lease(conn, job)
            staff(conn, job.scope)
            batch = job.payload["batch"]
            for drawing in items:
                save_asset(conn, job.scope, drawing.asset)
                conn.execute(
                    "INSERT INTO catalog_drawings(org,asset_id,type_id,batch) VALUES(%s,%s,%s,%s)",
                    (job.scope.org, drawing.asset.id, drawing.type_id, batch),
                )
            for problem in errors:
                issue(conn, job.scope, batch, problem)
            result = {"accepted": len(items), "errors": [e.model_dump(mode="json") for e in errors]}
            finish_batch(conn, job, result)
            return result

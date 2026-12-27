from collections.abc import Callable

from psycopg.types.json import Jsonb

from spacefit.domain.search import Job, Scope
from spacefit.domain.vision import Assignment, ExtractRequest, Recognition, Underlay
from spacefit.repository.db import Connection, Database, access, audit, json_value
from spacefit.repository.jobs import enqueue, lock_lease
from spacefit.repository.meter import hold_plan
from spacefit.repository.staff import staff
from spacefit.service.errors import Conflict, Forbidden, Missing


def schedule(
    conn: Connection,
    scope: Scope,
    request: ExtractRequest,
    run: Assignment,
    operation: str,
    run_id: str | None = None,
) -> str:
    identifier = enqueue(conn, scope, "extract", {"lane": run.lane, "version": run.version})
    conn.execute(
        """INSERT INTO recognitions(org,project,id,asset_id,request,operation,lane,version,original_id,run_id)
      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            scope.org,
            scope.project,
            identifier,
            request.asset_id,
            json_value(request),
            operation,
            run.lane,
            run.version,
            run.original_id,
            run_id,
        ),
    )
    return identifier


class PgVision:
    def __init__(self, db: Database):
        self.db = db

    def policy(self, scope: Scope) -> dict | None:
        with self.db.transaction() as conn:
            access(conn, scope, True)
            return conn.execute(
                "SELECT phase,baseline,candidate,sources,artifact,revision FROM model_policy WHERE org=%s",
                (scope.org,),
            ).fetchone()

    def start(
        self,
        scope: Scope,
        request: ExtractRequest,
        run: Assignment,
        shadow: str | None,
        operation: str,
        revision: int = 0,
    ) -> str:
        with self.db.transaction() as conn:
            conn.execute("SELECT id FROM organizations WHERE id=%s FOR UPDATE", (scope.org,))
            access(conn, scope, True, lock=True)
            policy = conn.execute(
                "SELECT revision,run_id,phase FROM model_policy WHERE org=%s", (scope.org,)
            ).fetchone()
            active = policy["revision"] if policy else 0
            if revision != active:
                raise Conflict(str(active))
            trial = policy["run_id"] if policy and policy["phase"] != "primary" else None
            keys = scope.org, scope.project, request.asset_id
            if not conn.execute(
                "SELECT 1 FROM assets WHERE org=%s AND project=%s AND id=%s", keys
            ).fetchone():
                raise Missing("Не найден файл")
            found = conn.execute(
                """SELECT r.id FROM recognitions r JOIN jobs j USING(org,project,id)
               WHERE r.org=%s AND r.project=%s AND r.asset_id=%s AND r.operation=%s AND
               ((r.version=%s AND r.lane=%s) OR (%s::text IS NOT NULL AND r.run_id=%s AND r.lane IN ('primary','canary')))
               AND (r.request->>'source') IS NOT DISTINCT FROM %s::text AND r.withdrawn_at IS NULL AND j.state IN ('pending','running','complete')
               ORDER BY r.created_at DESC LIMIT 1""",
                (*keys, operation, run.version, run.lane, trial, trial, request.source),
            ).fetchone()
            identifier = (
                str(found["id"]) if found else schedule(conn, scope, request, run, operation, trial)
            )
            if not found and scope.project == "catalog" and run.lane in ("primary", "canary"):
                hold_plan(conn, scope, operation, identifier)
            if (
                shadow
                and not conn.execute(
                    """SELECT 1 FROM recognitions WHERE org=%s AND project=%s AND original_id=%s AND lane='shadow'
                AND run_id IS NOT DISTINCT FROM %s::text AND withdrawn_at IS NULL""",
                    (scope.org, scope.project, identifier, trial),
                ).fetchone()
            ):
                schedule(
                    conn,
                    scope,
                    request,
                    Assignment(lane="shadow", version=shadow, original_id=identifier),
                    operation,
                    trial,
                )
            audit(conn, scope, "recognition.request", identifier)
            return identifier

    def read(self, scope: Scope, identifier: str, internal: bool = False) -> Recognition:
        with self.db.transaction() as conn:
            access(conn, scope)
            row = conn.execute(
                """SELECT r.*,j.state FROM recognitions r JOIN jobs j USING(org,project,id)
                WHERE r.org=%s AND r.project=%s AND r.id=%s AND r.withdrawn_at IS NULL
                AND (%s OR (r.lane<>'shadow' AND j.state='complete'))""",
                (scope.org, scope.project, identifier, internal),
            ).fetchone()
            if not row:
                raise Missing("Распознавание не завершено либо отозвано")
            return Recognition(
                id=row["id"],
                request=row["request"],
                assignment=Assignment(
                    version=row["version"], lane=row["lane"], original_id=row["original_id"]
                ),
                layer_hash=row["layer_hash"],
            )

    def finish(
        self, job: Job, digest: str, elapsed: int, summary: dict, publish: Callable[[], None]
    ) -> None:
        with self.db.transaction() as conn:
            scope = job.scope
            access(conn, scope, True, lock=True)
            lock_lease(conn, job)
            found = conn.execute(
                """UPDATE recognitions SET layer_hash=%s,elapsed_ms=%s,summary=%s
               WHERE org=%s AND project=%s AND id=%s AND withdrawn_at IS NULL RETURNING lane""",
                (digest, elapsed, Jsonb(summary), scope.org, scope.project, job.id),
            ).fetchone()
            if not found:
                raise Missing("Распознавание отозвано")
            publish()
            audit(conn, scope, "recognition." + found["lane"], job.id)

    def source(self, scope: Scope, plan_id: str) -> Underlay:
        with self.db.transaction() as conn:
            access(conn, scope)
            row = conn.execute(
                """SELECT r.request,r.summary,r.id,c.controls,c.training_allowed,r.withdrawn_at,f.id AS recheck,j.state FROM recognitions r JOIN plan_checks c
              ON (r.org,r.project,r.id)=(c.org,c.project,c.recognition_id)
              LEFT JOIN recognitions f ON (f.org,f.project,f.original_id)=(r.org,r.project,r.id) AND f.lane='recheck'
              LEFT JOIN jobs j ON (j.org,j.project,j.id)=(f.org,f.project,f.id)
              WHERE c.org=%s AND c.project=%s AND c.plan_id=%s""",
                (scope.org, scope.project, plan_id),
            ).fetchone()
            if not row:
                raise Missing("Не найден исходник")
            return Underlay(
                withdrawn=row["withdrawn_at"] is not None,
                recheck_id=row["recheck"],
                recheck_state=row["state"],
                prediction_id=row["id"],
                measures=row["controls"],
                training_allowed=row["training_allowed"],
                request=row["request"],
                width_px=row["summary"]["widthPx"],
                height_px=row["summary"]["heightPx"],
            )

    def withdraw(self, scope: Scope, plan_id: str) -> None:
        with self.db.transaction() as conn:
            if access(conn, scope, True, lock=True) != "owner" and not (
                scope.project == "catalog" and staff(conn, scope, ("admin",))
            ):
                raise Forbidden("Отозвать согласие может владелец")
            keys = scope.org, scope.project, plan_id
            if not conn.execute(
                "UPDATE plan_checks SET training_allowed=false WHERE org=%s AND project=%s AND plan_id=%s RETURNING plan_id",
                keys,
            ).fetchone():
                raise Missing("Версия не найдена")
            conn.execute(
                "UPDATE annotation_reviews SET state='withdrawn',geometry=NULL WHERE org=%s AND project=%s AND plan_id=%s",
                keys,
            )
            audit(conn, scope, "training.withdraw", plan_id)

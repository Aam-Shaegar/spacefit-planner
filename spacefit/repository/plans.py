from psycopg.errors import UniqueViolation

from spacefit.domain.model import FurnitureRevision, PlanRevision
from spacefit.domain.search import Scope
from spacefit.domain.vision import Evidence
from spacefit.repository.db import Database, access, audit, json_value
from spacefit.repository.staff import staff
from spacefit.service.errors import Conflict, Forbidden, Missing


class PgPlanRepository:
    def __init__(self, db: Database):
        self.db = db

    def get_revision(self, scope: Scope, revision: str, *, catalog: bool = False) -> PlanRevision:
        with self.db.transaction() as conn:
            access(conn, scope)
            target = "catalog" if catalog else scope.project
            row = conn.execute(
                """SELECT body FROM plan_revisions WHERE org=%s AND project=%s AND id=%s
                   AND (NOT %s OR published_at IS NOT NULL)""",
                (scope.org, target, revision, catalog),
            ).fetchone()
            if not row:
                raise Missing("Версия плана недоступна")
            return PlanRevision.model_validate(row["body"])

    def append(
        self,
        scope: Scope,
        plan: PlanRevision,
        expected: str | None,
        *,
        asset_id: str | None = None,
        page: int | None = None,
        evidence: Evidence | None = None,
    ) -> None:
        with self.db.transaction() as conn:
            conn.execute("SELECT id FROM organizations WHERE id=%s FOR SHARE", (scope.org,))
            access(conn, scope, True, lock=True)
            keys = (scope.org, scope.project, plan.type_id)
            before = conn.execute(
                "SELECT current_id FROM plan_heads WHERE org=%s AND project=%s AND type_id=%s FOR UPDATE",
                keys,
            ).fetchone()
            if scope.project == "catalog" and not before:
                raise Missing("Сначала загрузите квартиры этого типа")
            actual = before["current_id"] if before else None
            if actual != expected:
                raise Conflict(actual)
            if asset_id:
                asset = conn.execute(
                    "SELECT jsonb_array_length(pages) AS count FROM assets WHERE org=%s AND project=%s AND id=%s",
                    (scope.org, scope.project, asset_id),
                ).fetchone()
                if not asset or page is None or not 0 <= page < asset["count"]:
                    raise Missing("Страница не найдена")
            try:
                conn.execute(
                    """INSERT INTO plan_revisions(org,project,type_id,id,parent_id,body,author,asset_id,page)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (*keys, plan.id, expected, json_value(plan), scope.actor, asset_id, page),
                )
            except UniqueViolation as error:
                raise Conflict(actual) from error
            conn.execute(
                """INSERT INTO plan_heads(org,project,type_id,current_id) VALUES(%s,%s,%s,%s)
                   ON CONFLICT(org,project,type_id) DO UPDATE SET current_id=excluded.current_id""",
                (*keys, plan.id),
            )
            if expected and scope.project != "catalog":
                conn.execute(
                    "UPDATE layouts SET stale=true WHERE org=%s AND plan_project=%s AND plan_id=%s",
                    (scope.org, scope.project, expected),
                )
            if evidence:
                self._record_check(conn, scope, plan.id, asset_id, evidence)
            audit(conn, scope, "plan.append", plan.id)

    @staticmethod
    def _record_check(
        conn, scope: Scope, plan_id: str, asset_id: str | None, evidence: Evidence
    ) -> None:
        role = access(conn, scope, True)
        if (
            evidence.allow_training
            and role != "owner"
            and not (scope.project == "catalog" and staff(conn, scope, ("admin",)))
        ):
            raise Forbidden("Только владелец может разрешить обучение")
        authorized = conn.execute(
            """SELECT id FROM recognitions WHERE org=%s AND project=%s AND id=%s
               AND asset_id=%s AND withdrawn_at IS NULL AND lane IN ('primary','canary','recheck')
               AND layer_hash IS NOT NULL FOR SHARE""",
            (scope.org, scope.project, evidence.prediction_id, asset_id),
        ).fetchone()
        if not authorized:
            raise Missing("Результат отозван либо недоступен")
        conn.execute(
            """INSERT INTO plan_checks(org,project,plan_id,recognition_id,controls,actor,training_allowed,corrected,rule_version)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                scope.org,
                scope.project,
                plan_id,
                evidence.prediction_id,
                json_value(evidence.measures),
                scope.actor,
                evidence.allow_training,
                evidence.corrected,
                evidence.rule_version,
            ),
        )
        if evidence.allow_training:
            conn.execute(
                """INSERT INTO annotation_reviews(org,project,plan_id,state) VALUES(%s,%s,%s,'pending')""",
                (scope.org, scope.project, plan_id),
            )
            audit(conn, scope, "training.allow", plan_id)

    def save_furniture(self, scope: Scope, furniture: FurnitureRevision) -> None:
        with self.db.transaction() as conn:
            access(conn, scope, True, lock=True)
            if (
                furniture.parent_id
                and not conn.execute(
                    "SELECT 1 FROM furniture WHERE org=%s AND project=%s AND id=%s",
                    (scope.org, scope.project, furniture.parent_id),
                ).fetchone()
            ):
                raise Missing("Исходный набор недоступен")
            row = conn.execute(
                """INSERT INTO furniture(org,project,id,parent_id,body,author)
                   VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
                (
                    scope.org,
                    scope.project,
                    furniture.id,
                    furniture.parent_id,
                    json_value(furniture),
                    scope.actor,
                ),
            ).fetchone()
            if not row:
                existing = conn.execute(
                    "SELECT body FROM furniture WHERE org=%s AND project=%s AND id=%s",
                    (scope.org, scope.project, furniture.id),
                ).fetchone()
                if not existing or existing["body"] != furniture.model_dump(
                    mode="json", by_alias=True
                ):
                    raise Conflict(furniture.id)
            else:
                audit(conn, scope, "furniture.save", furniture.id)

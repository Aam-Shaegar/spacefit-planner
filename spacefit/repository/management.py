from spacefit.domain.catalog import (
    AccessChange,
    Annotation,
    Board,
    Example,
    Organization,
    Publication,
    Published,
    ReviewAction,
)
from spacefit.domain.model import PlanRevision
from spacefit.domain.search import Scope
from spacefit.domain.vision import ExtractRequest
from spacefit.repository.db import Connection, audit, json_value, uid
from spacefit.repository.search import recalculate
from spacefit.repository.staff import grant, staff
from spacefit.repository.stock import PgStock, lock_org
from spacefit.service.errors import BadInput, Conflict, Forbidden, Missing


def invalidate(conn: Connection, org: str, previous: str, revision: str) -> int:
    affected = conn.execute(
        """UPDATE layouts SET stale=true WHERE org=%s AND plan_project='catalog' AND plan_id=%s AND NOT stale
        RETURNING project,search_id""",
        (org, previous),
    ).fetchall()
    return sum(
        recalculate(conn, org, row["project"], row["search_id"], revision) is not None
        for row in sorted(affected, key=lambda row: (row["project"], row["search_id"]))
    )


class PgManagement(PgStock):
    def publish(self, scope: Scope, publication: Publication) -> Published:
        with self.db.transaction() as conn:
            lock_org(conn, scope)
            row = conn.execute(
                """SELECT h.current_id,h.published_id,h.type_id,h.source,p.body,p.published_at
                FROM plan_revisions p JOIN plan_heads h USING(org,project,type_id)
                WHERE p.org=%s AND p.project='catalog' AND p.id=%s FOR UPDATE OF h""",
                (scope.org, publication.revision),
            ).fetchone()
            if not row:
                raise Missing("Чертёж не найден")
            old = row["published_id"]
            if row["current_id"] != publication.revision:
                raise Conflict(row["current_id"])
            if conn.execute(
                "SELECT 1 FROM plan_stops WHERE org=%s AND project='catalog' AND plan_id=%s",
                (scope.org, publication.revision),
            ).fetchone():
                raise BadInput("revision", "План снят. Проверьте и сохраните новую версию")
            if old != publication.expected_published or row["published_at"]:
                raise Conflict(old)
            if row["source"] != publication.source:
                raise BadInput("source", "Проверьте источник плана")
            plan = PlanRevision.model_validate(row["body"])
            if not plan.checked or len(plan.doors) < 2:
                raise BadInput("revision", "Подтвердите обмер и как минимум два проёма")
            if conn.execute(
                """SELECT 1 FROM plan_checks c JOIN recognitions r ON (r.org,r.project,r.id)=(c.org,c.project,c.recognition_id)
                WHERE c.org=%s AND c.project='catalog' AND c.plan_id=%s AND r.withdrawn_at IS NOT NULL""",
                (scope.org, plan.id),
            ).fetchone():
                raise BadInput("revision", "Модель отозвана. Проверьте план повторно")
            revision = uid()
            conn.execute(
                """UPDATE plan_revisions SET published_at=now() WHERE org=%s AND project='catalog' AND id=%s""",
                (scope.org, plan.id),
            )
            conn.execute(
                """UPDATE plan_heads SET published_id=%s WHERE org=%s AND project='catalog' AND type_id=%s""",
                (plan.id, scope.org, plan.type_id),
            )
            conn.execute(
                "UPDATE organizations SET catalog_revision=%s WHERE id=%s", (revision, scope.org)
            )
            conn.execute(
                """INSERT INTO catalog_publications(org,revision,type_id,plan_id,old_id,source,publish_allowed,display_allowed,actor)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    scope.org,
                    revision,
                    plan.type_id,
                    plan.id,
                    old,
                    publication.source,
                    publication.publish_allowed,
                    publication.display_allowed,
                    scope.actor,
                ),
            )
            count = invalidate(conn, scope.org, old, revision) if old else 0
            audit(conn, scope, "catalog.publish", plan.id)
            return Published(revision=revision, plan_id=plan.id, recalculations=count)

    def plan(self, scope: Scope, type_id: str) -> PlanRevision:
        with self.db.transaction() as conn:
            staff(conn, scope)
            row = conn.execute(
                """SELECT body FROM plan_heads h JOIN plan_revisions p
                ON (h.org,h.project,h.current_id)=(p.org,p.project,p.id)
                WHERE h.org=%s AND h.project='catalog' AND h.type_id=%s""",
                (scope.org, type_id),
            ).fetchone()
            if not row:
                raise Missing("Тип квартиры отсутствует")
            return PlanRevision.model_validate(row["body"])

    def board(self, scope: Scope) -> Board:
        with self.db.transaction() as conn:
            admin = staff(conn, scope) == "admin"
            key = (scope.org,)
            organization = conn.execute(
                """SELECT name,domains,theme,tariff,channels,catalog_revision FROM organizations WHERE id=%s""",
                key,
            ).fetchone()
            if not organization:
                raise Missing("Организация отключена")
            revision = organization.pop("catalog_revision")
            counts = conn.execute(
                """SELECT (SELECT count(*) FROM searches WHERE org=%s) AS searches,
                (SELECT count(*) FROM layouts WHERE org=%s AND body->>'status'='verified' AND NOT stale) AS verified,
                (SELECT count(*) FROM catalog_issues WHERE org=%s AND resolved_at IS NULL) AS open_issues""",
                key * 3,
            ).fetchone()
            assert counts
            return Board(
                organization=Organization.model_validate(organization) if admin else None,
                revision=revision,
                **counts,
                team=conn.execute(
                    """SELECT r.actor,r.role,CASE WHEN %s THEN p.email ELSE NULL END AS email
                    FROM org_roles r JOIN people p ON p.id=r.actor WHERE r.org=%s ORDER BY r.actor""",
                    (admin, scope.org),
                ).fetchall(),
                issues=conn.execute(
                    """SELECT id,assignee,detail,row_no,batch FROM catalog_issues
                    WHERE org=%s AND resolved_at IS NULL ORDER BY opened_at,id LIMIT 200""",
                    key,
                ).fetchall(),
                publications=conn.execute(
                    """SELECT revision,plan_id,type_id,old_id,actor,source,published_at FROM catalog_publications
                    WHERE org=%s ORDER BY published_at DESC LIMIT 100""",
                    key,
                ).fetchall(),
                drawings=conn.execute(
                    """SELECT d.type_id,jsonb_build_object('id',a.id,'mime',a.mime,'size',a.bytes,'pages',a.pages,'sha256',a.sha256) AS asset
                    FROM catalog_drawings d JOIN assets a ON (a.org,a.project,a.id)=(d.org,d.project,d.asset_id)
                    WHERE d.org=%s ORDER BY a.created_at DESC LIMIT 500""",
                    key,
                ).fetchall(),
                types=conn.execute(
                    """SELECT h.type_id,h.current_id,h.published_id,h.source,p.body->>'title' AS title,
                    EXISTS(SELECT 1 FROM plan_stops q WHERE (q.org,q.project,q.plan_id)=(p.org,p.project,p.id)) AS stopped,
                    (p.body->>'checked')::boolean AS checked,coalesce(u.quantity,0) AS quantity,coalesce(u.available,0) AS available
                    FROM plan_heads h JOIN plan_revisions p ON (h.org,h.project,h.current_id)=(p.org,p.project,p.id)
                    LEFT JOIN (SELECT org,type_id,count(*) AS quantity,count(*) FILTER(WHERE status='available') AS available
                    FROM units WHERE org=%s GROUP BY org,type_id) u ON (u.org,u.type_id)=(h.org,h.type_id)
                    WHERE h.org=%s AND h.project='catalog' ORDER BY h.type_id""",
                    key * 2,
                ).fetchall(),
                batches=conn.execute(
                    """SELECT b.id,b.kind,b.job,b.received_at,j.state,j.ready_at,b.result,
                    coalesce((b.preview->>'accepted')::int,(b.preview->>'count')::int,0) AS accepted
                    FROM catalog_batches b LEFT JOIN jobs j ON b.job=j.id
                    WHERE b.org=%s ORDER BY b.received_at DESC LIMIT 50""",
                    key,
                ).fetchall(),
                units=conn.execute(
                    """SELECT u.id,u.type_id,u.price,u.status,u.event_at,u.source,b.complex_id,u.building_id,c.name AS complex,
                    c.city,b.name AS building,u.rooms,u.floor FROM units u
                    JOIN buildings b ON (b.org,b.id)=(u.org,u.building_id) JOIN complexes c ON (c.org,c.id)=(b.org,b.complex_id)
                    WHERE u.org=%s ORDER BY u.received_at DESC,u.id LIMIT 2000""",
                    key,
                ).fetchall(),
                events=conn.execute(
                    """SELECT actor,action,subject,occurred_at FROM audit
                    WHERE org=%s AND project='catalog' ORDER BY id DESC LIMIT 100""",
                    key,
                ).fetchall(),
            )

    def assign(self, scope: Scope, issue: str, actor: str, resolve: bool) -> None:
        with self.db.transaction() as conn:
            staff(conn, scope)
            staff(conn, scope.model_copy(update={"actor": actor}))
            row = conn.execute(
                """UPDATE catalog_issues SET assignee=%s,resolved_at=CASE WHEN %s THEN now() END
                WHERE org=%s AND id=%s AND resolved_at IS NULL RETURNING id""",
                (actor, resolve, scope.org, issue),
            ).fetchone()
            if not row:
                raise Missing("Задача уже закрыта или недоступна")
            audit(conn, scope, "issue.resolve" if resolve else "issue.assign", issue)

    def configure(self, scope: Scope, data: Organization) -> None:
        with self.db.transaction() as conn:
            lock_org(conn, scope)
            staff(conn, scope, ("admin",))
            conn.execute(
                """UPDATE organizations SET name=%s,domains=%s,theme=%s,tariff=%s,channels=%s WHERE id=%s""",
                (
                    data.name,
                    list(data.domains),
                    json_value(data.theme),
                    json_value(data.tariff),
                    json_value(data.channels),
                    scope.org,
                ),
            )
            audit(conn, scope, "tenant.configure", scope.org)

    def change_access(self, scope: Scope, data: AccessChange) -> str:
        with self.db.transaction() as conn:
            return grant(conn, scope.org, data.email, data.role, scope)

    def annotations(self, scope: Scope) -> tuple[Annotation, ...]:
        with self.db.transaction() as conn:
            staff(conn, scope, ("annotator",))
            rows = conn.execute(
                """SELECT a.project,a.plan_id,a.state,a.annotator FROM annotation_reviews a
                JOIN plan_checks c USING(org,project,plan_id)
                WHERE a.org=%s AND c.training_allowed AND a.state IN ('pending','annotated') AND c.actor<>%s
                ORDER BY a.created_at LIMIT 100""",
                (scope.org, scope.actor),
            ).fetchall()
            return tuple(Annotation.model_validate(row) for row in rows)

    def annotation_source(self, scope: Scope, project: str, plan_id: str) -> ExtractRequest:
        with self.db.transaction() as conn:
            staff(conn, scope, ("annotator",))
            row = conn.execute(
                """SELECT r.request FROM annotation_reviews a JOIN plan_checks c USING(org,project,plan_id)
                JOIN recognitions r ON (r.org,r.project,r.id)=(c.org,c.project,c.recognition_id)
                WHERE a.org=%s AND a.project=%s AND a.plan_id=%s AND c.training_allowed AND c.actor<>%s
                AND a.state IN ('pending','annotated') AND r.withdrawn_at IS NULL""",
                (scope.org, project, plan_id, scope.actor),
            ).fetchone()
            if not row:
                raise Missing("Исходник отозван или недоступен")
            audit(conn, scope, "annotation.preview", plan_id)
            return ExtractRequest.model_validate(row["request"])

    def example(self, scope: Scope, project: str, plan_id: str) -> Example:
        with self.db.transaction() as conn:
            staff(conn, scope, ("annotator",))
            row = conn.execute(
                """SELECT a.project,a.plan_id,a.state,a.annotator,coalesce(a.geometry,p.body) AS plan,c.controls AS measures,r.request->'crop' AS crop,
                r.summary->>'widthPx' AS width_px,r.summary->>'heightPx' AS height_px FROM annotation_reviews a
                JOIN plan_checks c USING(org,project,plan_id)
                JOIN plan_revisions p ON (p.org,p.project,p.id)=(a.org,a.project,a.plan_id)
                JOIN recognitions r ON (r.org,r.project,r.id)=(c.org,c.project,c.recognition_id)
                WHERE a.org=%s AND a.project=%s AND a.plan_id=%s AND c.training_allowed AND c.actor<>%s
                AND a.state IN ('pending','annotated')""",
                (scope.org, project, plan_id, scope.actor),
            ).fetchone()
            if not row:
                raise Missing("Пример отозван или недоступен")
            audit(conn, scope, "annotation.read", plan_id)
            return Example.model_validate(row)

    def annotate(self, scope: Scope, request: ReviewAction) -> None:
        with self.db.transaction() as conn:
            staff(conn, scope, ("annotator",))
            key = scope.org, request.project, request.plan_id
            row = conn.execute(
                """SELECT a.state,a.annotator,p.body FROM plan_checks c JOIN annotation_reviews a USING(org,project,plan_id)
                JOIN plan_revisions p ON (p.org,p.project,p.id)=(c.org,c.project,c.plan_id)
                WHERE a.org=%s AND a.project=%s AND a.plan_id=%s AND c.training_allowed AND c.actor<>%s
                FOR UPDATE OF c,a""",
                (*key, scope.actor),
            ).fetchone()
            if not row:
                raise Missing("Пример отозван или недоступен")
            if request.action == "annotated":
                if row["state"] != "pending":
                    raise Conflict(row["state"])
                original = PlanRevision.model_validate(row["body"])
                geometry = request.geometry
                if not geometry or any(
                    getattr(geometry, field) != getattr(original, field)
                    for field in ("calibration", "type_id", "source", "extractor", "reviewed_by")
                ):
                    raise BadInput(
                        "geometry", "Нельзя изменять происхождение и калибровку исходника"
                    )
                conn.execute(
                    """UPDATE annotation_reviews SET state='annotated',annotator=%s,geometry=%s WHERE org=%s AND project=%s AND plan_id=%s""",
                    (scope.actor, json_value(geometry), *key),
                )
            else:
                if row["state"] != "annotated":
                    raise Conflict(row["state"])
                if row["annotator"] == scope.actor:
                    raise Forbidden("Требуется независимый проверяющий")
                conn.execute(
                    """UPDATE annotation_reviews SET state=%s,reviewer=%s,reviewed_at=now()
                    WHERE org=%s AND project=%s AND plan_id=%s""",
                    (request.action, scope.actor, *key),
                )
            audit(conn, scope, "annotation." + request.action, request.plan_id)

from psycopg.types.json import Jsonb
from shapely import Polygon

from spacefit.domain.company import PublicSite
from spacefit.domain.model import FurnitureRevision, Layout, PlanRevision
from spacefit.domain.search import Job, Scope, SearchBatch, SearchQuery, Versions
from spacefit.domain.views import Progress, SearchCard, Snapshot
from spacefit.repository.catalog import units
from spacefit.repository.db import Connection, Database, access, audit, json_value, uid
from spacefit.repository.jobs import enqueue, lock_lease
from spacefit.repository.meter import hold_comparison, quote
from spacefit.service.errors import BadInput, Conflict, Missing


def snapshot(conn: Connection, org: str, project: str, layout_id: str) -> Snapshot:
    row = conn.execute(
        """SELECT l.*,p.body AS plan,f.body AS furniture,s.query,o.theme,o.experience FROM layouts l
        JOIN organizations o ON o.id=l.org AND o.enabled
        JOIN plan_revisions p ON (p.org,p.project,p.id)=(l.org,l.plan_project,l.plan_id)
        JOIN furniture f ON (f.org,f.project,f.id)=(l.org,l.project,l.furniture_id)
        JOIN searches s ON (s.org,s.project,s.id)=(l.org,l.project,l.search_id)
        WHERE l.org=%s AND l.project=%s AND l.id=%s""",
        (org, project, layout_id),
    ).fetchone()
    if not row:
        raise Missing("Расстановка не найдена")
    items = units(conn, org, identifiers=row["unit_ids"]) if row["unit_ids"] else ()
    available = tuple(u for u in items if u.plan_revision == row["plan_id"])
    return Snapshot(
        **row["body"],
        id=layout_id,
        site=PublicSite.build(org, row["theme"], row["experience"]),
        versions=row["versions"],
        plan=row["plan"],
        furniture=row["furniture"],
        route=row["query"]["route"],
        units=available,
        stale=row["stale"] or bool(row["unit_ids"] and not available),
        created_at=row["created_at"],
        search_id=row["search_id"],
    )


def recalculate(
    conn: Connection, org: str, project: str, search_id: str, revision: str
) -> str | None:
    original = conn.execute(
        """SELECT s.query,s.actor,s.replacement_id FROM searches s
      JOIN projects p ON (p.org,p.id)=(s.org,s.project)
      JOIN project_access a ON (a.org,a.project,a.actor)=(s.org,s.project,s.actor)
      WHERE s.org=%s AND s.project=%s AND s.id=%s AND a.role<>'viewer'
      AND (p.expires_at IS NULL OR p.expires_at>now()) FOR UPDATE OF s""",
        (org, project, search_id),
    ).fetchone()
    if not original or original["replacement_id"]:
        return None
    data = {**original["query"], "catalogRevision": revision}
    scope = Scope(org=org, project=project, actor=original["actor"])
    identifier = enqueue(conn, scope, "search", data)
    conn.execute(
        """INSERT INTO searches(org,project,actor,id,request_key,query)
       VALUES(%s,%s,%s,%s,%s,%s)""",
        (
            org,
            project,
            scope.actor,
            identifier,
            "refresh-" + uid(),
            json_value(SearchQuery.model_validate(data)),
        ),
    )
    conn.execute(
        "UPDATE searches SET replacement_id=%s WHERE org=%s AND project=%s AND id=%s",
        (identifier, org, project, search_id),
    )
    audit(conn, scope, "search.refresh", identifier)
    return identifier


class PgSearchRepository:
    def __init__(self, db: Database):
        self.db = db

    def enqueue(
        self, scope: Scope, query: SearchQuery, key: str, acceptance: str | None = None
    ) -> str:
        with self.db.transaction() as conn:
            access(conn, scope, True, lock=True)
            data = query.model_dump(mode="json", by_alias=True)
            keys = scope.org, scope.project, scope.actor
            before = conn.execute(
                "SELECT id,query FROM searches WHERE org=%s AND project=%s AND actor=%s AND request_key=%s",
                (*keys, key),
            ).fetchone()
            if before:
                if before["query"] != data:
                    raise Conflict(before["id"])
                return str(before["id"])
            tenant = conn.execute(
                "SELECT catalog_revision FROM organizations WHERE id=%s", (scope.org,)
            ).fetchone()
            if not tenant or (
                not query.plan_revisions and query.catalog_revision != tenant["catalog_revision"]
            ):
                raise Conflict(tenant["catalog_revision"] if tenant else None)
            if not conn.execute(
                "SELECT 1 FROM furniture WHERE org=%s AND project=%s AND id=%s",
                (scope.org, scope.project, query.furniture_revision),
            ).fetchone():
                raise Missing("Сначала сохраните набор мебели")
            if (
                query.plan_revisions
                and conn.execute(
                    "SELECT 1 FROM plan_stops WHERE org=%s AND project=%s AND plan_id=ANY(%s)",
                    (scope.org, scope.project, list(query.plan_revisions)),
                ).fetchone()
            ):
                raise BadInput(
                    "planRevisions",
                    "План отозван. Пройдите повторную проверку в редакторе и сохраните новую версию.",
                )
            charge = quote(conn, scope, query, lock=True)
            if charge.pending:
                raise Conflict(charge.pending)
            job = enqueue(conn, scope, "search", data)
            hold_comparison(conn, scope, charge, acceptance, job)
            conn.execute(
                "INSERT INTO searches(org,project,actor,id,request_key,query) VALUES(%s,%s,%s,%s,%s,%s)",
                (*keys, job, key, json_value(query)),
            )
            preview = (
                key.startswith("welcome-")
                and (
                    query.furniture_revision == "home-7"
                    or query.furniture_revision.startswith("starter-")
                )
                and not query.plan_revisions
            )
            audit(conn, scope, "search.preview" if preview else "search.start", job)
            return job

    def furniture(self, scope: Scope, revision: str) -> FurnitureRevision:
        with self.db.transaction() as conn:
            access(conn, scope)
            row = conn.execute(
                "SELECT body FROM furniture WHERE org=%s AND project=%s AND id=%s",
                (scope.org, scope.project, revision),
            ).fetchone()
            if not row:
                raise Missing("Набор не найден")
            return FurnitureRevision.model_validate(row["body"])

    def resume(self, job: Job) -> SearchBatch | None:
        with self.db.transaction() as conn:
            lock_lease(conn, job)
            item = conn.execute(
                """SELECT workset,cache_hits,elapsed_ms,first_verified IS NOT NULL AS verified,
                ARRAY(SELECT l.plan_id FROM layouts l WHERE (l.org,l.project,l.search_id)=(s.org,s.project,s.id)) AS done
                FROM searches s WHERE org=%s AND project=%s AND id=%s""",
                (job.scope.org, job.scope.project, job.id),
            ).fetchone()
            if not item:
                raise Missing("Поиск недоступен")
            return SearchBatch.model_validate(item) if item["workset"] is not None else None

    def prepare(self, job: Job, batch: SearchBatch) -> None:
        with self.db.transaction() as conn:
            lock_lease(conn, job)
            conn.execute(
                "UPDATE searches SET total=%s,workset=%s WHERE org=%s AND project=%s AND id=%s",
                (
                    len(batch.workset),
                    Jsonb(batch.workset),
                    job.scope.org,
                    job.scope.project,
                    job.id,
                ),
            )

    def pause(self, job: Job, elapsed_ms: int, hits: int) -> None:
        with self.db.transaction() as conn:
            lock_lease(conn, job)
            conn.execute(
                """UPDATE searches SET slices=slices+1,elapsed_ms=%s,cache_hits=%s WHERE org=%s AND project=%s AND id=%s""",
                (elapsed_ms, hits, job.scope.org, job.scope.project, job.id),
            )
            conn.execute(
                """UPDATE jobs SET state='pending',ready_at=clock_timestamp(),lease=NULL,attempt=attempt-1,error_code=NULL
                WHERE id=%s""",
                (job.id,),
            )

    def cached(self, scope: Scope, digest: str) -> Layout | None:
        with self.db.transaction() as conn:
            access(conn, scope)
            row = conn.execute(
                """SELECT body FROM layouts WHERE org=%s AND project=%s AND digest=%s
                AND NOT stale AND body->>'status'<>'unresolved' ORDER BY created_at DESC LIMIT 1""",
                (scope.org, scope.project, digest),
            ).fetchone()
            return Layout.model_validate(row["body"]) if row else None

    def save_result(
        self, job: Job, layout: Layout, units: tuple[str, ...], versions: Versions, digest: str
    ) -> None:
        scope = job.scope
        owner = "catalog" if units else scope.project
        with self.db.transaction() as conn:
            access(conn, scope, True)
            lock_lease(conn, job)
            head = conn.execute(
                """SELECT h.current_id,h.published_id FROM plan_revisions p
                JOIN plan_heads h USING(org,project,type_id)
                WHERE p.org=%s AND p.project=%s AND p.id=%s FOR SHARE OF h""",
                (scope.org, owner, layout.plan_revision),
            ).fetchone()
            if not head:
                raise Missing("Версия не найдена")
            stale = head["published_id" if units else "current_id"] != layout.plan_revision or bool(
                conn.execute(
                    "SELECT 1 FROM plan_stops WHERE org=%s AND project=%s AND plan_id=%s",
                    (scope.org, owner, layout.plan_revision),
                ).fetchone()
            )
            conn.execute(
                """INSERT INTO layouts(org,project,id,search_id,plan_project,plan_id,furniture_id,
                    unit_ids,body,versions,digest,stale) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT(org,project,search_id,plan_id) DO NOTHING""",
                (
                    scope.org,
                    scope.project,
                    uid(),
                    job.id,
                    owner,
                    layout.plan_revision,
                    layout.furniture_revision,
                    list(units),
                    json_value(layout),
                    json_value(versions),
                    digest,
                    stale,
                ),
            )
            if stale and units:
                catalog = conn.execute(
                    "SELECT catalog_revision FROM organizations WHERE id=%s", (scope.org,)
                ).fetchone()
                if catalog:
                    recalculate(conn, scope.org, scope.project, job.id, catalog["catalog_revision"])
            if not stale and layout.status == "verified":
                conn.execute(
                    """UPDATE searches SET first_verified=now()
                    WHERE org=%s AND project=%s AND id=%s AND first_verified IS NULL""",
                    (scope.org, scope.project, job.id),
                )

    def progress(self, scope: Scope, identifier: str) -> Progress:
        with self.db.transaction() as conn:
            access(conn, scope)
            keys = scope.org, scope.project, identifier
            search = conn.execute(
                """SELECT j.state,j.error_code,s.total,s.query,s.replacement_id FROM searches s JOIN jobs j USING(org,project,id)
                WHERE s.org=%s AND s.project=%s AND s.id=%s""",
                keys,
            ).fetchone()
            if not search:
                raise Missing("Поиск не найден")
            rows = conn.execute(
                """SELECT l.id,l.body,l.unit_ids,l.versions,l.stale,p.body AS plan
                FROM layouts l JOIN plan_revisions p
                ON (p.org,p.project,p.id)=(l.org,l.plan_project,l.plan_id)
                WHERE l.org=%s AND l.project=%s AND l.search_id=%s ORDER BY l.created_at,l.id""",
                keys,
            ).fetchall()
            identifiers = [u for row in rows for u in row["unit_ids"]]
            live = (
                units(conn, scope.org, SearchQuery.model_validate(search["query"]), identifiers)
                if identifiers
                else ()
            )
            by_id = {unit.id: unit for unit in live}
            cards = []
            for row in rows:
                if row["stale"]:
                    continue
                layout = Layout.model_validate(row["body"])
                selected = tuple(
                    by_id[u]
                    for u in row["unit_ids"]
                    if u in by_id and by_id[u].plan_revision == layout.plan_revision
                )
                if row["unit_ids"] and not selected:
                    continue
                plan = PlanRevision.model_validate(row["plan"])
                area = round(sum(Polygon(room.outline).area for room in plan.rooms) / 1_000_000, 2)
                cards.append(
                    SearchCard(
                        plan_revision=layout.plan_revision,
                        unit_ids=tuple(u.id for u in selected),
                        units=selected,
                        status=layout.status,
                        layout_id=row["id"],
                        clearance_mm=layout.clearance_mm,
                        versions=row["versions"],
                        title=plan.title,
                        area=area,
                        violations=layout.violations,
                    )
                )
            return Progress(
                id=identifier,
                state=search["state"],
                query=search["query"],
                replacement_id=search["replacement_id"],
                checked=len(rows),
                total=search["total"],
                results=tuple(cards),
                error=search["error_code"],
            )

    def layout(self, scope: Scope, identifier: str) -> Snapshot:
        with self.db.transaction() as conn:
            access(conn, scope)
            return snapshot(conn, scope.org, scope.project, identifier)

from datetime import UTC, datetime

from psycopg.types.json import Jsonb

from spacefit.domain.catalog import Applied, Inventory, Preview, RowIssue, StockRow
from spacefit.domain.model import PlanRevision
from spacefit.domain.search import Job, Scope
from spacefit.repository.db import Connection, Database, audit, json_value, uid
from spacefit.repository.jobs import enqueue, lock_lease
from spacefit.repository.staff import staff
from spacefit.service.errors import BadInput, Conflict, Missing


def issue(conn: Connection, scope: Scope, batch: str | None, problem: RowIssue) -> None:
    conn.execute(
        """INSERT INTO catalog_issues(org,id,batch,row_no,detail,assignee)
        VALUES(%s,%s,%s,%s,%s,%s)""",
        (scope.org, uid(), batch, problem.row, f"{problem.field} · {problem.reason}", scope.actor),
    )


def save_batch(
    conn: Connection,
    scope: Scope,
    key: str,
    kind: str,
    content: dict,
    preview: dict,
    occurred: datetime,
) -> None:
    conn.execute(
        """INSERT INTO catalog_batches(org,id,actor,kind,payload,preview,occurred_at)
        VALUES(%s,%s,%s,%s,%s,%s,%s)""",
        (scope.org, key, scope.actor, kind, Jsonb(content), Jsonb(preview), occurred),
    )


def start_batch(conn: Connection, scope: Scope, key: str) -> str:
    row = conn.execute(
        """SELECT job,kind,preview FROM catalog_batches WHERE org=%s AND id=%s FOR UPDATE""",
        (scope.org, key),
    ).fetchone()
    if not row:
        raise Missing("Импорт не найден")
    if row["job"]:
        return str(row["job"])
    kind = row["kind"]
    if kind == "csv" and not row["preview"]["accepted"]:
        raise BadInput("rows", "Нет корректных строк")
    job = enqueue(
        conn, scope, "resync" if kind == "snapshot" else "import", {"batch": key, "type": kind}
    )
    conn.execute("UPDATE catalog_batches SET job=%s WHERE org=%s AND id=%s", (job, scope.org, key))
    audit(conn, scope, "import.start", key)
    return job


def finish_batch(conn: Connection, job: Job, result: dict) -> None:
    conn.execute(
        "UPDATE catalog_batches SET result=%s WHERE org=%s AND job=%s",
        (Jsonb(result), job.scope.org, job.id),
    )
    audit(conn, job.scope, "import.complete", job.id)


def revise_stock(conn: Connection, org: str) -> None:
    conn.execute("UPDATE organizations SET stock_version=stock_version+1 WHERE id=%s", (org,))


def lock_org(conn: Connection, scope: Scope) -> None:
    conn.execute("SELECT id FROM organizations WHERE id=%s FOR UPDATE", (scope.org,))
    staff(conn, scope)


def validate_new(conn: Connection, org: str, item: StockRow) -> None:
    if conn.execute("SELECT id FROM units WHERE org=%s AND id=%s", (org, item.unit_id)).fetchone():
        raise BadInput("unitId", "Квартира с таким кодом уже есть. Выберите другой код.")
    complex_row = conn.execute(
        "SELECT name,city FROM complexes WHERE org=%s AND id=%s", (org, item.complex_id)
    ).fetchone()
    if complex_row and (complex_row["name"], complex_row["city"]) != (item.complex, item.city):
        raise BadInput("complexId", "Код уже используется для другого жилого комплекса.")
    building = conn.execute(
        "SELECT name,complex_id FROM buildings WHERE org=%s AND id=%s", (org, item.building_id)
    ).fetchone()
    if building and (building["name"], building["complex_id"]) != (item.building, item.complex_id):
        raise BadInput("buildingId", "Код уже используется для другого корпуса.")


def upsert(conn: Connection, org: str, item: StockRow, previous_at: datetime | None) -> str:
    current = conn.execute(
        """SELECT source,event_at FROM units WHERE org=%s AND id=%s FOR UPDATE""",
        (org, item.unit_id),
    ).fetchone()
    if previous_at is not None and (not current or current["event_at"] != previous_at):
        raise Conflict(current["event_at"].isoformat() if current else None)
    if current and current["source"] != item.source:
        return "external"
    if current and current["event_at"] >= item.event_at:
        return "late"
    owner = conn.execute(
        """SELECT source FROM complexes WHERE org=%s AND id=%s
      UNION SELECT source FROM buildings WHERE org=%s AND id=%s
      UNION SELECT source FROM plan_heads WHERE org=%s AND project='catalog' AND type_id=%s""",
        (org, item.complex_id, org, item.building_id, org, item.type_id),
    ).fetchall()
    if any(entry["source"] != item.source for entry in owner):
        return "external"
    conn.execute(
        """INSERT INTO complexes(org,id,name,city,source,event_at) VALUES(%s,%s,%s,%s,%s,%s)
          ON CONFLICT(org,id) DO UPDATE SET name=excluded.name,city=excluded.city,event_at=excluded.event_at
          WHERE complexes.event_at<excluded.event_at""",
        (org, item.complex_id, item.complex, item.city, item.source, item.event_at),
    )
    conn.execute(
        """INSERT INTO buildings(org,id,complex_id,name,source,event_at) VALUES(%s,%s,%s,%s,%s,%s)
          ON CONFLICT(org,id) DO UPDATE SET name=excluded.name,complex_id=excluded.complex_id,event_at=excluded.event_at
          WHERE buildings.event_at<excluded.event_at""",
        (org, item.building_id, item.complex_id, item.building, item.source, item.event_at),
    )
    draft = uid()
    created = conn.execute(
        """INSERT INTO plan_heads(org,project,type_id,current_id,source,event_at)
        VALUES(%s,'catalog',%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING type_id""",
        (org, item.type_id, draft, item.source, item.event_at),
    ).fetchone()
    if created:
        plan = PlanRevision(
            id=draft, type_id=item.type_id, title="План " + item.type_id, rooms=(), source="partner"
        )
        conn.execute(
            """INSERT INTO plan_revisions(org,project,id,type_id,body,author)
           SELECT org,id,%s,%s,%s,owner_id FROM projects WHERE org=%s AND id='catalog'""",
            (draft, item.type_id, json_value(plan), org),
        )
    else:
        conn.execute(
            """UPDATE plan_heads SET event_at=greatest(event_at,%s)
          WHERE org=%s AND project='catalog' AND type_id=%s""",
            (item.event_at, org, item.type_id),
        )
    conn.execute(
        """INSERT INTO units(org,id,building_id,type_id,rooms,floor,price,source,status,event_at)
     VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(org,id) DO UPDATE SET
     building_id=excluded.building_id,type_id=excluded.type_id,rooms=excluded.rooms,
     floor=excluded.floor,price=excluded.price,status=excluded.status,event_at=excluded.event_at,received_at=now()""",
        (
            org,
            item.unit_id,
            item.building_id,
            item.type_id,
            item.rooms,
            item.floor,
            item.price,
            item.source,
            item.status,
            item.event_at,
        ),
    )
    return "applied"


class PgStock:
    def __init__(self, db: Database):
        self.db = db

    def preview(self, scope: Scope, report: Preview, valid: list[tuple[int, StockRow]]) -> None:
        with self.db.transaction() as conn:
            staff(conn, scope)
            content = {"rows": [(i, item.model_dump(mode="json")) for i, item in valid]}
            save_batch(
                conn,
                scope,
                report.id,
                "csv",
                content,
                report.model_dump(mode="json", by_alias=True),
                datetime.now(UTC),
            )
            for invalid in report.errors:
                issue(conn, scope, report.id, invalid)
            audit(conn, scope, "import.preview", report.id)

    def report(self, scope: Scope, identifier: str) -> Preview:
        with self.db.transaction() as conn:
            staff(conn, scope)
            row = conn.execute(
                "SELECT preview FROM catalog_batches WHERE org=%s AND id=%s AND kind='csv'",
                (scope.org, identifier),
            ).fetchone()
            if not row:
                raise Missing("Импорт не найден")
            return Preview.model_validate(row["preview"])

    def confirm(self, scope: Scope, identifier: str) -> str:
        with self.db.transaction() as conn:
            staff(conn, scope)
            return start_batch(conn, scope, identifier)

    def pending(self, job: Job) -> list[tuple[int, StockRow]]:
        with self.db.transaction() as conn:
            lock_lease(conn, job)
            staff(conn, job.scope)
            row = conn.execute(
                "SELECT payload FROM catalog_batches WHERE org=%s AND job=%s AND kind='csv'",
                (job.scope.org, job.id),
            ).fetchone()
            if not row:
                raise Missing("Файл не найден")
            return [
                (index, StockRow.model_validate(item)) for index, item in row["payload"]["rows"]
            ]

    def apply(
        self,
        scope: Scope,
        rows: list[tuple[int, StockRow]],
        job: Job | None = None,
        previous_at: datetime | None = None,
        *,
        create_only: bool = False,
    ) -> Applied:
        with self.db.transaction() as conn:
            if job:
                lock_lease(conn, job)
            lock_org(conn, scope)
            if job:
                previous = conn.execute(
                    "SELECT result FROM catalog_batches WHERE org=%s AND job=%s",
                    (scope.org, job.id),
                ).fetchone()
                if previous and previous["result"]:
                    return Applied.model_validate(previous["result"])
            changed, late = 0, 0
            errors = []
            for number, item in rows:
                if create_only:
                    validate_new(conn, scope.org, item)
                outcome = upsert(conn, scope.org, item, previous_at)
                if create_only and outcome != "applied":
                    raise BadInput(
                        "source", "Эти коды принадлежат другому источнику. Укажите новые коды."
                    )
                if outcome == "applied":
                    changed += 1
                elif outcome == "late":
                    late += 1
                else:
                    problem = RowIssue(
                        row=number, reason="Неверный источник идентификатора", field="source"
                    )
                    errors.append(problem)
                    issue(conn, scope, job.payload["batch"] if job else None, problem)
                conn.execute(
                    """INSERT INTO stock_events(org,source,unit_id,occurred_at,version,payload,outcome)
                  VALUES(%s,%s,%s,%s,1,%s,%s) ON CONFLICT DO NOTHING""",
                    (
                        scope.org,
                        item.source,
                        item.unit_id,
                        item.event_at,
                        json_value(item),
                        outcome,
                    ),
                )
            if changed:
                revise_stock(conn, scope.org)
            result = Applied(applied=changed, ignored=late, errors=tuple(errors))
            if job:
                finish_batch(conn, job, result.model_dump(mode="json", by_alias=True))
            else:
                audit(conn, scope, "inventory.apply", str(changed))
            return result

    def inventory(self, scope: Scope, data: Inventory) -> str:
        with self.db.transaction() as conn:
            lock_org(conn, scope)
            saved = conn.execute(
                """SELECT payload,job FROM catalog_batches WHERE org=%s AND kind='snapshot'
              AND payload->>'source'=%s AND occurred_at=%s""",
                (scope.org, data.source, data.as_of),
            ).fetchone()
            if saved:
                if Inventory.model_validate(saved["payload"]) != data:
                    raise Conflict(saved["job"])
                return str(saved["job"])
            key = uid()
            save_batch(
                conn,
                scope,
                key,
                "snapshot",
                data.model_dump(mode="json"),
                {"count": len(data.available)},
                data.as_of,
            )
            job = start_batch(conn, scope, key)
            conn.execute(
                """UPDATE jobs SET ready_at=(date_trunc('day',now() AT TIME ZONE 'UTC')+interval '25 hours') AT TIME ZONE 'UTC' WHERE id=%s""",
                (job,),
            )
            return job

    def accelerate(self, scope: Scope, identifier: str) -> None:
        with self.db.transaction() as conn:
            staff(conn, scope)
            if not conn.execute(
                """UPDATE jobs SET ready_at=now() WHERE id=%s AND org=%s AND kind='resync' AND state='pending' RETURNING id""",
                (identifier, scope.org),
            ).fetchone():
                raise Missing("Сверка уже началась или отсутствует")
            audit(conn, scope, "inventory.early", identifier)

    def reconcile(self, job: Job) -> dict:
        scope = job.scope
        with self.db.transaction() as conn:
            lock_lease(conn, job)
            lock_org(conn, scope)
            row = conn.execute(
                """SELECT payload,result FROM catalog_batches WHERE org=%s AND job=%s AND kind='snapshot'""",
                (scope.org, job.id),
            ).fetchone()
            if not row:
                raise Missing("Нет снимка")
            if row["result"]:
                return dict(row["result"])
            snapshot = Inventory.model_validate(row["payload"])
            identifiers = list(snapshot.available)
            missing = conn.execute(
                """UPDATE units SET status='missing',event_at=%s,received_at=now()
              WHERE org=%s AND source=%s AND event_at<%s AND status='available' AND NOT(id=ANY(%s))
              RETURNING id""",
                (snapshot.as_of, scope.org, snapshot.source, snapshot.as_of, identifiers),
            ).fetchall()
            known = conn.execute(
                """SELECT id,status,event_at FROM units WHERE org=%s AND source=%s AND id=ANY(%s)""",
                (scope.org, snapshot.source, identifiers),
            ).fetchall()
            seen = {
                unit["id"]
                for unit in known
                if unit["status"] == "available" or unit["event_at"] >= snapshot.as_of
            }
            unknown = sorted(set(identifiers) - seen)
            refreshed = conn.execute(
                """UPDATE units SET event_at=%s,received_at=now() WHERE org=%s AND source=%s AND event_at<%s AND id=ANY(%s) AND status='available'""",
                (snapshot.as_of, scope.org, snapshot.source, snapshot.as_of, identifiers),
            )
            if missing or refreshed.rowcount:
                revise_stock(conn, scope.org)
            differences = sorted(entry["id"] for entry in missing) + unknown
            if differences:
                conn.execute(
                    """INSERT INTO catalog_issues(org,id,batch,row_no,detail,assignee)
                  SELECT %s,gen_random_uuid()::text,%s,n,'Расхождение остатка '||external_id,%s
                  FROM unnest(%s::text[]) WITH ORDINALITY AS t(external_id,n)""",
                    (scope.org, job.payload["batch"], scope.actor, differences),
                )
            result = {
                "missing": len(missing),
                "unconfirmed": len(unknown),
                "available": sum(unit["status"] == "available" for unit in known),
            }
            finish_batch(conn, job, result)
            return result

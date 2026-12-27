import json
from hashlib import sha256

from spacefit.domain.billing import Quote
from spacefit.domain.catalog import Tariff
from spacefit.domain.search import Job, Scope, SearchQuery
from spacefit.repository.db import Connection
from spacefit.service.errors import BadInput, Conflict, Forbidden, Missing


def available(conn: Connection, scope: Scope) -> tuple[int, int]:
    row = conn.execute(
        """SELECT
        coalesce((SELECT sum(units) FROM ledger WHERE org=%s AND account=%s AND kind<>'plan'),0) AS balance,
        (SELECT count(*) FROM meter_holds WHERE org=%s AND account=%s AND kind='comparison') AS reserved""",
        (scope.org, scope.actor, scope.org, scope.actor),
    ).fetchone()
    assert row
    return row["balance"] - row["reserved"], row["reserved"]


def quote(conn: Connection, scope: Scope, query: SearchQuery, lock: bool = False) -> Quote:
    if not query.plan_revisions or scope.project == "catalog":
        return Quote()
    keys = scope.org, scope.project
    org = conn.execute(
        "SELECT channels->>'payment' AS channel FROM organizations WHERE id=%s FOR SHARE",
        (scope.org,),
    ).fetchone()
    revisions = sorted(set(query.plan_revisions))
    plans = conn.execute(
        """WITH RECURSIVE lineage AS (
          SELECT id,parent_id,asset_id FROM plan_revisions WHERE org=%s AND project=%s AND id=ANY(%s)
          UNION
          SELECT p.id,p.parent_id,p.asset_id FROM plan_revisions p JOIN lineage h ON p.id=h.parent_id
          WHERE p.org=%s AND p.project=%s
        ) SELECT count(*) FILTER(WHERE id=ANY(%s)) AS total, bool_or(asset_id IS NOT NULL) AS uploaded FROM lineage""",
        (*keys, revisions, *keys, revisions),
    ).fetchone()
    if not plans or plans["total"] != len(revisions):
        raise Missing("План недоступен")
    if not org or not org["channel"] or not plans["uploaded"]:
        return Quote()
    furniture = conn.execute(
        "SELECT body->'items' AS items FROM furniture WHERE org=%s AND project=%s AND id=%s",
        (*keys, query.furniture_revision),
    ).fetchone()
    if not furniture:
        raise Missing("Сначала сохраните набор мебели")
    if lock:
        person = conn.execute(
            "SELECT verified_at FROM people WHERE id=%s FOR UPDATE", (scope.actor,)
        ).fetchone()
        if not person or not person["verified_at"]:
            raise Forbidden("Для расходования пакета войдите по почте")
    shape = {
        "project": scope.project,
        "plans": revisions,
        "items": sorted(furniture["items"], key=lambda item: item["id"]),
        "route": query.route.model_dump(),
        "preferences": sorted(pref.model_dump_json() for pref in query.preferences),
    }
    digest = sha256(json.dumps(shape, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    prior = conn.execute(
        """SELECT EXISTS(SELECT 1 FROM ledger WHERE org=%s AND account=%s AND kind='comparison' AND operation=%s) AS paid,
        (SELECT job FROM meter_holds WHERE org=%s AND account=%s AND kind='comparison' AND operation=%s) AS pending""",
        (scope.org, scope.actor, digest, scope.org, scope.actor, digest),
    ).fetchone()
    assert prior
    credits, reserved = available(conn, scope)
    return Quote(
        operation=digest,
        units=0 if prior["paid"] or prior["pending"] else 1,
        credits=credits,
        reserved=reserved,
        pending=prior["pending"],
    )


def hold_comparison(
    conn: Connection, scope: Scope, charge: Quote, acceptance: str | None, job: str
) -> None:
    if charge.units == 0:
        return
    if charge.operation != acceptance:
        raise BadInput("comparison", "Подтвердите расход одного сравнения")
    if charge.credits < 1:
        raise BadInput("credits", "Сравнения закончились. Пополните пакет в профиле.")
    conn.execute(
        """INSERT INTO meter_holds(org,account,kind,operation,job) VALUES(%s,%s,'comparison',%s,%s)""",
        (scope.org, scope.actor, charge.operation, job),
    )


def plan_count(conn: Connection, org: str) -> tuple[int, int]:
    row = conn.execute(
        """SELECT
        (SELECT count(*) FROM ledger WHERE org=%s AND kind='plan' AND period=date_trunc('month',now() AT TIME ZONE 'UTC')::date) AS used,
        (SELECT count(*) FROM meter_holds WHERE org=%s AND kind='plan' AND period=date_trunc('month',now() AT TIME ZONE 'UTC')::date) AS reserved""",
        (org, org),
    ).fetchone()
    assert row
    return row["used"], row["reserved"]


def hold_plan(conn: Connection, scope: Scope, operation: str, job: str) -> None:
    row = conn.execute(
        "SELECT tariff FROM organizations WHERE id=%s FOR UPDATE", (scope.org,)
    ).fetchone()
    if not row:
        raise Missing("Организация не найдена")
    keys = scope.org, operation
    earlier = conn.execute(
        """SELECT EXISTS (SELECT 1 FROM ledger WHERE org=%s AND kind='plan' AND operation=%s) AS counted,
        (SELECT job FROM meter_holds WHERE org=%s AND kind='plan' AND operation=%s) AS pending""",
        (*keys, *keys),
    ).fetchone()
    assert earlier
    if earlier["counted"]:
        return
    if earlier["pending"]:
        raise Conflict(earlier["pending"])
    used, reserved = plan_count(conn, scope.org)
    if used + reserved >= Tariff.model_validate(row["tariff"]).plan_limit:
        raise BadInput(
            "planLimit", "Исчерпан месячный объём распознавания каталога. Доступен ручной ввод."
        )
    conn.execute(
        "INSERT INTO meter_holds(org,account,kind,operation,job) VALUES(%s,%s,'plan',%s,%s)",
        (scope.org, scope.org, operation, job),
    )


def settle(conn: Connection, job: Job) -> None:
    reservation = conn.execute(
        "DELETE FROM meter_holds WHERE org=%s AND job=%s RETURNING account,kind,operation,period",
        (job.scope.org, job.id),
    ).fetchone()
    if not reservation:
        return
    keys = job.scope.org, job.scope.project, job.id
    if reservation["kind"] == "plan":
        ready = conn.execute(
            """SELECT 1 FROM recognitions WHERE org=%s AND project=%s AND id=%s AND withdrawn_at IS NULL
            AND layer_hash IS NOT NULL AND lane IN ('primary','canary')""",
            keys,
        ).fetchone()
        change = 1
    else:
        ready = conn.execute(
            """SELECT s.id FROM searches s JOIN layouts l ON (l.org,l.project,l.search_id)=(s.org,s.project,s.id)
            WHERE s.org=%s AND s.project=%s AND s.id=%s GROUP BY s.org,s.project,s.id
            HAVING count(*)=s.total AND s.total>0 AND bool_and(NOT l.stale AND l.body->>'status' IN ('verified','conflict'))""",
            keys,
        ).fetchone()
        change = -1
    if ready:
        conn.execute(
            """INSERT INTO ledger(org,account,kind,operation,period,units) VALUES(%s,%s,%s,%s,%s,%s)""",
            (
                job.scope.org,
                reservation["account"],
                reservation["kind"],
                reservation["operation"],
                reservation["period"],
                change,
            ),
        )

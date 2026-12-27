from spacefit.domain.billing import Availability, Billing, StatementInput
from spacefit.domain.catalog import Tariff
from spacefit.domain.search import Scope
from spacefit.repository.db import Connection, audit, uid
from spacefit.repository.meter import plan_count
from spacefit.repository.orders import PgOrders
from spacefit.repository.staff import staff
from spacefit.service.errors import Conflict, Missing


def summary(conn: Connection, scope: Scope) -> Billing:
    staff(conn, scope, ("admin",))
    info = conn.execute(
        """SELECT tariff,date_trunc('month',now() AT TIME ZONE 'UTC')::date AS period
        FROM organizations WHERE id=%s FOR SHARE""",
        (scope.org,),
    ).fetchone()
    if not info:
        raise Missing("Профиль организации не найден")
    tariff = Tariff.model_validate(info["tariff"])
    rows = conn.execute(
        "SELECT id FROM complexes WHERE org=%s AND active ORDER BY id FOR SHARE", (scope.org,)
    ).fetchall()
    statements = conn.execute(
        """SELECT period,tariff,complexes,complex_month,onboarding,compute,storage,review,support,received,recorded_at
        FROM statements WHERE org=%s ORDER BY period DESC""",
        (scope.org,),
    ).fetchall()
    processed, reserved = plan_count(conn, scope.org)
    total = conn.execute(
        """SELECT count(*) AS searches FROM jobs j JOIN searches s USING(org,project,id)
        WHERE j.org=%s AND j.created_at>=(%s::date::timestamp AT TIME ZONE 'UTC')
        AND jsonb_array_length(s.query->'planRevisions')=0""",
        (scope.org, info["period"]),
    ).fetchone()
    assert total
    return Billing(
        period=info["period"],
        tariff=tariff.name,
        onboarding=0 if statements else tariff.onboarding,
        complex_month=tariff.complex_month,
        complexes=tuple(r["id"] for r in rows),
        plan_limit=tariff.plan_limit,
        processed=processed,
        reserved=reserved,
        searches=total["searches"],
        statements=statements,
    )


class PgBilling(PgOrders):
    def change_complex(self, scope: Scope, identifier: str, body: Availability) -> str:
        with self.db.transaction() as conn:
            staff(conn, scope, ("admin",))
            current = conn.execute(
                "SELECT catalog_revision FROM organizations WHERE id=%s FOR UPDATE", (scope.org,)
            ).fetchone()
            if not current:
                raise Missing("Организация не найдена")
            if current["catalog_revision"] != body.expected:
                raise Conflict(current["catalog_revision"])
            if not conn.execute(
                "UPDATE complexes SET active=%s WHERE org=%s AND id=%s RETURNING id",
                (body.active, scope.org, identifier),
            ).fetchone():
                raise Missing("Неизвестный жилой комплекс")
            if not body.active:
                conn.execute(
                    "UPDATE trials SET stopped_at=now() WHERE org=%s AND complex_id=%s AND stopped_at IS NULL",
                    (scope.org, identifier),
                )
            revision = uid()
            conn.execute(
                "UPDATE organizations SET catalog_revision=%s WHERE id=%s", (revision, scope.org)
            )
            audit(conn, scope, "complex.enable" if body.active else "complex.stop", identifier)
            return revision

    def billing(self, scope: Scope) -> Billing:
        with self.db.transaction() as conn:
            return summary(conn, scope)

    def record(self, scope: Scope, request: StatementInput) -> None:
        with self.db.transaction() as conn:
            report = summary(conn, scope)
            previous = next((m for m in report.statements if m.period == request.period), None)
            if previous:
                if previous.model_dump(exclude={"recorded_at"}) == request.model_dump():
                    return
                raise Conflict(request.period.isoformat())
            for key in ("period", "tariff", "complexes", "onboarding", "complex_month"):
                if getattr(report, key) != getattr(request, key):
                    raise Conflict(report.period.isoformat())
            if not conn.execute(
                """INSERT INTO statements(org,actor,period,tariff,complexes,onboarding,complex_month,compute,storage,review,support,received)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING period""",
                (
                    scope.org,
                    scope.actor,
                    request.period,
                    request.tariff,
                    list(request.complexes),
                    request.onboarding,
                    request.complex_month,
                    request.compute,
                    request.storage,
                    request.review,
                    request.support,
                    request.received,
                ),
            ).fetchone():
                raise Conflict(request.period.isoformat())
            audit(conn, scope, "billing.record", request.period.isoformat())

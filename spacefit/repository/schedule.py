from datetime import UTC, datetime, timedelta

from psycopg.errors import UniqueViolation

from spacefit.domain.calendar import INBOX, Calendar
from spacefit.domain.search import Scope
from spacefit.domain.visits import Assignment, Representative
from spacefit.repository.db import Connection, audit
from spacefit.repository.staff import staff
from spacefit.service.errors import BadInput, Conflict, Forbidden, Missing


def taken(
    conn: Connection, org: str, unit: str, calendar: Calendar, now: datetime
) -> dict[datetime, int]:
    limit = calendar.booking.capacity
    occupied = conn.execute(
        """SELECT appointment_at,bool_or(unit_id=%s) AS occupied,count(*) AS total FROM leads
        WHERE org=%s AND erased_at IS NULL AND (unit_id=%s OR %s::integer IS NOT NULL)
        AND stage IN ('requested','confirm_stock','confirmed')
        AND appointment_at BETWEEN %s AND %s GROUP BY appointment_at""",
        (
            unit,
            org,
            unit,
            limit,
            now - timedelta(minutes=30),
            now + timedelta(days=calendar.booking.days_ahead, minutes=30),
        ),
    ).fetchall()
    return {
        row["appointment_at"]: (limit or 1) if row["occupied"] else row["total"] for row in occupied
    }


def reserve(conn: Connection, org: str, unit: str, calendar: Calendar, when: datetime) -> None:
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ("visit/" + org,))
    row = conn.execute(
        """SELECT bool_or(unit_id=%s) AS occupied,count(*) AS total FROM leads
        WHERE org=%s AND erased_at IS NULL AND stage IN ('requested','confirm_stock','confirmed')
        AND appointment_at>%s AND appointment_at<%s""",
        (unit, org, when - timedelta(minutes=30), when + timedelta(minutes=30)),
    ).fetchone()
    assert row
    if row["occupied"] or (calendar.booking.capacity and row["total"] >= calendar.booking.capacity):
        raise BadInput("appointmentAt", "Это время уже занято. Выберите другое.")


def team(conn: Connection, org: str) -> tuple[Representative, ...]:
    rows = conn.execute(
        """SELECT r.actor,p.email FROM org_roles r JOIN people p ON p.id=r.actor
        WHERE r.org=%s AND r.role IN ('admin','sales') AND p.verified_at IS NOT NULL
        AND p.email IS NOT NULL ORDER BY p.email""",
        (org,),
    ).fetchall()
    return tuple(Representative.model_validate(row) for row in rows)


def assign(conn: Connection, scope: Scope, identifier: str, body: Assignment) -> None:
    conn.execute("SELECT id FROM organizations WHERE id=%s FOR SHARE", (scope.org,))
    role = staff(conn, scope, ("sales", "admin"))
    row = conn.execute(
        """SELECT assignee,assignment,stage,revision,channel,appointment_at FROM leads
        WHERE org=%s AND id=%s AND erased_at IS NULL FOR UPDATE""",
        (scope.org, identifier),
    ).fetchone()
    if not row:
        raise Missing("Заявка недоступна")
    if row["channel"] != INBOX:
        raise BadInput("actor", "Ответственного для этой встречи выбирают в CRM")
    if (
        row["assignment"] != body.expected
        or row["revision"] != body.revision
        or row["stage"] not in ("requested", "confirm_stock", "confirmed")
    ):
        raise Conflict(str(row["assignment"]))
    if role != "admin" and (
        row["assignee"] not in (None, scope.actor) or body.actor not in (None, scope.actor)
    ):
        raise Forbidden("Менеджер может брать и возвращать только свои заявки")
    if row["assignee"] == body.actor:
        return
    if body.actor:
        person = conn.execute(
            """SELECT r.actor FROM org_roles r JOIN people p ON r.actor=p.id
             WHERE r.org=%s AND r.actor=%s AND r.role IN ('admin','sales') AND p.verified_at IS NOT NULL
             AND p.email IS NOT NULL FOR SHARE OF r""",
            (scope.org, body.actor),
        ).fetchone()
        if not person:
            raise BadInput("actor", "Выберите действующего сотрудника отдела продаж")
        conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            ("manager/" + scope.org + "/" + body.actor,),
        )
        moment = row["appointment_at"].astimezone(UTC)
        if conn.execute(
            """SELECT 1 FROM leads WHERE org=%s AND assignee=%s AND erased_at IS NULL
            AND stage IN ('requested','confirm_stock','confirmed') AND appointment_at>%s AND appointment_at<%s""",
            (scope.org, body.actor, moment - timedelta(minutes=30), moment + timedelta(minutes=30)),
        ).fetchone():
            raise BadInput("actor", "У сотрудника уже есть показ в это время")
    try:
        conn.execute(
            """UPDATE leads SET assignee=%s,assignment=assignment+1
             WHERE org=%s AND id=%s""",
            (body.actor, scope.org, identifier),
        )
    except UniqueViolation:
        raise BadInput("actor", "У сотрудника уже есть показ в это время") from None
    audit(conn, scope, "visit.assign" if body.actor else "visit.release", identifier)

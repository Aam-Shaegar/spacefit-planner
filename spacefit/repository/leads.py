import hmac
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from spacefit.domain.calendar import INBOX, Calendar, Slots
from spacefit.domain.company import Experience
from spacefit.domain.search import Scope
from spacefit.domain.views import SessionInfo, Snapshot
from spacefit.domain.visits import (
    Assignment,
    Contact,
    Decision,
    Lead,
    Outcome,
    Sale,
    SalesPage,
    SalesQuery,
    Submission,
)
from spacefit.domain.widget import Choice
from spacefit.repository import schedule as office
from spacefit.repository.db import Connection, access, audit, uid
from spacefit.repository.delivery import PgDelivery, emit
from spacefit.repository.identity import fingerprint
from spacefit.repository.notices import schedule, withdraw_notices
from spacefit.repository.search import snapshot
from spacefit.repository.staff import staff
from spacefit.repository.widget import check_choice
from spacefit.service.errors import BadInput, Conflict, Forbidden, Missing, Unavailable

LEAD_FIELDS = f"""(l.channel='{INBOX}') AS internal,l.updates,l.visit_zone AS time_zone,l.id,l.unit_id,l.plan_id,l.layout_id,l.appointment_at,l.stage,l.revision,l.created_at,
 CASE WHEN e.delivered_at IS NOT NULL THEN 'complete' ELSE j.state END AS delivery"""

LEAD_SOURCE = """ FROM leads l JOIN lead_events a ON (a.org,a.lead_id,a.revision)=(l.org,l.id,l.revision)
 JOIN events e ON (e.org,e.id)=(a.org,a.event_id) LEFT JOIN jobs j ON j.id=a.job"""


SALE_FIELDS = (
    LEAD_FIELDS
    + """,l.email,e.delivered_at,l.crm_id,l.minutes,l.complaint,l.operator,l.assignee,l.assignment,
    (SELECT p.email FROM org_roles r JOIN people p ON p.id=r.actor WHERE r.org=l.org AND r.actor=l.assignee
     AND r.role IN ('admin','sales') AND p.verified_at IS NOT NULL) AS assignee_email,
    c.name || ' · ' || b.name AS building,u.floor,
    coalesce(j.attempt,0) AS attempts,
    (SELECT n.state FROM visit_notices n WHERE (n.org,n.lead_id,n.stage)=(l.org,l.id,l.stage)
    AND n.audience='buyer') AS buyer_notice,
    (SELECT n.state FROM visit_notices n WHERE (n.org,n.lead_id,n.stage)=(l.org,l.id,l.stage)
    AND n.audience='desk') AS desk_notice,
    EXISTS(SELECT 1 FROM shares s WHERE s.org=l.org AND s.id=l.share_id
    AND s.expires_at>now() AND s.revoked_at IS NULL) AS can_view"""
)
SALE_SOURCE = (
    LEAD_SOURCE
    + """ JOIN units u ON (u.org,u.id)=(l.org,l.unit_id)
    JOIN buildings b ON (b.org,b.id)=(u.org,u.building_id)
    JOIN complexes c ON (c.org,c.id)=(b.org,b.complex_id)
    WHERE l.org=%s AND l.erased_at IS NULL"""
)
SALE_GROUPS = {
    "all": "true",
    "waiting": "l.stage IN ('requested','confirm_stock')",
    "confirmed": "l.stage='confirmed'",
    "completed": "l.stage IN ('visited','cancelled','missed')",
    "failed": """((j.state='failed' AND e.delivered_at IS NULL) OR EXISTS (
        SELECT 1 FROM visit_notices n WHERE (n.org,n.lead_id,n.stage)=(l.org,l.id,l.stage) AND n.state='failed'))""",
}


def read_lead(conn: Connection, org: str, identifier: str) -> Lead:
    row = conn.execute(
        "SELECT " + LEAD_FIELDS + LEAD_SOURCE + " WHERE l.org=%s AND l.id=%s", (org, identifier)
    ).fetchone()
    if not row:
        raise Missing("Заявка не найдена")
    return Lead.model_validate(row)


def proof(conn: Connection, scope: Scope, body: Submission) -> datetime:
    address = body.email.casefold()
    if body.confirmation:
        record = conn.execute(
            """DELETE FROM email_codes WHERE org=%s AND project=%s AND actor=%s AND id=%s
            AND email=%s AND expires_at>now() AND verified_at IS NOT NULL RETURNING verified_at""",
            (scope.org, scope.project, scope.actor, body.confirmation, address),
        ).fetchone()
    else:
        record = conn.execute(
            "SELECT verified_at FROM people WHERE id=%s AND email=%s AND verified_at IS NOT NULL",
            (scope.actor, address),
        ).fetchone()
    if not record:
        raise Forbidden("Подтвердите адрес для этой заявки")
    return record["verified_at"]


def advance(
    conn: Connection,
    scope: Scope,
    identifier: str,
    decision: Decision,
    buyer: bool = False,
    external: Outcome | None = None,
    channel: str | None = None,
    manager: bool = False,
) -> str:
    row = conn.execute(
        """SELECT * FROM leads WHERE org=%s AND id=%s AND erased_at IS NULL FOR UPDATE""",
        (scope.org, identifier),
    ).fetchone()
    if not row:
        raise Missing("Заявка недоступна")
    if manager and row["assignee"] not in (None, scope.actor):
        raise Forbidden("За эту заявку отвечает другой сотрудник")
    if buyer and (
        row["actor"] != scope.actor
        or row["project"] != scope.project
        or decision.stage != "cancelled"
    ):
        raise Forbidden("Можно отменить только свою встречу")
    occurred = datetime.now(UTC)
    if external:
        if not channel or row["channel"] != channel or row["crm_id"] != external.appointment_id:
            raise Forbidden("Проверьте интеграцию и идентификатор встречи")
        seen = conn.execute(
            "SELECT lead_id,event_id,external_hash FROM lead_events WHERE org=%s AND external_id=%s",
            (scope.org, channel + "/" + external.event_id),
        ).fetchone()
        if seen:
            if seen["lead_id"] != identifier or seen["external_hash"] != fingerprint(
                external.model_dump_json()
            ):
                raise Conflict(identifier)
            return str(seen["event_id"])
        if external.occurred_at < row["changed_at"] or external.occurred_at > occurred + timedelta(
            minutes=5
        ):
            raise BadInput("occurredAt", "Неверное время события встречи")
        occurred = external.occurred_at
    if row["revision"] != decision.expected or not decision.accepts(row["stage"]):
        raise Conflict(str(row["revision"]))
    if decision.stage == "confirmed" and row["stage"] != "confirmed":
        unit = conn.execute(
            """SELECT u.event_at, h.published_id FROM units u JOIN plan_heads h USING(org,project,type_id)
            JOIN buildings b ON (b.org,b.id)=(u.org,u.building_id) JOIN complexes c ON (c.org,c.id)=(b.org,b.complex_id)
            WHERE u.org=%s AND u.id=%s AND u.status='available' AND c.active FOR SHARE OF u,h,c""",
            (scope.org, row["unit_id"]),
        ).fetchone()
        if not unit or unit["published_id"] != row["plan_id"]:
            raise BadInput("unitId", "Проверьте актуальную квартиру и план")
        if (
            row["stage"] == "confirm_stock" or unit["event_at"] < occurred - timedelta(days=1)
        ) and not decision.stock_confirmed:
            raise BadInput("stockConfirmed", "Сначала проверьте наличие у источника")
    if decision.stage in {"visited", "missed"} and row["appointment_at"] > occurred:
        raise BadInput("stage", "Время просмотра ещё не наступило")
    changed = conn.execute(
        """UPDATE leads SET stage=%s,revision=revision+1,changed_at=%s,
        operator=coalesce(%s,operator),minutes=%s,complaint=complaint OR %s,
        stock_checked_at=CASE WHEN %s THEN %s::timestamptz ELSE stock_checked_at END,
        crm_visit_at=CASE WHEN %s THEN coalesce(crm_visit_at,%s) ELSE crm_visit_at END
        WHERE org=%s AND id=%s RETURNING *""",
        (
            decision.stage,
            occurred,
            None if buyer or external else scope.actor,
            row["minutes"] if buyer else decision.minutes,
            False if buyer else decision.complaint,
            decision.stock_confirmed and decision.stage == "confirmed",
            occurred,
            bool(external and external.stage == "visited"),
            occurred,
            scope.org,
            identifier,
        ),
    ).fetchone()
    assert changed
    if decision.stage == "cancelled" and row["share_id"]:
        conn.execute(
            "UPDATE shares SET revoked_at=now() WHERE org=%s AND id=%s AND revoked_at IS NULL",
            (scope.org, row["share_id"]),
        )
    if row["stage"] != changed["stage"] and changed["channel"] == INBOX:
        schedule(conn, changed, calendar_for(conn, scope.org).booking, buyer=buyer)
    return emit(
        conn,
        scope,
        changed,
        channel + "/" + external.event_id if external and channel else None,
        fingerprint(external.model_dump_json()) if external else None,
    )


def calendar_for(conn: Connection, org: str) -> Calendar:
    row = conn.execute(
        """SELECT channels->>'crm' AS channel,settings_version,experience FROM organizations
        WHERE id=%s AND enabled FOR SHARE""",
        (org,),
    ).fetchone()
    if not row:
        raise Missing("Организация недоступна")
    profile = Experience.model_validate(row["experience"])
    return Calendar(
        channel=INBOX if profile.booking.internal else row["channel"],
        time_zone=profile.brand.time_zone,
        version=row["settings_version"],
        booking=profile.booking,
        title=profile.brand.title,
    )


class PgLeads(PgDelivery):
    def calendar(self, org: str) -> Calendar:
        with self.db.transaction() as conn:
            return calendar_for(conn, org)

    def slots(self, scope: Scope, info: SessionInfo, choice: Choice, channels: set[str]) -> Slots:
        with self.db.transaction() as conn:
            calendar = calendar_for(conn, scope.org)
            if calendar.channel not in channels:
                raise Unavailable("Запись на просмотр пока не подключена")
            unit = check_choice(conn, scope, choice, info)
            now = datetime.now(UTC)
            taken = office.taken(conn, scope.org, unit.id, calendar, now)
        times = calendar.booking.free(ZoneInfo(calendar.time_zone), now, taken)
        return Slots(
            version=calendar.version,
            internal=calendar.channel == INBOX,
            buyer_updates=calendar.booking.buyer_updates,
            time_zone=calendar.time_zone,
            times=times,
        )

    def challenge(self, scope: Scope, identifier: str, address: str, digest: str) -> None:
        with self.db.transaction() as conn:
            access(conn, scope, True, lock=True)
            keys = scope.org, scope.project, scope.actor
            conn.execute("DELETE FROM email_codes WHERE org=%s AND project=%s AND actor=%s", keys)
            conn.execute(
                """INSERT INTO email_codes(org,project,actor,id,email,digest,expires_at)
                VALUES(%s,%s,%s,%s,%s,%s,now()+interval '10 minutes')""",
                (*keys, identifier, address, digest),
            )

    def verify(self, scope: Scope, identifier: str, digest: str) -> Contact | None:
        with self.db.transaction() as conn:
            access(conn, scope, True)
            keys = scope.org, scope.project, scope.actor, identifier
            row = conn.execute(
                """UPDATE email_codes SET attempts=attempts+1 WHERE org=%s AND project=%s AND actor=%s AND id=%s
                AND attempts<5 AND expires_at>now() AND verified_at IS NULL RETURNING digest,email""",
                keys,
            ).fetchone()
            if not row or not hmac.compare_digest(row["digest"], digest):
                return None
            conn.execute(
                """UPDATE email_codes SET verified_at=now(),expires_at=now()+interval '15 minutes'
                WHERE org=%s AND project=%s AND actor=%s AND id=%s""",
                keys,
            )
            audit(conn, scope, "contact.verify", identifier)
            return Contact(id=identifier, email=row["email"])

    def submit(
        self,
        scope: Scope,
        info: SessionInfo,
        body: Submission,
        key: str,
        fingerprint_hash: str,
        identifier: str,
        grant: str,
        channels: set[str],
    ) -> Lead:
        with self.db.transaction() as conn:
            access(conn, scope, True, lock=True)
            keys = scope.org, scope.project, scope.actor
            previous = conn.execute(
                "SELECT id,request_hash FROM leads WHERE org=%s AND project=%s AND actor=%s AND request_key=%s",
                (*keys, key),
            ).fetchone()
            if previous:
                if previous["request_hash"] != fingerprint_hash:
                    raise Conflict(previous["id"])
                return read_lead(conn, scope.org, previous["id"])
            calendar = calendar_for(conn, scope.org)
            if body.settings_version is not None and body.settings_version != calendar.version:
                raise Conflict(str(calendar.version))
            if calendar.channel not in channels:
                raise Unavailable("Запись на просмотр пока не подключена")
            if calendar.channel == INBOX and body.settings_version is None:
                raise BadInput(
                    "settingsVersion", "Обновите расписание и подтвердите условия передачи данных"
                )
            if body.updates and not calendar.booking.buyer_updates:
                raise BadInput("updates", "Уведомления об изменениях записи отключены")
            if not calendar.booking.accepts(
                body.appointment_at, ZoneInfo(calendar.time_zone), datetime.now(UTC)
            ):
                raise BadInput(
                    "appointmentAt", "Запись на это время недоступна. Обновите расписание."
                )
            unit = check_choice(conn, scope, body, info)
            verified = proof(conn, scope, body)
            office.reserve(conn, scope.org, unit.id, calendar, body.appointment_at)
            share_id = None
            if body.layout_id:
                share_id = uid()
                conn.execute(
                    """INSERT INTO shares(org,project,id,digest,layout_id,unit_id,expires_at)
                    SELECT org,id,%s,%s,%s,%s,least(expires_at,now()+interval '72 hours') FROM projects WHERE org=%s AND id=%s""",
                    (
                        share_id,
                        fingerprint(grant),
                        body.layout_id,
                        unit.id,
                        scope.org,
                        scope.project,
                    ),
                )
            row = conn.execute(
                """INSERT INTO leads(org,project,actor,id,request_key,request_hash,participant,unit_id,plan_id,layout_id,share_id,
                channel,email,verified_at,consent_version,appointment_at,stage,visit_zone,company_version,updates)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT DO NOTHING RETURNING *""",
                (
                    *keys,
                    identifier,
                    key,
                    fingerprint_hash,
                    info.participant,
                    unit.id,
                    unit.plan_revision,
                    body.layout_id,
                    share_id,
                    calendar.channel,
                    body.email.casefold(),
                    verified,
                    body.consent_version,
                    body.appointment_at,
                    "confirm_stock" if unit.stale else "requested",
                    calendar.time_zone,
                    calendar.version,
                    body.updates,
                ),
            ).fetchone()
            if not row:
                raise BadInput("appointmentAt", "Это время уже занято. Выберите другое.")
            emit(conn, scope, row)
            schedule(conn, row, calendar.booking)
            return read_lead(conn, scope.org, identifier)

    def silence(self, scope: Scope, identifier: str) -> Lead:
        with self.db.transaction() as conn:
            access(conn, scope, True, lock=True)
            row = conn.execute(
                """SELECT updates FROM leads WHERE org=%s AND project=%s AND actor=%s AND id=%s
                AND erased_at IS NULL FOR UPDATE""",
                (scope.org, scope.project, scope.actor, identifier),
            ).fetchone()
            if not row:
                raise Missing("Заявка не найдена")
            if row["updates"]:
                conn.execute(
                    "UPDATE leads SET updates=false WHERE org=%s AND id=%s", (scope.org, identifier)
                )
                withdraw_notices(conn, scope.org, lead_id=identifier, buyers=True)
                audit(conn, scope, "notice.stop", identifier)
            return read_lead(conn, scope.org, identifier)

    def mine(self, scope: Scope) -> tuple[Lead, ...]:
        with self.db.transaction() as conn:
            access(conn, scope)
            rows = conn.execute(
                "SELECT "
                + LEAD_FIELDS
                + LEAD_SOURCE
                + """ WHERE l.org=%s AND l.project=%s AND l.actor=%s
                AND l.erased_at IS NULL ORDER BY l.created_at DESC LIMIT 100""",
                (scope.org, scope.project, scope.actor),
            ).fetchall()
            return tuple(Lead.model_validate(row) for row in rows)

    def board(self, scope: Scope) -> tuple[Sale, ...]:
        with self.db.transaction() as conn:
            staff(conn, scope, ("sales", "admin"))
            rows = conn.execute(
                "SELECT "
                + SALE_FIELDS
                + SALE_SOURCE
                + " ORDER BY coalesce("
                + SALE_GROUPS["failed"]
                + ",false) DESC,l.changed_at DESC,l.id LIMIT 500",
                (scope.org,),
            ).fetchall()
            return tuple(Sale.model_validate(row) for row in rows)

    def query(self, scope: Scope, filters: SalesQuery) -> SalesPage:
        with self.db.transaction() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            role = staff(conn, scope, ("sales", "admin"))
            source = SALE_SOURCE
            args: list[object] = [scope.org]
            if filters.assigned == "mine":
                source += " AND l.assignee=%s"
                args.append(scope.actor)
            if filters.assigned == "free":
                source += " AND l.assignee IS NULL AND l.channel=%s AND l.stage IN ('requested','confirm_stock','confirmed')"
                args.append(INBOX)
            if filters.day:
                source += " AND (l.appointment_at AT TIME ZONE l.visit_zone)::date=%s"
                args.append(filters.day)
            if filters.query:
                source += """ AND position(lower(%s) in lower(concat_ws(' ',l.id,l.unit_id,l.email,l.crm_id,c.name,b.name)))>0"""
                args.append(filters.query)
            totals = ", ".join(
                "count(*) FILTER(WHERE " + condition + ") AS " + group
                for group, condition in SALE_GROUPS.items()
                if group != "all"
            )
            stats = conn.execute("SELECT count(*) AS total," + totals + source, args).fetchone()
            assert stats
            overall = stats.pop("total")
            count = overall if filters.stage == "all" else stats[filters.stage]
            offset = min(filters.offset, max(0, (count - 1) // filters.limit * filters.limit))
            rows = conn.execute(
                "SELECT "
                + SALE_FIELDS
                + source
                + " AND "
                + SALE_GROUPS[filters.stage]
                + " ORDER BY coalesce("
                + SALE_GROUPS["failed"]
                + """,false) DESC,
                CASE WHEN l.stage IN ('requested','confirm_stock') THEN 0
                WHEN l.stage='confirmed' THEN 1 ELSE 2 END,
                CASE WHEN l.stage IN ('requested','confirm_stock','confirmed') THEN l.appointment_at END,
                l.changed_at DESC,l.id LIMIT %s OFFSET %s""",
                [*args, filters.limit, offset],
            ).fetchall()
            return SalesPage(
                team=office.team(conn, scope.org) if role == "admin" else (),
                viewer=scope.actor,
                rows=tuple(Sale.model_validate(row) for row in rows),
                total=count,
                offset=offset,
                **stats,
            )

    def assign(self, scope: Scope, identifier: str, body: Assignment) -> Sale:
        with self.db.transaction() as conn:
            office.assign(conn, scope, identifier, body)
            row = conn.execute(
                "SELECT " + SALE_FIELDS + SALE_SOURCE + " AND l.id=%s", (scope.org, identifier)
            ).fetchone()
            if not row:
                raise Missing("Заявка недоступна")
            return Sale.model_validate(row)

    def layout(self, scope: Scope, identifier: str) -> Snapshot:
        with self.db.transaction() as conn:
            staff(conn, scope, ("sales", "admin"))
            row = conn.execute(
                """SELECT l.layout_id,l.project,l.unit_id FROM leads l JOIN shares s ON l.share_id=s.id
                WHERE l.org=%s AND l.id=%s AND l.erased_at IS NULL AND s.revoked_at IS NULL AND s.expires_at>now()""",
                (scope.org, identifier),
            ).fetchone()
            if not row:
                raise Missing("Посетитель не передал план или срок доступа истёк")
            audit(conn, scope, "sale.view", identifier)
            view = snapshot(conn, scope.org, row["project"], row["layout_id"])
            return view.model_copy(
                update={"units": tuple(u for u in view.units if u.id == row["unit_id"])}
            )

    def decide(
        self, scope: Scope, identifier: str, decision: Decision, buyer: bool = False
    ) -> Lead:
        with self.db.transaction() as conn:
            manager = False
            if buyer:
                access(conn, scope, True)
            else:
                manager = staff(conn, scope, ("sales", "admin")) == "sales"
            advance(conn, scope, identifier, decision, buyer, manager=manager)
            return read_lead(conn, scope.org, identifier)

    def record(self, org: str, channel: str, outcome: Outcome) -> str:
        with self.db.transaction() as conn:
            if not conn.execute(
                "SELECT 1 FROM organizations WHERE id=%s AND enabled AND channels->>'crm'=%s",
                (org, channel),
            ).fetchone():
                raise Forbidden("Канал отозван")
            scope = Scope(org=org, project="catalog", actor="crm")
            return advance(conn, scope, outcome.lead_id, outcome, external=outcome, channel=channel)

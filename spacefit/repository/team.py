from secrets import compare_digest

from spacefit.domain.search import Scope
from spacefit.domain.team import NewMember, Ticket
from spacefit.domain.views import SessionInfo
from spacefit.repository.db import Connection, Database, audit, uid
from spacefit.repository.identity import fingerprint
from spacefit.repository.staff import grant, staff
from spacefit.service.errors import BadInput, Conflict, Forbidden, Missing


def lock_org(conn: Connection, org: str) -> None:
    if not conn.execute(
        "SELECT id FROM organizations WHERE id=%s AND enabled FOR UPDATE", (org,)
    ).fetchone():
        raise Missing("Организация отключена")


def require_empty(conn: Connection, org: str) -> None:
    if conn.execute("SELECT 1 FROM org_roles WHERE org=%s AND role='admin'", (org,)).fetchone():
        raise Conflict(None)


def ticket_for(conn: Connection, info: SessionInfo, session: str, code: str) -> str:
    row = conn.execute(
        """SELECT i.id,i.digest,s.created_at>now()-interval '15 minutes' AS fresh
    FROM staff_invites i JOIN sessions s ON s.org=i.org
    JOIN people p ON p.id=s.actor AND p.email=i.email
    WHERE i.org=%s AND s.actor=%s AND s.digest=%s AND s.widget_complex IS NULL
    AND s.expires_at>now() AND p.verified_at IS NOT NULL AND i.expires_at>now()
    AND NOT EXISTS(SELECT 1 FROM org_roles WHERE org=s.org AND actor=s.actor)""",
        (info.org, info.actor, fingerprint(session)),
    ).fetchone()
    if not row or not compare_digest(row["digest"], fingerprint(code)):
        raise Forbidden("Проверьте код приглашения и срок действия")
    if not row["fresh"]:
        raise Forbidden("Для подключения сотрудника заново войдите по ссылке из письма")
    return str(row["id"])


def active(conn: Connection, info: SessionInfo, session: str, key: str) -> dict:
    row = conn.execute(
        """SELECT i.issuer,i.role,i.email,i.sealed
    FROM staff_invites i JOIN sessions s ON i.org=s.org AND i.enrolling_session=s.digest
    JOIN people p ON p.id=s.actor AND p.email=i.email AND p.verified_at IS NOT NULL
    WHERE i.org=%s AND i.id=%s AND s.actor=%s AND s.digest=%s AND s.widget_complex IS NULL
    AND s.expires_at>now() AND i.expires_at>now() AND i.setup_until>now()
    AND NOT EXISTS(SELECT 1 FROM org_roles WHERE org=s.org AND actor=s.actor)
    FOR UPDATE OF i,s""",
        (info.org, key, info.actor, fingerprint(session)),
    ).fetchone()
    if not row:
        raise Forbidden("Начните подключение заново в этом браузере")
    return row


class PgTeam:
    def __init__(self, db: Database):
        self.db = db

    def first(self, org: str, email: str, code: str, *, recover: bool = False) -> None:
        with self.db.transaction() as conn:
            lock_org(conn, org)
            if recover:
                if not conn.execute(
                    """SELECT 1 FROM org_roles r JOIN people p ON p.id=r.actor
                WHERE r.org=%s AND p.email=%s AND r.role='admin' AND p.verified_at IS NOT NULL""",
                    (org, email.casefold()),
                ).fetchone():
                    raise Conflict(None)
                actor = grant(conn, org, email, None)
                conn.execute("DELETE FROM sessions WHERE org=%s AND actor=%s", (org, actor))
                conn.execute(
                    "DELETE FROM challenges WHERE org=%s AND (actor=%s OR email=%s)",
                    (org, actor, email.casefold()),
                )
            require_empty(conn, org)
            conn.execute("DELETE FROM staff_invites WHERE org=%s AND issuer IS NULL", (org,))
            if conn.execute(
                """SELECT 1 FROM org_roles r JOIN people p ON p.id=r.actor
            WHERE r.org=%s AND p.email=%s""",
                (org, email.casefold()),
            ).fetchone():
                raise Conflict(None)
            key = uid()
            conn.execute(
                """INSERT INTO staff_invites(org,id,email,role,digest)
            VALUES(%s,%s,%s,'admin',%s)""",
                (org, key, email.casefold(), fingerprint(code)),
            )
            owner = conn.execute(
                "SELECT owner_id FROM projects WHERE org=%s AND id='catalog'", (org,)
            ).fetchone()
            if owner:
                audit(
                    conn,
                    Scope(org=org, project="catalog", actor=owner["owner_id"]),
                    "staff.recover" if recover else "staff.first",
                    key,
                )

    def pending(self, scope: Scope) -> tuple[Ticket, ...]:
        with self.db.transaction() as conn:
            staff(conn, scope, ("admin",))
            rows = conn.execute(
                """SELECT id,email,role,expires_at FROM staff_invites
            WHERE org=%s AND expires_at>now() ORDER BY expires_at DESC""",
                (scope.org,),
            ).fetchall()
            return tuple(Ticket.model_validate(row) for row in rows)

    def invite(self, scope: Scope, body: NewMember, code: str) -> Ticket:
        with self.db.transaction() as conn:
            lock_org(conn, scope.org)
            staff(conn, scope, ("admin",))
            email = body.email.casefold()
            if conn.execute(
                """SELECT 1 FROM org_roles r JOIN people p ON p.id=r.actor
            WHERE r.org=%s AND p.email=%s""",
                (scope.org, email),
            ).fetchone():
                raise BadInput("email", "Сотрудник уже в команде. Выберите его в списке.")
            conn.execute(
                "DELETE FROM staff_invites WHERE org=%s AND expires_at<=now()", (scope.org,)
            )
            key = uid()
            row = conn.execute(
                """INSERT INTO staff_invites(org,id,email,role,digest,issuer)
            VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id,email,role,expires_at""",
                (scope.org, key, email, body.role, fingerprint(code), scope.actor),
            ).fetchone()
            if not row:
                raise Conflict(None)
            audit(conn, scope, "staff.invite", key)
            return Ticket.model_validate(row)

    def cancel(self, scope: Scope, key: str) -> None:
        with self.db.transaction() as conn:
            lock_org(conn, scope.org)
            staff(conn, scope, ("admin",))
            if not conn.execute(
                "DELETE FROM staff_invites WHERE org=%s AND id=%s RETURNING id", (scope.org, key)
            ).fetchone():
                raise Missing("Приглашение уже недоступно")
            audit(conn, scope, "staff.cancel", key)

    def accept(self, info: SessionInfo, session: str, code: str) -> str:
        with self.db.transaction() as conn:
            return ticket_for(conn, info, session, code)

    def prepare(self, info: SessionInfo, session: str, key: str, code: str, sealed: bytes) -> None:
        with self.db.transaction() as conn:
            lock_org(conn, info.org)
            if ticket_for(conn, info, session, code) != key:
                raise Forbidden("Приглашение изменилось")
            conn.execute(
                """UPDATE staff_invites SET sealed=%s,enrolling_session=%s,
            setup_until=least(expires_at,now()+interval '10 minutes') WHERE org=%s AND id=%s""",
                (sealed, fingerprint(session), info.org, key),
            )

    def pending_key(self, info: SessionInfo, session: str, key: str) -> bytes:
        with self.db.transaction() as conn:
            return bytes(active(conn, info, session, key)["sealed"])

    def finish(self, info: SessionInfo, session: str, key: str, sealed: bytes, tick: int) -> None:
        with self.db.transaction() as conn:
            lock_org(conn, info.org)
            row = active(conn, info, session, key)
            if not compare_digest(row["sealed"], sealed):
                raise Forbidden("Ключ изменился, используйте последнюю выдачу")
            issuer = None
            if row["issuer"]:
                issuer = Scope(org=info.org, project="catalog", actor=row["issuer"])
                staff(conn, issuer, ("admin",))
            else:
                require_empty(conn, info.org)
            conn.execute("DELETE FROM staff_invites WHERE org=%s AND id=%s", (info.org, key))
            actor = grant(conn, info.org, row["email"], row["role"], issuer)
            if actor != info.actor:
                raise Forbidden("Адрес изменился")
            conn.execute(
                "UPDATE org_roles SET factor_cipher=%s,last_factor=%s WHERE org=%s AND actor=%s",
                (sealed, tick, info.org, actor),
            )
            conn.execute(
                "UPDATE sessions SET elevated_until=now()+interval '15 minutes' WHERE digest=%s",
                (fingerprint(session),),
            )
            audit(conn, Scope(org=info.org, project="catalog", actor=actor), "staff.enroll", key)

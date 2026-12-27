from spacefit.domain.search import Scope
from spacefit.repository.db import Connection, Database, access, audit
from spacefit.repository.delivery import emit
from spacefit.repository.jobs import enqueue
from spacefit.service.errors import Forbidden


def erase(conn: Connection, scope: Scope, expired: bool = False) -> str:
    if scope.project == "catalog":
        raise Forbidden("Запрещено удалять каталог этой командой")
    keys = (scope.org, scope.project)
    if not expired:
        conn.execute(
            """UPDATE jobs j SET state='cancelled',lease=NULL,finished_at=now() FROM lead_events a
        JOIN leads l ON (l.org,l.id)=(a.org,a.lead_id) WHERE j.id=a.job AND l.org=%s AND l.project=%s AND j.state IN ('pending','running')""",
            keys,
        )
        withdrawals = conn.execute(
            """UPDATE leads SET erased_at=now(),email=NULL,verified_at=NULL,layout_id=NULL,crm_id=NULL,
        revision=revision+1,changed_at=now(),
        request_hash='',stage=CASE WHEN stage IN ('requested','confirmed','confirm_stock') THEN 'cancelled' ELSE stage END
        WHERE org=%s AND project=%s AND erased_at IS NULL RETURNING *""",
            keys,
        ).fetchall()
        for row in withdrawals:
            emit(conn, scope, row, withdrawn=True)
    conn.execute("DELETE FROM events WHERE org=%s AND project=%s", keys)
    conn.execute("DELETE FROM jobs WHERE org=%s AND project=%s", keys)
    conn.execute("DELETE FROM projects WHERE org=%s AND id=%s", keys)
    audit(conn, scope, "project.delete", scope.project)
    return enqueue(conn, scope, "purge", {})


class PgProjects:
    def __init__(self, db: Database):
        self.db = db

    def delete(self, scope: Scope) -> str:
        with self.db.transaction() as conn:
            if access(conn, scope, True, lock=True) != "owner":
                raise Forbidden("Проект может удалить только владелец")
            return erase(conn, scope)

    def expire(self) -> int:
        with self.db.transaction() as conn:
            rows = conn.execute(
                """SELECT org,id,owner_id FROM projects WHERE expires_at<=now() AND kind='private'
                ORDER BY expires_at FOR UPDATE SKIP LOCKED LIMIT 50"""
            ).fetchall()
            for row in rows:
                erase(
                    conn,
                    Scope(org=row["org"], project=row["id"], actor=row["owner_id"]),
                    expired=True,
                )
            conn.execute("DELETE FROM email_codes WHERE expires_at<=now()")
            conn.execute("""UPDATE leads SET email=NULL,verified_at=NULL,layout_id=NULL,crm_id=NULL,request_hash='',erased_at=now()
              WHERE erased_at IS NULL AND appointment_at<now()-interval '30 days'""")
            conn.execute("DELETE FROM sessions WHERE expires_at<=now()")
            conn.execute("DELETE FROM challenges WHERE expires_at<=now()")
            conn.execute("DELETE FROM rate_limits WHERE until_at<=now()")
            conn.execute("DELETE FROM invitations WHERE expires_at<=now()")
            conn.execute("DELETE FROM staff_invites WHERE expires_at<=now()")
            conn.execute(
                """UPDATE staff_invites SET sealed=NULL,enrolling_session=NULL,setup_until=NULL WHERE setup_until<=now()"""
            )
            return len(rows)

from spacefit.domain.search import Scope
from spacefit.repository.db import Connection, Database, access, audit
from spacefit.repository.jobs import enqueue
from spacefit.service.errors import Forbidden


def erase(conn: Connection, scope: Scope) -> str:
    if scope.project == "catalog":
        raise Forbidden("Запрещено удалять каталог этой командой")
    keys = (scope.org, scope.project)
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
                erase(conn, Scope(org=row["org"], project=row["id"], actor=row["owner_id"]))
            conn.execute("DELETE FROM sessions WHERE expires_at<=now()")
            conn.execute("DELETE FROM challenges WHERE expires_at<=now()")
            conn.execute("DELETE FROM rate_limits WHERE until_at<=now()")
            conn.execute("DELETE FROM invitations WHERE expires_at<=now()")
            return len(rows)

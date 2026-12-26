from spacefit.domain.views import SessionInfo
from spacefit.repository.db import Database
from spacefit.repository.identity import fingerprint, session_info
from spacefit.service.errors import Forbidden, Unauthenticated


class PgAccounts:
    def __init__(self, db: Database):
        self.db = db

    def allow(self, bucket: str, limit: int, seconds: int) -> bool:
        with self.db.transaction() as conn:
            row = conn.execute(
                """INSERT INTO rate_limits(key,hits,until_at) VALUES(%s,1,now()+make_interval(secs=>%s))
                ON CONFLICT(key) DO UPDATE SET
                hits=CASE WHEN rate_limits.until_at<=now() THEN 1 ELSE rate_limits.hits+1 END,
                until_at=CASE WHEN rate_limits.until_at<=now() THEN excluded.until_at ELSE rate_limits.until_at END
                RETURNING hits""",
                (fingerprint(bucket), seconds),
            ).fetchone()
            return bool(row and row["hits"] <= limit)

    def issue(self, info: SessionInfo, token: str, email: str) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM challenges WHERE actor=%s", (info.actor,))
            conn.execute(
                """INSERT INTO challenges(digest,org,actor,email,expires_at)
                VALUES(%s,%s,%s,%s,now()+interval '15 minutes')""",
                (fingerprint(token), info.org, info.actor, email),
            )

    def exchange(self, token: str, new_session: str) -> SessionInfo:
        with self.db.transaction() as conn:
            challenge = conn.execute(
                "DELETE FROM challenges WHERE digest=%s AND expires_at>now() RETURNING org,actor,email",
                (fingerprint(token),),
            ).fetchone()
            if not challenge:
                raise Unauthenticated("Ссылка уже использована или устарела")
            org, actor, email = challenge["org"], challenge["actor"], challenge["email"]
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (email,))
            person = conn.execute(
                "SELECT email FROM people WHERE id=%s FOR UPDATE", (actor,)
            ).fetchone()
            if not person or person["email"] not in (email, None):
                raise Forbidden("Сессия изменена")
            existing = conn.execute("SELECT id FROM people WHERE email=%s", (email,)).fetchone()
            if not person["email"]:
                conn.execute("DELETE FROM sessions WHERE actor=%s", (actor,))
                if existing:
                    target = existing["id"]
                    conn.execute(
                        """UPDATE projects SET owner_id=%s WHERE org=%s AND owner_id=%s AND kind='private'
                        AND expires_at>now()""",
                        (target, org, actor),
                    )
                    conn.execute(
                        """UPDATE project_access SET actor=%s WHERE org=%s AND actor=%s
                        AND role='owner' AND project IN (SELECT id FROM projects WHERE org=%s AND owner_id=%s)""",
                        (target, org, actor, org, target),
                    )
                    actor = target
                else:
                    conn.execute(
                        "UPDATE people SET email=%s,verified_at=now() WHERE id=%s", (email, actor)
                    )
            conn.execute(
                """UPDATE projects SET expires_at=NULL WHERE org=%s AND owner_id=%s
                AND kind='private' AND expires_at>now()""",
                (org, actor),
            )
            conn.execute(
                """INSERT INTO project_access(org,project,actor,role)
                SELECT org,project,%s,role FROM invitations WHERE org=%s AND email=%s AND expires_at>now()
                ON CONFLICT(org,project,actor) DO UPDATE SET role=excluded.role WHERE project_access.role<>'owner'""",
                (actor, org, email),
            )
            conn.execute("DELETE FROM invitations WHERE org=%s AND email=%s", (org, email))
            conn.execute(
                "INSERT INTO sessions(digest,org,actor,expires_at) VALUES(%s,%s,%s,now()+interval '30 days')",
                (fingerprint(new_session), org, actor),
            )
            result = session_info(conn, new_session)
            if not result:
                raise Unauthenticated("Сессия недоступна")
            return result

    def elevate(self, token: str, tick: int) -> None:
        with self.db.transaction() as conn:
            row = conn.execute(
                """UPDATE org_roles r SET last_factor=%s FROM sessions s
                WHERE s.actor=r.actor AND s.org=r.org AND s.digest=%s AND s.expires_at>now()
                AND (last_factor IS NULL OR last_factor<%s) RETURNING s.digest""",
                (tick, fingerprint(token), tick),
            ).fetchone()
            if not row:
                raise Forbidden("Код уже использован")
            conn.execute(
                "UPDATE sessions SET elevated_until=now()+interval '15 minutes' WHERE digest=%s",
                (fingerprint(token),),
            )

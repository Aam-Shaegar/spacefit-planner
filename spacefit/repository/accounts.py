from spacefit.domain.search import Scope
from spacefit.domain.views import SessionInfo
from spacefit.repository.db import Connection, Database, audit
from spacefit.repository.identity import fingerprint, session_info
from spacefit.service.errors import Forbidden, Unauthenticated


def attach_guest(
    conn: Connection, org: str, guest: str, owner: str, email: str, keep_draft: bool
) -> None:
    candidates = conn.execute(
        """SELECT id FROM projects WHERE org=%s AND owner_id=%s AND kind='private'
        AND expires_at>now() ORDER BY id FOR UPDATE""",
        (org, guest),
    ).fetchall()
    if not candidates:
        return
    keep_all = (
        keep_draft
        or not conn.execute(
            """SELECT 1 FROM projects WHERE org=%s AND owner_id=%s AND kind='private'
        AND expires_at IS NULL LIMIT 1""",
            (org, owner),
        ).fetchone()
    )
    for row in candidates:
        project = row["id"]
        if not keep_all:
            actions = conn.execute(
                """SELECT bool_or(action='project.welcome') AND
                bool_and(action IN ('project.welcome','search.preview','search.refresh')) AS untouched
                FROM audit WHERE org=%s AND project=%s""",
                (org, project),
            ).fetchone()
            if actions and actions["untouched"]:
                continue
        keys = (owner, org, project, guest)
        conn.execute(
            "UPDATE projects SET owner_id=%s,expires_at=NULL WHERE org=%s AND id=%s AND owner_id=%s",
            keys,
        )
        conn.execute(
            """UPDATE project_access SET actor=%s WHERE org=%s AND project=%s
            AND actor=%s AND role='owner'""",
            keys,
        )
        conn.execute("UPDATE searches SET actor=%s WHERE org=%s AND project=%s AND actor=%s", keys)
        conn.execute(
            """UPDATE jobs SET actor=%s,lease=NULL,state='pending',
            attempt=CASE WHEN state='running' THEN greatest(0,attempt-1) ELSE attempt END,
            ready_at=CASE WHEN state='running' THEN now() ELSE ready_at END
            WHERE org=%s AND project=%s AND actor=%s AND state IN ('pending','running')""",
            keys,
        )
        conn.execute(
            """UPDATE leads SET actor=%s WHERE org=%s AND project=%s AND actor=%s
            AND email=%s AND erased_at IS NULL""",
            (*keys, email),
        )
        conn.execute(
            "DELETE FROM email_codes WHERE org=%s AND project=%s AND actor=%s",
            (org, project, guest),
        )
        audit(conn, Scope(org=org, project=project, actor=owner), "project.attach", guest)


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

    def issue(self, info: SessionInfo, token: str, email: str, keep_draft: bool = False) -> None:
        with self.db.transaction() as conn:
            if not conn.execute(
                "SELECT id FROM organizations WHERE id=%s AND enabled FOR KEY SHARE", (info.org,)
            ).fetchone():
                raise Forbidden("Обслуживание приостановлено")
            conn.execute("DELETE FROM challenges WHERE org=%s AND actor=%s", (info.org, info.actor))
            conn.execute(
                """INSERT INTO challenges(digest,org,actor,email,keep_draft,expires_at)
                VALUES(%s,%s,%s,%s,%s,now()+interval '15 minutes')""",
                (fingerprint(token), info.org, info.actor, email, keep_draft),
            )

    def exchange(self, token: str, new_session: str) -> SessionInfo:
        with self.db.transaction() as conn:
            if not conn.execute(
                """SELECT 1 FROM challenges c JOIN organizations o ON o.id=c.org
                WHERE c.digest=%s AND c.expires_at>now() AND o.enabled FOR KEY SHARE OF o""",
                (fingerprint(token),),
            ).fetchone():
                raise Unauthenticated("Ссылка уже использована или устарела")
            challenge = conn.execute(
                "DELETE FROM challenges WHERE digest=%s AND expires_at>now() RETURNING org,actor,email,keep_draft",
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
                conn.execute("DELETE FROM sessions WHERE org=%s AND actor=%s", (org, actor))
                if existing:
                    target = existing["id"]
                    attach_guest(conn, org, actor, target, email, challenge["keep_draft"])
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

    def enrolled(self, org: str, actor: str) -> bytes | None:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT factor_cipher FROM org_roles WHERE org=%s AND actor=%s", (org, actor)
            ).fetchone()
            return row["factor_cipher"] if row else None

    def elevate(self, token: str, tick: int, sealed: bytes | None = None) -> None:
        with self.db.transaction() as conn:
            row = conn.execute(
                """UPDATE org_roles r SET last_factor=%s FROM sessions s
                WHERE s.actor=r.actor AND s.org=r.org AND s.digest=%s AND s.expires_at>now()
                AND (last_factor IS NULL OR last_factor<%s) AND factor_cipher IS NOT DISTINCT FROM %s::bytea RETURNING s.digest""",
                (tick, fingerprint(token), tick, sealed),
            ).fetchone()
            if not row:
                raise Forbidden("Код уже использован")
            conn.execute(
                "UPDATE sessions SET elevated_until=now()+interval '15 minutes' WHERE digest=%s",
                (fingerprint(token),),
            )

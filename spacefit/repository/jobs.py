from collections.abc import Callable

from psycopg.types.json import Jsonb

from spacefit.domain.search import Job, Scope
from spacefit.repository.db import Connection, Database, access, uid
from spacefit.repository.meter import settle
from spacefit.service.errors import Conflict


def enqueue(conn: Connection, scope: Scope, kind: str, payload: dict) -> str:
    identifier = uid()
    conn.execute(
        """INSERT INTO jobs(id,org,project,actor,kind,payload)
        VALUES(%s,%s,%s,%s,%s,%s)""",
        (identifier, scope.org, scope.project, scope.actor, kind, Jsonb(payload)),
    )
    return identifier


def lock_lease(conn: Connection, job: Job) -> None:
    if not conn.execute(
        """SELECT 1 FROM jobs WHERE org=%s AND project=%s AND id=%s
        AND lease=%s AND state='running' AND ready_at>now() FOR UPDATE""",
        (job.scope.org, job.scope.project, job.id, job.lease),
    ).fetchone():
        raise Conflict(None)


class PgQueue:
    def __init__(self, db: Database):
        self.db = db

    def claim(self, kinds: tuple[str, ...], ttl: int = 90) -> Job | None:
        with self.db.transaction() as conn:
            row = conn.execute(
                """WITH pending AS (
                    SELECT j.id FROM jobs j JOIN organizations o ON o.id=j.org
                    WHERE j.state IN ('pending','running') AND j.kind=ANY(%s) AND j.ready_at <= now()
                    AND (o.enabled OR j.kind='purge')
                    ORDER BY j.ready_at,j.created_at
                    FOR UPDATE OF j SKIP LOCKED FOR KEY SHARE OF o SKIP LOCKED LIMIT 1
                )
                UPDATE jobs SET state='running',attempt=attempt+1,lease=%s,
                    started_at=coalesce(started_at,now()),ready_at=now()+make_interval(secs=>%s)
                FROM pending WHERE jobs.id=pending.id RETURNING jobs.*""",
                (list(kinds), uid(), ttl),
            ).fetchone()
            if not row:
                return None
            return Job(
                id=row["id"],
                scope=Scope(org=row["org"], project=row["project"], actor=row["actor"]),
                kind=row["kind"],
                payload=row["payload"],
                attempt=row["attempt"],
                lease=row["lease"],
            )

    def extend(self, job: Job, ttl: int = 90) -> None:
        with self.db.transaction() as conn:
            lock_lease(conn, job)
            conn.execute(
                "UPDATE jobs SET ready_at=now()+make_interval(secs=>%s) WHERE id=%s", (ttl, job.id)
            )

    def complete(
        self, job: Job, output: dict | None = None, *, publish: Callable[[], None] | None = None
    ) -> None:
        if (job.kind == "export") != (publish is not None):
            raise ValueError("Для завершения экспорта нужен файл")
        with self.db.transaction() as conn:
            if publish:
                access(conn, job.scope, lock=True)
            lock_lease(conn, job)
            if publish:
                publish()
            if job.kind in ("search", "extract"):
                settle(conn, job)
            conn.execute(
                """UPDATE jobs SET state='complete',finished_at=now(),output=%s,lease=NULL,error_code=NULL
                WHERE id=%s""",
                (Jsonb(output), job.id),
            )

    def fail(self, job: Job, reason: str, retry: bool = True) -> None:
        with self.db.transaction() as conn:
            lock_lease(conn, job)
            again = retry and job.attempt < 5
            conn.execute(
                """UPDATE jobs SET state=%s,error_code=%s,lease=NULL,
                ready_at=now()+make_interval(secs=>%s),
                finished_at=CASE WHEN %s THEN NULL ELSE now() END WHERE id=%s""",
                (
                    "pending" if again else "failed",
                    reason,
                    min(300, 2 ** min(9, job.attempt)),
                    again,
                    job.id,
                ),
            )
            if not again:
                conn.execute("DELETE FROM meter_holds WHERE job=%s", (job.id,))
                conn.execute(
                    """INSERT INTO events(org,project,id,type,version,payload,occurred_at)
                    VALUES(%s,%s,%s,'job.failed',1,%s,now())""",
                    (
                        job.scope.org,
                        job.scope.project,
                        uid(),
                        Jsonb({"job": job.id, "kind": job.kind, "code": reason}),
                    ),
                )

import json
from collections import Counter
from collections.abc import Callable, Iterator

from psycopg import sql

from spacefit.domain.handoff import Action, Activity, Handoff, HandoffRequest, Handoffs
from spacefit.domain.search import Scope
from spacefit.repository.db import Connection, Database, audit
from spacefit.repository.staff import staff
from spacefit.service.errors import Conflict, Forbidden, Missing
from spacefit.service.handoff import authorize, ensure_quiet

DETAILS = """
SELECT id,kind,revision,recipient_digest,created_at,expires_at,archive_digest,actor,
    CASE WHEN resumed_at IS NOT NULL THEN 'resumed'
         WHEN completed_at IS NOT NULL THEN 'complete'
         WHEN revoked_at IS NOT NULL THEN 'revoked'
         WHEN expires_at<=clock_timestamp() THEN 'expired'
         ELSE 'ready' END AS state
FROM handoffs WHERE org=%s
"""


def tenant(conn: Connection, org: str, enabled: bool = True) -> str:
    row = conn.execute(
        "SELECT catalog_revision FROM organizations WHERE id=%s AND enabled=%s FOR UPDATE",
        (org, enabled),
    ).fetchone()
    if not row:
        raise Missing("Проверьте организацию и состояние обслуживания")
    return str(row["catalog_revision"])


def activity(conn: Connection, org: str) -> Activity:
    state = conn.execute(
        "SELECT running,deliveries,meetings,orders FROM handoff_activity WHERE org=%s", (org,)
    ).fetchone()
    return Activity.model_validate(state)


def details(row: dict) -> Handoff:
    return Handoff.model_validate({key: value for key, value in row.items() if key != "actor"})


def ticket(conn: Connection, org: str, identifier: str) -> dict:
    row = conn.execute(DETAILS + " AND id=%s FOR UPDATE", (org, identifier)).fetchone()
    if not row:
        raise Missing("Разрешение недоступно")
    return row


class PgHandoffs:
    def __init__(self, db: Database):
        self.db = db

    def list_handoffs(self, scope: Scope) -> Handoffs:
        with self.db.transaction() as conn:
            staff(conn, scope, ("admin",))
            current = conn.execute(
                "SELECT catalog_revision FROM organizations WHERE id=%s AND enabled", (scope.org,)
            ).fetchone()
            if not current:
                raise Missing("Организация отключена")
            rows = conn.execute(DETAILS + " ORDER BY created_at DESC,id LIMIT 20", (scope.org,))
            return Handoffs(
                revision=current["catalog_revision"],
                activity=activity(conn, scope.org),
                requests=tuple(details(row) for row in rows),
            )

    def prepare_handoff(self, scope: Scope, request: HandoffRequest) -> Handoff:
        with self.db.transaction() as conn:
            current = tenant(conn, scope.org)
            staff(conn, scope, ("admin",))
            existing = conn.execute(DETAILS + " AND id=%s", (scope.org, request.id)).fetchone()
            if existing:
                if existing["actor"] != scope.actor or any(
                    existing[k] != value for k, value in request.model_dump().items()
                ):
                    raise Conflict(current)
                return details(existing)
            if request.revision != current:
                raise Conflict(current)
            if request.kind == "suspend":
                ensure_quiet(activity(conn, scope.org))
            conn.execute(
                """INSERT INTO handoffs(org,id,actor,kind,revision,recipient_digest)
                VALUES(%s,%s,%s,%s,%s,%s)""",
                (
                    scope.org,
                    request.id,
                    scope.actor,
                    request.kind,
                    current,
                    request.recipient_digest,
                ),
            )
            audit(conn, scope, "handoff.allow." + request.kind, request.id)
            return details(ticket(conn, scope.org, request.id))

    def revoke_handoff(self, scope: Scope, identifier: str) -> None:
        with self.db.transaction() as conn:
            current = tenant(conn, scope.org)
            staff(conn, scope, ("admin",))
            request = details(ticket(conn, scope.org, identifier))
            if request.state == "revoked":
                return
            if request.state != "ready":
                raise Conflict(current)
            conn.execute(
                "UPDATE handoffs SET revoked_at=now() WHERE org=%s AND id=%s",
                (scope.org, identifier),
            )
            audit(conn, scope, "handoff.revoke", identifier)


def approval(
    conn: Connection, org: str, identifier: str, action: Action, recipient: str | None = None
) -> str:
    revision = tenant(conn, org)
    row = ticket(conn, org, identifier)
    command = HandoffRequest(
        id=identifier, revision=revision, kind=action, recipient_digest=recipient
    )
    authorize(details(row), command)
    if not conn.execute(
        "SELECT 1 FROM handoff_admins WHERE org=%s AND actor=%s", (org, row["actor"])
    ).fetchone():
        raise Forbidden("Права согласовавшего администратора отозваны")
    return revision


def line(item: dict) -> bytes:
    return (
        json.dumps(item, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode()


def contents(conn: Connection, org: str, revision: str) -> Iterator[bytes]:
    conn.execute("SET LOCAL TIME ZONE 'UTC'")
    at = conn.execute("SELECT transaction_timestamp() AS at").fetchone()
    assert at
    yield line(
        {
            "kind": "header",
            "version": 1,
            "org": org,
            "catalogRevision": revision,
            "recordedAt": at["at"].isoformat(),
        }
    )
    counts: Counter[str] = Counter()
    with conn.cursor(name="allowed_records") as stream:
        stream.itersize = 64
        stream.execute(
            "SELECT kind,key,body FROM handoff_records WHERE org=%s ORDER BY kind,key", (org,)
        )
        for row in stream:
            counts[row["kind"]] += 1
            yield line(row)
    yield line({"kind": "end", "counts": counts})


def record(conn: Connection, org: str, identifier: str, operation: str) -> None:
    scope = Scope(org=org, project="catalog", actor="custodian")
    audit(conn, scope, "handoff." + operation, identifier)


class PgCustody:
    def __init__(self, db: Database):
        self.db = db

    def export(
        self,
        org: str,
        identifier: str,
        recipient_digest: str,
        seal: Callable[[Iterator[bytes]], str],
    ) -> str:
        with self.db.transaction() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            revision = approval(conn, org, identifier, "export", recipient_digest)
            checksum = seal(contents(conn, org, revision))
            conn.execute(
                """UPDATE handoffs SET completed_at=clock_timestamp(),archive_digest=%s
                WHERE org=%s AND id=%s""",
                (checksum, org, identifier),
            )
            record(conn, org, identifier, "export")
            return checksum

    def suspend(self, org: str, identifier: str) -> Activity:
        with self.db.transaction() as conn:
            approval(conn, org, identifier, "suspend")
            state = activity(conn, org)
            ensure_quiet(state)
            conn.execute("UPDATE organizations SET enabled=false WHERE id=%s", (org,))
            for table in ("sessions", "challenges", "invitations", "email_codes", "staff_invites"):
                conn.execute(
                    sql.SQL("DELETE FROM {} WHERE org=%s").format(sql.Identifier(table)), (org,)
                )
            conn.execute(
                "UPDATE shares SET revoked_at=now() WHERE org=%s AND revoked_at IS NULL", (org,)
            )
            conn.execute(
                "UPDATE trials SET stopped_at=now() WHERE org=%s AND stopped_at IS NULL", (org,)
            )
            conn.execute(
                "UPDATE handoffs SET completed_at=clock_timestamp() WHERE org=%s AND id=%s",
                (org, identifier),
            )
            conn.execute(
                """UPDATE handoffs SET revoked_at=now()
                WHERE org=%s AND completed_at IS NULL AND revoked_at IS NULL""",
                (org,),
            )
            record(conn, org, identifier, "suspend")
            return state

    def resume(self, org: str, identifier: str) -> None:
        with self.db.transaction() as conn:
            revision = tenant(conn, org, False)
            action = details(ticket(conn, org, identifier))
            if action.kind != "suspend" or action.state != "complete":
                raise Conflict(revision)
            conn.execute(
                "UPDATE handoffs SET resumed_at=clock_timestamp() WHERE org=%s AND id=%s",
                (org, identifier),
            )
            conn.execute("UPDATE organizations SET enabled=true WHERE id=%s", (org,))
            record(conn, org, identifier, "resume")

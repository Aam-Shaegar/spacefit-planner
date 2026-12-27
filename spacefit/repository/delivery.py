from datetime import UTC, datetime
from typing import Any

from psycopg.types.json import Jsonb

from spacefit.domain.calendar import INBOX
from spacefit.domain.search import Job, Scope
from spacefit.domain.visits import CrmMessage, Pending, Receipt, Withdrawal
from spacefit.repository.db import Connection, Database, audit, uid
from spacefit.repository.identity import fingerprint
from spacefit.repository.jobs import enqueue, lock_lease
from spacefit.repository.notices import retry_notices
from spacefit.repository.staff import staff
from spacefit.service.errors import Conflict, Missing, Unavailable


def emit(
    conn: Connection,
    scope: Scope,
    row: dict[str, Any],
    external: str | None = None,
    external_hash: str | None = None,
    withdrawn: bool = False,
) -> str:
    identifier = uid()
    internal = row["channel"] == INBOX
    event = {
        "leadId": row["id"],
        "revision": row["revision"],
        "stage": row["stage"],
        "minutes": row["minutes"],
        "complaint": row["complaint"],
    }
    if withdrawn:
        event = {
            "leadId": row["id"],
            "revision": row["revision"],
            "stage": row["stage"],
            "withdrawn": True,
        }
    conn.execute(
        """INSERT INTO events(org,project,id,type,version,payload,occurred_at,delivered_at)
        VALUES(%s,'catalog',%s,%s,1,%s,%s,CASE WHEN %s THEN now() END)""",
        (
            scope.org,
            identifier,
            "lead.inbox"
            if internal
            else "crm.outcome"
            if external
            else "lead.withdraw"
            if withdrawn
            else "lead.upsert",
            Jsonb(event),
            row["changed_at"],
            bool(external) or internal,
        ),
    )
    job = None
    if not external and not internal:
        job = enqueue(
            conn,
            scope.model_copy(update={"project": "catalog"}),
            "crm",
            {"eventId": identifier, "leadId": row["id"]},
        )
    conn.execute(
        """INSERT INTO lead_events(org,lead_id,event_id,job,revision,external_id,external_hash) VALUES(%s,%s,%s,%s,%s,%s,%s)""",
        (scope.org, row["id"], identifier, job, row["revision"], external, external_hash),
    )
    audit(conn, scope, "lead." + row["stage"], row["id"])
    return identifier


class PgDelivery:
    def __init__(self, db: Database):
        self.db = db

    def pending(self, job: Job, grant: str) -> Pending | None:
        with self.db.transaction() as conn:
            lock_lease(conn, job)
            info = conn.execute(
                """SELECT l.id,l.channel,l.unit_id,l.plan_id,l.layout_id,l.appointment_at,l.created_at,l.email,l.verified_at,
                l.consent_version,l.erased_at,e.payload,e.occurred_at,e.delivered_at,s.expires_at,s.digest,s.revoked_at,
                o.enabled,o.channels->>'crm' AS configured
                FROM lead_events a JOIN events e ON (e.org,e.id)=(a.org,a.event_id)
                JOIN leads l ON (l.org,l.id)=(a.org,a.lead_id)
                JOIN organizations o ON o.id=l.org
                LEFT JOIN shares s ON s.id=l.share_id
                WHERE a.job=%s AND a.org=%s AND a.event_id=%s AND a.lead_id=%s""",
                (job.id, job.scope.org, job.payload["eventId"], job.payload["leadId"]),
            ).fetchone()
            if (
                not info
                or info["delivered_at"]
                or (info["erased_at"] and not info["payload"].get("withdrawn"))
            ):
                return None
            withdrawal = info["erased_at"] and info["payload"].get("withdrawn")
            if not info["enabled"] or (info["channel"] != info["configured"] and not withdrawal):
                raise Unavailable("Доставка приостановлена")
            if info["payload"].get("withdrawn"):
                return Pending(
                    profile=info["channel"],
                    message=Withdrawal(
                        **info["payload"],
                        event_id=job.payload["eventId"],
                        occurred_at=info["occurred_at"],
                    ),
                )
            expires = info["expires_at"]
            if expires and not info["revoked_at"] and expires > datetime.now(UTC):
                if fingerprint(grant) != info["digest"]:
                    raise Unavailable("Проверьте версию ключа ссылки")
            else:
                expires = None
            message = CrmMessage(
                **info["payload"],
                event_id=job.payload["eventId"],
                occurred_at=info["occurred_at"],
                unit_id=info["unit_id"],
                plan_id=info["plan_id"],
                layout_id=info["layout_id"],
                appointment_at=info["appointment_at"],
                consent_at=info["created_at"],
                consent_version=info["consent_version"],
                email=info["email"],
                verified_at=info["verified_at"],
                expires_at=expires,
            )
            return Pending(profile=info["channel"], message=message)

    def acknowledge(self, job: Job, receipt: Receipt) -> None:
        with self.db.transaction() as conn:
            lock_lease(conn, job)
            event = conn.execute(
                """UPDATE events e SET delivered_at=now() FROM lead_events a
                WHERE (a.org,a.event_id)=(e.org,e.id) AND a.job=%s AND e.org=%s AND a.lead_id=%s AND a.event_id=%s
                RETURNING e.payload,e.occurred_at""",
                (job.id, job.scope.org, receipt.lead_id, receipt.event_id),
            ).fetchone()
            if not event:
                raise Missing("Ответ на неизвестное событие")
            if event["payload"].get("withdrawn"):
                audit(conn, job.scope, "crm.withdrawn", receipt.lead_id)
                return
            if not conn.execute(
                """UPDATE leads SET crm_id=%s,crm_visit_at=CASE WHEN %s THEN coalesce(crm_visit_at,%s) ELSE crm_visit_at END
                WHERE org=%s AND id=%s AND erased_at IS NULL AND (crm_id IS NULL OR crm_id=%s) RETURNING id""",
                (
                    receipt.appointment_id,
                    event["payload"]["stage"] == "visited",
                    event["occurred_at"],
                    job.scope.org,
                    receipt.lead_id,
                    receipt.appointment_id,
                ),
            ).fetchone():
                raise Unavailable("Получатель изменил идентификатор встречи")
            audit(conn, job.scope, "crm.delivered", receipt.lead_id)

    def retry(self, scope: Scope, identifier: str) -> str:
        with self.db.transaction() as conn:
            staff(conn, scope, ("admin", "sales"))
            notice = retry_notices(conn, scope, identifier)
            if notice:
                audit(conn, scope, "notice.retry", identifier)
                return notice
            row = conn.execute(
                """UPDATE jobs j SET state='pending',ready_at=now(),attempt=0,finished_at=NULL,error_code=NULL
                FROM lead_events e JOIN leads l ON (l.org,l.id,l.revision)=(e.org,e.lead_id,e.revision)
                WHERE l.org=%s AND l.id=%s AND j.id=e.job AND j.state='failed' AND l.erased_at IS NULL
                RETURNING j.id""",
                (scope.org, identifier),
            ).fetchone()
            if not row:
                raise Conflict(identifier)
            audit(conn, scope, "crm.retry", identifier)
            return str(row["id"])

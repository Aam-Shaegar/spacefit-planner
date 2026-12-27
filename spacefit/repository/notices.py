from typing import Any

from spacefit.domain.calendar import INBOX, Booking
from spacefit.domain.company import Experience
from spacefit.domain.search import Scope
from spacefit.repository.db import Connection, Database, uid
from spacefit.service.notices import Notice


def schedule(
    conn: Connection, row: dict[str, Any], booking: Booking, *, buyer: bool = False
) -> None:
    if row["channel"] != INBOX or not booking.internal:
        return
    stage = row["stage"]
    targets: list[tuple[str, str | None]] = []
    if booking.desk and (
        stage in ("requested", "confirm_stock") or (stage == "cancelled" and buyer)
    ):
        targets.append(("desk", booking.desk))
    if row["updates"] and booking.buyer_updates and stage in ("confirmed", "cancelled"):
        targets.append(("buyer", None))
    for audience, recipient in targets:
        conn.execute(
            """INSERT INTO visit_notices(org,lead_id,id,audience,recipient,stage)
            VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(org,lead_id,stage,audience) DO NOTHING""",
            (row["org"], row["id"], uid(), audience, recipient, stage),
        )


def withdraw_notices(
    conn: Connection,
    org: str,
    *,
    lead_id: str | None = None,
    desk: str | None = None,
    buyers: bool = False,
) -> None:
    conn.execute(
        """UPDATE visit_notices SET state='skipped',lease=NULL,changed_at=now()
        WHERE org=%s AND state IN ('pending','failed')
        AND (%s::text IS NULL OR lead_id=%s)
        AND (%s::text IS NULL OR recipient=%s)
        AND (NOT %s OR audience='buyer')""",
        (org, lead_id, lead_id, desk, desk, buyers),
    )


def retry_notices(conn: Connection, scope: Scope, lead_id: str) -> str | None:
    row = conn.execute(
        """UPDATE visit_notices n SET state='pending',attempts=0,ready_at=now(),changed_at=now()
        FROM leads l WHERE (l.org,l.id,l.stage)=(n.org,n.lead_id,n.stage)
        AND n.org=%s AND n.lead_id=%s AND n.state='failed' AND l.erased_at IS NULL
        AND l.appointment_at>now() AND (n.audience='desk' OR l.updates) RETURNING n.id""",
        (scope.org, lead_id),
    ).fetchone()
    return str(row["id"]) if row else None


class PgNotices:
    def __init__(self, db: Database):
        self.db = db

    def take(self) -> Notice | None:
        lease = uid()
        with self.db.transaction() as conn:
            record = conn.execute(
                """WITH ready AS (
                SELECT id FROM visit_notices WHERE state IN ('pending','sending') AND ready_at<=now()
                ORDER BY ready_at,id LIMIT 1 FOR UPDATE SKIP LOCKED)
                UPDATE visit_notices n SET
                lease=CASE WHEN attempts<3 THEN %s END,
                state=CASE WHEN attempts<3 THEN 'sending' ELSE 'failed' END,
                attempts=least(attempts+1,3),ready_at=now()+interval '2 minutes',changed_at=now()
                FROM ready WHERE n.id=ready.id RETURNING n.id,n.lease""",
                (lease,),
            ).fetchone()
            if not record or record["lease"] != lease:
                return None
            row = conn.execute(
                """SELECT n.id,n.audience,n.stage,n.recipient,l.email,l.updates,l.appointment_at,
                l.visit_zone,l.unit_id,l.id AS lead_id, o.experience, p.email AS staff_email,
                o.enabled AND l.channel=%s AND l.stage=n.stage AND l.erased_at IS NULL AND
                l.verified_at IS NOT NULL AND l.appointment_at>now() AS active
                FROM visit_notices n JOIN leads l ON (l.org,l.id)=(n.org,n.lead_id)
                JOIN organizations o ON o.id=l.org
                LEFT JOIN org_roles r ON r.org=n.org AND r.actor=n.recipient AND r.role IN ('sales','admin')
                LEFT JOIN people p ON p.id=r.actor AND p.verified_at IS NOT NULL
                WHERE n.id=%s""",
                (INBOX, record["id"]),
            ).fetchone()
            assert row
            profile = Experience.model_validate(row["experience"])
            booking = profile.booking
            email = None
            if row["active"] and booking.internal:
                if row["audience"] == "buyer" and row["updates"] and booking.buyer_updates:
                    email = row["email"]
                if row["audience"] == "desk" and booking.desk == row["recipient"]:
                    email = row["staff_email"]
            return Notice(
                id=row["id"],
                lease=lease,
                email=email,
                company=profile.brand.title,
                audience=row["audience"],
                stage=row["stage"],
                visit=row["appointment_at"],
                zone=row["visit_zone"],
                unit=row["unit_id"],
                identifier=row["lead_id"],
            )

    def finish(self, notice: Notice, state: str) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """UPDATE visit_notices SET lease=NULL,changed_at=now(),
                state=CASE WHEN %s='pending' AND attempts=3 THEN 'failed' ELSE %s END,
                ready_at=now()+CASE WHEN attempts=1 THEN interval '1 minute' ELSE interval '5 minutes' END
                WHERE id=%s AND lease=%s AND state='sending'""",
                (state, state, notice.id, notice.lease),
            )

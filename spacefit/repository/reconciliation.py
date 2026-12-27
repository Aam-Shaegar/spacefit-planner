from typing import Any

import psycopg
from psycopg.rows import dict_row

from spacefit.domain.calendar import INBOX
from spacefit.domain.reconciliation import Difference, Register


def registers(dsn: str, org: str) -> tuple[Register, list[Difference]]:
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        if not conn.execute("SELECT id FROM organizations WHERE id=%s", (org,)).fetchone():
            raise ValueError("Неизвестная организация")
        appointments = conn.execute(
            """
            SELECT l.id,l.channel,l.revision,l.stage,l.crm_id AS appointment_id,
            l.erased_at IS NOT NULL AS withdrawn,e.delivered_at
            FROM leads l LEFT JOIN lead_events a ON (a.org,a.lead_id,a.revision)=(l.org,l.id,l.revision)
            LEFT JOIN events e ON (e.org,e.id)=(a.org,a.event_id)
            WHERE l.org=%s AND l.channel<>%s ORDER BY l.id""",
            (org, INBOX),
        ).fetchall()
        orders = conn.execute(
            """
            SELECT o.id,o.channel,o.provider_id,o.amount,o.currency,o.status,o.quantity,
            coalesce(sum(g.units) FILTER (WHERE g.kind='purchase'),0) AS credited,
            coalesce(sum(g.units) FILTER (WHERE g.kind='refund'),0) AS reversed,
            EXISTS(SELECT 1 FROM payment_receipts p WHERE (p.org,p.channel,p.order_id,p.status)=
            (o.org,o.channel,o.id,o.status)) AS received
            FROM orders o LEFT JOIN ledger g ON (g.org,g.account,g.operation)=(o.org,o.actor,o.id)
            WHERE o.org=%s GROUP BY o.org,o.id ORDER BY o.id""",
            (org,),
        ).fetchall()
        orphaned = conn.execute(
            """
            SELECT operation FROM ledger g LEFT JOIN orders o ON
            (g.org,g.account,g.operation)=(o.org,o.actor,o.id)
            WHERE g.org=%s AND g.kind IN ('purchase','refund') AND o.id IS NULL""",
            (org,),
        ).fetchall()
    issues = [
        Difference(id=item["operation"], kind="payment", reason="ledger") for item in orphaned
    ]
    for item in appointments:
        if not item.pop("delivered_at") or (not item["withdrawn"] and not item["appointment_id"]):
            issues.append(Difference(id=item["id"], kind="crm", reason="unacknowledged"))
    for item in orders:
        if not consistent(item):
            issues.append(Difference(id=item["id"], kind="payment", reason="ledger"))
        if item["status"] == "pending":
            issues.append(Difference(id=item["id"], kind="payment", reason="unsettled"))
    return Register.model_validate(
        {"version": 1, "org": org, "appointments": appointments, "orders": orders}
    ), issues


def consistent(row: dict[str, Any]) -> bool:
    credited, reversed_units, received, quantity = (
        row.pop(k) for k in ("credited", "reversed", "received", "quantity")
    )
    status = row["status"]
    return (
        credited == (quantity if status in {"paid", "refunded"} else 0)
        and reversed_units == (-quantity if status == "refunded" else 0)
        and received == (status != "pending")
        and bool(row["provider_id"] or status == "pending")
    )

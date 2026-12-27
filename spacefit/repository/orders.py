from datetime import UTC, datetime, timedelta

from psycopg.errors import UniqueViolation

from spacefit.domain.billing import Balance, Offer, Order, PaymentEvent, PaymentLink, Quote
from spacefit.domain.search import Scope, SearchQuery
from spacefit.repository.db import Database, access, audit, uid
from spacefit.repository.identity import fingerprint
from spacefit.repository.meter import available, quote
from spacefit.service.errors import BadInput, Conflict, Forbidden, Missing, Unavailable

FIELDS = "id,sku,quantity,amount,currency,status,channel,created_at"


class PgOrders:
    def __init__(self, db: Database):
        self.db = db

    def channel(self, org: str) -> str | None:
        with self.db.transaction() as conn:
            record = conn.execute(
                "SELECT channels->>'payment' AS channel FROM organizations WHERE id=%s AND enabled",
                (org,),
            ).fetchone()
            return record["channel"] if record else None

    def quote(self, scope: Scope, body: SearchQuery) -> Quote:
        with self.db.transaction() as conn:
            access(conn, scope, True)
            return quote(conn, scope, body)

    def history(self, scope: Scope, offer: Offer | None) -> Balance:
        with self.db.transaction() as conn:
            keys = scope.org, scope.actor
            credits, reserved = available(conn, scope)
            orders = conn.execute(
                "SELECT "
                + FIELDS
                + " FROM orders WHERE org=%s AND actor=%s ORDER BY (status='pending') DESC,created_at DESC LIMIT 25",
                keys,
            ).fetchall()
            usage = conn.execute(
                """SELECT kind,units,occurred_at FROM ledger WHERE org=%s AND account=%s AND kind<>'plan'
                ORDER BY occurred_at DESC LIMIT 50""",
                keys,
            ).fetchall()
            return Balance(
                offer=offer, orders=orders, entries=usage, credits=credits, reserved=reserved
            )

    def create(self, scope: Scope, offer: Offer, key: str, channel: str) -> Order:
        with self.db.transaction() as conn:
            keys = scope.org, scope.actor
            if not conn.execute(
                """SELECT 1 FROM organizations o JOIN people p ON p.id=%s WHERE p.verified_at IS NOT NULL AND
                o.id=%s AND o.enabled AND o.channels->>'payment'=%s FOR SHARE OF o FOR UPDATE OF p""",
                (scope.actor, scope.org, channel),
            ).fetchone():
                raise Forbidden("Для оплаты войдите в профиль и проверьте канал")
            earlier = conn.execute(
                "SELECT " + FIELDS + " FROM orders WHERE org=%s AND actor=%s AND request_key=%s",
                (*keys, key),
            ).fetchone()
            if earlier:
                order = Order.model_validate(earlier)
                if (
                    order.channel != channel
                    or order.model_dump(include=set(Offer.model_fields)) != offer.model_dump()
                ):
                    raise Conflict(order.id)
                return order
            identifier = uid()
            row = conn.execute(
                """INSERT INTO orders(org,actor,id,sku,quantity,amount,currency,channel,request_key)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING """
                + FIELDS,
                (
                    *keys,
                    identifier,
                    offer.sku,
                    offer.quantity,
                    offer.amount,
                    offer.currency,
                    channel,
                    key,
                ),
            ).fetchone()
            audit(conn, scope, "checkout.open", identifier)
            return Order.model_validate(row)

    def find(self, scope: Scope, identifier: str) -> Order:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT " + FIELDS + " FROM orders WHERE org=%s AND actor=%s AND id=%s",
                (scope.org, scope.actor, identifier),
            ).fetchone()
            if not row:
                raise Missing("Покупка не найдена")
            return Order.model_validate(row)

    def attach(self, scope: Scope, link: PaymentLink) -> Order:
        with self.db.transaction() as conn:
            try:
                row = conn.execute(
                    """UPDATE orders SET provider_id=%s WHERE org=%s AND actor=%s AND id=%s
                    AND (provider_id IS NULL OR provider_id=%s) RETURNING """
                    + FIELDS,
                    (link.provider_id, scope.org, scope.actor, link.order_id, link.provider_id),
                ).fetchone()
            except UniqueViolation as error:
                raise Unavailable("Встречный идентификатор уже связан с другой оплатой") from error
            if not row:
                raise Unavailable("Проверьте реквизиты платежа у провайдера")
            return Order.model_validate(row)

    def receive(self, org: str, channel: str, event: PaymentEvent) -> str:
        digest = fingerprint(event.model_dump_json())
        with self.db.transaction() as conn:
            row = conn.execute(
                """SELECT r.* FROM orders r JOIN organizations o ON o.id=r.org
                WHERE r.org=%s AND r.channel=%s AND r.id=%s AND o.enabled
                AND (o.channels->>'payment'=r.channel OR (%s='refunded' AND r.status IN ('paid','refunded')))
                FOR UPDATE OF r FOR SHARE OF o""",
                (org, channel, event.order_id, event.status),
            ).fetchone()
            if not row:
                raise Missing("Заказ для этого подключения не найден")
            if (
                row["provider_id"] not in (None, event.provider_id)
                or row["amount"] != event.amount
                or row["currency"] != event.currency
            ):
                raise BadInput("amount", "Реквизиты платежа не совпали с заказом")
            if (
                not row["created_at"] - timedelta(minutes=5)
                <= event.occurred_at
                <= datetime.now(UTC) + timedelta(minutes=5)
            ):
                raise BadInput("occurredAt", "Время платежа вне допустимых границ")
            keys = org, channel, event.event_id
            inserted = conn.execute(
                """INSERT INTO payment_receipts(org,channel,event_id,order_id,fingerprint,status,occurred_at)
                VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING order_id""",
                (*keys, event.order_id, digest, event.status, event.occurred_at),
            ).fetchone()
            if not inserted:
                original = conn.execute(
                    "SELECT fingerprint FROM payment_receipts WHERE org=%s AND channel=%s AND event_id=%s",
                    keys,
                ).fetchone()
                if not original or original["fingerprint"] != digest:
                    raise Conflict(event.order_id)
                return event.order_id
            current = row["status"]
            if current == event.status or (current == "refunded" and event.status == "paid"):
                return event.order_id
            if (current, event.status) not in {
                ("pending", "paid"),
                ("pending", "cancelled"),
                ("paid", "refunded"),
            }:
                raise Conflict(event.order_id)
            try:
                conn.execute(
                    "UPDATE orders SET provider_id=%s,status=%s,updated_at=now() WHERE org=%s AND id=%s",
                    (event.provider_id, event.status, org, event.order_id),
                )
            except UniqueViolation as error:
                raise Conflict(event.order_id) from error
            scope = Scope(org=org, actor=row["actor"], project="account")
            if event.status != "cancelled":
                purchase = event.status == "paid"
                conn.execute("SELECT 1 FROM people WHERE id=%s FOR UPDATE", (scope.actor,))
                conn.execute(
                    "INSERT INTO ledger(org,account,kind,operation,units) VALUES(%s,%s,%s,%s,%s)",
                    (
                        org,
                        scope.actor,
                        "purchase" if purchase else "refund",
                        event.order_id,
                        row["quantity"] if purchase else -row["quantity"],
                    ),
                )
            audit(conn, scope, "payment." + event.status, event.order_id)
            return event.order_id

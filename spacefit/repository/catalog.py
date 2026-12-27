from spacefit.domain.search import Scope, SearchQuery, Unit
from spacefit.repository.db import Connection, Database, access


def units(
    conn: Connection,
    org: str,
    query: SearchQuery | None = None,
    identifiers: list[str] | None = None,
    complex_id: str | None = None,
) -> tuple[Unit, ...]:
    clauses = [
        "u.org=%s",
        "u.status='available'",
        "c.active",
        "o.enabled",
        "h.published_id IS NOT NULL",
    ]
    args: list[object] = [org]
    if identifiers is not None:
        clauses.append("u.id=ANY(%s)")
        args.append(identifiers)
    if complex_id:
        clauses.append("c.id=%s")
        args.append(complex_id)
    if query:
        for condition, value in (
            ("lower(c.city)=lower(%s)", query.city),
            ("u.rooms=%s", query.rooms),
            ("u.price<=%s", query.max_price),
            ("c.id=%s", query.complex_id),
        ):
            if value is not None:
                clauses.append(condition)
                args.append(value)
    rows = conn.execute(
        """SELECT u.id,h.published_id AS plan_revision,c.id AS complex_id,c.city,
        left(c.name || ' · ' || b.name,128) AS building,u.rooms,u.floor,u.price,
        u.event_at < now() - interval '24 hours' AS stale
        FROM units u
        JOIN buildings b ON b.org=u.org AND b.id=u.building_id
        JOIN complexes c ON c.org=b.org AND c.id=b.complex_id
        JOIN organizations o ON o.id=u.org
        JOIN plan_heads h ON h.org=u.org AND h.project='catalog' AND h.type_id=u.type_id
        WHERE """
        + " AND ".join(clauses)
        + " ORDER BY u.price,u.id",
        args,
    ).fetchall()
    return tuple(Unit.model_validate(row) for row in rows)


class PgCatalog:
    def __init__(self, db: Database):
        self.db = db

    def available_units(self, scope: Scope, query: SearchQuery) -> tuple[Unit, ...]:
        with self.db.transaction() as conn:
            access(conn, scope)
            return units(conn, scope.org, query)

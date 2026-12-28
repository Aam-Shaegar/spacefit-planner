from typing import Any

from spacefit.domain.launch import LaunchChange, LaunchContext, LaunchReview, LaunchStatus
from spacefit.domain.search import Scope
from spacefit.repository.db import Connection, audit
from spacefit.repository.staff import staff
from spacefit.service.errors import BadInput, Conflict, Missing


def catalog_counts(conn: Connection, org: str) -> dict[str, Any]:
    counts = conn.execute(
        """SELECT count(DISTINCT h.type_id) FILTER(WHERE h.published_id IS NOT NULL) AS published,
        count(*) FILTER(WHERE u.status='available' AND h.published_id IS NOT NULL) AS available,
        count(DISTINCT c.id) AS complexes,
        count(*) FILTER(WHERE u.status='available' AND h.published_id IS NOT NULL
        AND u.event_at < now() - interval '24 hours') AS stale
        FROM units u JOIN buildings b ON (b.org,b.id)=(u.org,u.building_id)
        JOIN complexes c ON (c.org,c.id)=(b.org,b.complex_id)
        JOIN plan_heads h ON h.org=u.org AND h.project='catalog' AND h.type_id=u.type_id
        WHERE u.org=%s AND c.active""",
        (org,),
    ).fetchone()
    assert counts
    return counts


def launch_status(conn: Connection, scope: Scope, environment: str, *, write: bool) -> LaunchStatus:
    settings = conn.execute(
        """SELECT settings_version,catalog_revision,stock_version,
        coalesce((experience #>> '{booking,internal}')::boolean,false)
        OR channels->>'crm' IS NOT NULL AS accepts_visits
        FROM organizations WHERE id=%s AND enabled """
        + ("FOR UPDATE" if write else "FOR SHARE"),
        (scope.org,),
    ).fetchone()
    if not settings:
        raise Missing("Организация отключена")
    staff(conn, scope, ("admin",))
    counts = catalog_counts(conn, scope.org)
    issues = conn.execute(
        "SELECT 1 FROM catalog_issues WHERE org=%s AND resolved_at IS NULL LIMIT 1", (scope.org,)
    ).fetchone()
    available = bool(counts["available"] and not counts["stale"] and not issues)
    visits = settings.pop("accepts_visits")
    saved = conn.execute("SELECT * FROM launch_reviews WHERE org=%s", (scope.org,)).fetchone() or {}
    context = LaunchContext.model_validate(
        {**settings, "version": saved.get("version", 0), "environment": environment}
    )
    same = environment == saved.get("environment")
    rules = {
        "stock": same
        and available
        and saved.get("stock_version") == context.stock_version
        and saved.get("catalog_revision") == context.catalog_revision,
        "visits": same and visits and saved.get("settings_version") == context.settings_version,
        "recovery": same,
        "disputes": same,
    }
    review = LaunchReview.model_validate(
        {
            "operations": saved.get("operations"),
            "withdrawal": saved.get("withdrawal"),
            "support": saved.get("support"),
            **{name: bool(saved.get(name)) and valid for name, valid in rules.items()},
        }
    )
    return LaunchStatus.model_validate(
        {
            "context": context,
            "review": review,
            "updated_at": saved.get("updated_at"),
            "can_check_stock": available,
            "accepts_visits": visits,
            "recheck": [name for name, valid in rules.items() if not valid and saved.get(name)],
        }
    )


def save_review(
    conn: Connection, scope: Scope, environment: str, change: LaunchChange
) -> LaunchStatus:
    current = launch_status(conn, scope, environment, write=True)
    context = current.context
    if context != change.expected:
        raise Conflict(str(context.version))
    review = change.review
    team = conn.execute(
        """SELECT r.actor,r.role FROM org_roles r JOIN people p ON p.id=r.actor
        WHERE r.org=%s AND p.verified_at IS NOT NULL AND p.email IS NOT NULL
        AND r.actor=ANY(%s) FOR SHARE OF r""",
        (scope.org, [review.operations, review.withdrawal, review.support]),
    ).fetchall()
    field = review.invalid_role({r["actor"]: r["role"] for r in team})
    if field:
        raise BadInput(field, "Выберите сотрудника с нужной ролью в этой организации")
    if review.stock and not current.can_check_stock:
        raise BadInput("stock", "Сначала проверьте наличие квартир, свежесть цен и ошибки каталога")
    if review.visits and not current.accepts_visits:
        raise BadInput("visits", "Сначала включите приём заявок")
    if current.review == review and not current.recheck:
        return current
    conn.execute(
        """INSERT INTO launch_reviews
        (org,version,environment,settings_version,catalog_revision,stock_version,
        operations,support,withdrawal,stock,visits,recovery,disputes)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(org) DO UPDATE SET version=excluded.version,environment=excluded.environment,
        settings_version=excluded.settings_version,catalog_revision=excluded.catalog_revision,
        stock_version=excluded.stock_version,operations=excluded.operations,support=excluded.support,
        withdrawal=excluded.withdrawal,stock=excluded.stock,visits=excluded.visits,
        recovery=excluded.recovery,disputes=excluded.disputes,updated_at=now()""",
        (
            scope.org,
            context.version + 1,
            environment,
            context.settings_version,
            context.catalog_revision,
            context.stock_version,
            review.operations,
            review.support,
            review.withdrawal,
            review.stock,
            review.visits,
            review.recovery,
            review.disputes,
        ),
    )
    audit(conn, scope, "launch.review", str(context.version + 1))
    return launch_status(conn, scope, environment, write=False)

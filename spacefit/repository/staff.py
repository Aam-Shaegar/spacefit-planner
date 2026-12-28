from spacefit.domain.company import Brand, Experience
from spacefit.domain.search import Scope
from spacefit.repository.db import Connection, Database, audit, json_value, uid
from spacefit.repository.notices import withdraw_notices
from spacefit.service.errors import BadInput, Conflict, Forbidden, Missing


def staff(conn: Connection, scope: Scope, roles: tuple[str, ...] = ("admin", "editor")) -> str:
    if scope.project != "catalog":
        raise Forbidden("Требуется контекст каталога")
    row = conn.execute(
        """SELECT r.role FROM org_roles r JOIN organizations o ON r.org=o.id
       JOIN people p ON p.id=r.actor WHERE r.org=%s AND r.actor=%s AND o.enabled AND p.verified_at IS NOT NULL FOR SHARE OF r""",
        (scope.org, scope.actor),
    ).fetchone()
    if not row or row["role"] not in roles:
        raise Forbidden("Нет доступа к кабинету")
    return str(row["role"])


def provision(db: Database, org: str, name: str) -> None:
    with db.transaction() as conn:
        actor = uid()
        scope = Scope(org=org, project="catalog", actor=actor)
        row = conn.execute(
            "INSERT INTO organizations(id,name,catalog_revision,experience) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id",
            (org, name, uid(), json_value(Experience(brand=Brand(title=name[:48])))),
        ).fetchone()
        if not row:
            raise Conflict(org)
        conn.execute("INSERT INTO people(id) VALUES(%s)", (actor,))
        conn.execute(
            "INSERT INTO projects(org,id,kind,name,owner_id) VALUES(%s,'catalog','catalog',%s,%s)",
            (org, name, actor),
        )
        conn.execute(
            "INSERT INTO project_access(org,project,actor,role) VALUES(%s,'catalog',%s,'owner')",
            (org, actor),
        )
        audit(conn, scope, "tenant.open", org)


def grant(conn: Connection, org: str, email: str, role: str | None, by: Scope | None = None) -> str:
    if role not in {"editor", "sales", "admin", "annotator", None}:
        raise BadInput("role", "Проверьте роль")
    if not conn.execute(
        "SELECT id FROM organizations WHERE id=%s AND enabled FOR UPDATE", (org,)
    ).fetchone():
        raise Missing("Организация отключена")
    if by:
        if org != by.org:
            raise Forbidden("Чужая организация")
        staff(conn, by, ("admin",))
    user = conn.execute(
        """SELECT p.id FROM people p WHERE p.email=%s AND p.verified_at IS NOT NULL
       AND EXISTS (SELECT 1 FROM project_access a WHERE a.org=%s AND a.actor=p.id)""",
        (email.casefold(), org),
    ).fetchone()
    if not user:
        raise Missing("Сначала войдите по почте в этой организации")
    actor = user["id"]
    if by and actor == by.actor:
        raise Forbidden("Собственную роль меняет другой администратор")
    conn.execute(
        "DELETE FROM project_access WHERE org=%s AND actor=%s AND project='catalog'", (org, actor)
    )
    conn.execute(
        """DELETE FROM staff_invites WHERE org=%s AND
        (email=%s OR (issuer=%s AND %s) OR (issuer IS NULL AND %s))""",
        (org, email.casefold(), actor, role != "admin", role == "admin"),
    )
    if role not in ("admin", "sales"):
        withdraw_notices(conn, org, desk=actor)
        conn.execute(
            """UPDATE leads SET assignee=NULL, assignment=assignment+1
            WHERE org=%s AND assignee=%s AND erased_at IS NULL
            AND stage IN ('requested','confirm_stock','confirmed')""",
            (org, actor),
        )
    conn.execute(
        """UPDATE launch_reviews SET
        recovery=recovery AND operations IS DISTINCT FROM %(actor)s,
        disputes=disputes AND support IS DISTINCT FROM %(actor)s AND withdrawal IS DISTINCT FROM %(actor)s,
        visits=visits AND support IS DISTINCT FROM %(actor)s,
        operations=nullif(operations,%(actor)s),support=nullif(support,%(actor)s),
        withdrawal=nullif(withdrawal,%(actor)s),version=version+1,updated_at=now()
        WHERE org=%(org)s AND %(actor)s IN (operations,support,withdrawal)
        AND EXISTS(SELECT 1 FROM org_roles WHERE org=%(org)s AND actor=%(actor)s AND role IS DISTINCT FROM %(role)s)""",
        {"actor": actor, "org": org, "role": role},
    )
    if role is None:
        conn.execute("DELETE FROM org_roles WHERE org=%s AND actor=%s", (org, actor))
    else:
        conn.execute(
            """INSERT INTO org_roles(org,actor,role) VALUES(%s,%s,%s)
          ON CONFLICT(org,actor) DO UPDATE SET role=excluded.role""",
            (org, actor, role),
        )
        if role in {"admin", "editor"}:
            conn.execute(
                "INSERT INTO project_access(org,project,actor,role) VALUES(%s,'catalog',%s,'editor')",
                (org, actor),
            )
    conn.execute(
        """UPDATE handoffs SET revoked_at=now() WHERE actor=%s AND org=%s
        AND completed_at IS NULL AND revoked_at IS NULL""",
        (actor, org),
    )
    conn.execute("UPDATE sessions SET elevated_until=NULL WHERE actor=%s AND org=%s", (actor, org))
    audit(
        conn,
        by or Scope(org=org, actor=actor, project="catalog"),
        "role." + (role or "removed"),
        actor,
    )
    return str(actor)

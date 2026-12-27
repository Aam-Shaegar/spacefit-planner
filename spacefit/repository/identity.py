from datetime import UTC, datetime
from hashlib import sha256

from spacefit.domain.company import Experience, PublicSite
from spacefit.domain.search import Scope
from spacefit.domain.views import ProjectInfo, SessionInfo
from spacefit.example import home
from spacefit.repository.db import Connection, Database, audit, json_value, uid
from spacefit.repository.meter import available
from spacefit.service.errors import Missing


def fingerprint(value: str) -> str:
    return sha256(value.encode()).hexdigest()


def create_project(
    conn: Connection, org: str, actor: str, name: str, guest: bool, *, welcome: bool = False
) -> Scope:
    scope = Scope(org=org, project=uid(), actor=actor)
    args = (org, scope.project, actor)
    conn.execute(
        """INSERT INTO projects(org,id,owner_id,name,kind,expires_at)
        VALUES(%s,%s,%s,%s,'private',CASE WHEN %s THEN now()+interval '24 hours' END)""",
        (*args, name, guest),
    )
    conn.execute(
        "INSERT INTO project_access(org,project,actor,role) VALUES(%s,%s,%s,'owner')", args
    )
    organization = conn.execute(
        "SELECT experience,settings_version FROM organizations WHERE id=%s", (org,)
    ).fetchone()
    if not organization:
        raise Missing("Организация не найдена")
    defaults = Experience.model_validate(organization["experience"]).defaults
    starter = defaults.kit(organization["settings_version"]) or home()
    conn.execute(
        "INSERT INTO furniture(org,project,author,id,body) VALUES(%s,%s,%s,%s,%s)",
        (*args, starter.id, json_value(starter)),
    )
    audit(conn, scope, "project.welcome" if welcome else "project.create", scope.project)
    return scope


def session_info(conn: Connection, token: str) -> SessionInfo | None:
    row = conn.execute(
        """SELECT s.actor,s.org,s.elevated_until,s.widget_complex,p.email,r.role,o.name,s.participant,
        EXISTS(SELECT 1 FROM staff_invites i WHERE i.org=s.org AND i.email=p.email
        AND i.expires_at>now() AND p.verified_at IS NOT NULL AND s.widget_complex IS NULL AND r.role IS NULL) AS staff_invited,
        CASE WHEN s.widget_complex IS NOT NULL THEN coalesce(v.variant,'widget') END AS variant,
        o.theme,o.experience,o.catalog_revision FROM sessions s JOIN people p ON p.id=s.actor
        JOIN organizations o ON o.id=s.org
        LEFT JOIN org_roles r ON r.org=s.org AND r.actor=s.actor
        LEFT JOIN participants v ON (s.org,s.participant)=(v.org,v.id)
        WHERE s.digest=%s AND s.expires_at>now() AND o.enabled AND
        (s.widget_complex IS NULL OR (s.widget_parent=ANY(o.domains)
        AND EXISTS(SELECT 1 FROM complexes c WHERE c.org=s.org AND c.id=s.widget_complex AND c.active)))""",
        (fingerprint(token),),
    ).fetchone()
    if not row:
        return None
    projects = conn.execute(
        """SELECT p.id,p.name,a.role,p.expires_at FROM projects p
           JOIN project_access a ON (a.org,a.project)=(p.org,p.id)
           WHERE a.actor=%s AND a.org=%s AND p.kind='private'
           AND (p.expires_at IS NULL OR p.expires_at>now()) ORDER BY p.created_at DESC""",
        (row["actor"], row["org"]),
    ).fetchall()
    until = row.pop("elevated_until")
    site = PublicSite.build(row["org"], row["theme"], row.pop("experience"))
    return SessionInfo(
        **row,
        site=site,
        credits=available(conn, Scope(org=row["org"], actor=row["actor"], project="account"))[0]
        if row["email"]
        else 0,
        projects=tuple(ProjectInfo.model_validate(p) for p in projects),
        elevated=bool(until and until > datetime.now(UTC)),
        elevated_until=until,
    )


def guest_session(
    conn: Connection,
    org: str,
    token: str,
    complex_id: str | None = None,
    parent: str | None = None,
    participant: str | None = None,
) -> SessionInfo:
    actor = uid()
    conn.execute("INSERT INTO people(id) VALUES(%s)", (actor,))
    create_project(conn, org, actor, "Мой проект", True, welcome=True)
    conn.execute(
        """INSERT INTO sessions(digest,org,actor,expires_at,widget_complex,widget_parent,participant)
        VALUES(%s,%s,%s,now()+interval '24 hours',%s,%s,%s)""",
        (fingerprint(token), org, actor, complex_id, parent, participant),
    )
    info = session_info(conn, token)
    if info is None:
        raise Missing("Не удалось создать сессию")
    return info


class PgIdentity:
    def __init__(self, db: Database):
        self.db = db

    def resolve(self, token: str) -> SessionInfo | None:
        with self.db.transaction() as conn:
            return session_info(conn, token)

    def guest(self, org: str, token: str) -> SessionInfo:
        with self.db.transaction() as conn:
            if not conn.execute(
                "SELECT id FROM organizations WHERE id=%s AND enabled FOR KEY SHARE", (org,)
            ).fetchone():
                raise Missing("Каталог не подключён")
            return guest_session(conn, org, token)

    def revoke(self, token: str) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM sessions WHERE digest=%s", (fingerprint(token),))

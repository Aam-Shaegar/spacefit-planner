from datetime import UTC, datetime, timedelta

from spacefit.domain.assets import Asset
from spacefit.domain.collaboration import (
    Comment,
    Invitation,
    JobInfo,
    Note,
    Record,
    ShareInfo,
    Workspace,
)
from spacefit.domain.model import FurnitureRevision, PlanRevision
from spacefit.domain.search import Scope
from spacefit.domain.views import Snapshot
from spacefit.repository.db import access, audit, uid
from spacefit.repository.identity import create_project, fingerprint
from spacefit.repository.jobs import enqueue
from spacefit.repository.projects import PgProjects
from spacefit.repository.search import snapshot
from spacefit.service.errors import BadInput, Forbidden, Missing


class PgCollaboration(PgProjects):
    def create(self, org: str, actor: str, name: str, guest: bool) -> str:
        with self.db.transaction() as conn:
            return create_project(conn, org, actor, name, guest).project

    def invite(self, scope: Scope, invitation: Invitation) -> None:
        with self.db.transaction() as conn:
            if access(conn, scope, True) != "owner":
                raise Forbidden("Приглашения доступны владельцу")
            conn.execute(
                """INSERT INTO invitations(org,project,email,role,expires_at)
                VALUES(%s,%s,%s,%s,now()+interval '7 days') ON CONFLICT(org,project,email)
                DO UPDATE SET role=excluded.role,expires_at=excluded.expires_at""",
                (scope.org, scope.project, invitation.email.casefold(), invitation.role),
            )
            audit(conn, scope, "project.invite", invitation.role)

    def history(self, scope: Scope) -> Workspace:
        with self.db.transaction() as conn:
            access(conn, scope)
            keys = scope.org, scope.project
            plans = conn.execute(
                """SELECT body FROM plan_revisions WHERE org=%s AND project=%s
                ORDER BY created_at DESC LIMIT 100""",
                keys,
            ).fetchall()
            furniture = conn.execute(
                "SELECT body FROM furniture WHERE org=%s AND project=%s ORDER BY created_at DESC LIMIT 100",
                keys,
            ).fetchall()
            layouts = conn.execute(
                """SELECT l.id,l.search_id,p.body->>'title' AS title,l.plan_id,l.body->'clearanceMm' AS clearance_mm,
                l.body->>'status' AS status,l.stale,l.created_at FROM layouts l
                JOIN plan_revisions p ON (p.org,p.project,p.id)=(l.org,l.plan_project,l.plan_id)
                WHERE l.org=%s AND l.project=%s ORDER BY l.created_at DESC LIMIT 200""",
                keys,
            ).fetchall()
            comments = conn.execute(
                """SELECT id,layout_id,object_id,body,actor,created_at FROM comments
                WHERE org=%s AND project=%s ORDER BY created_at DESC LIMIT 200""",
                keys,
            ).fetchall()
            shares = conn.execute(
                """SELECT id,layout_id,expires_at FROM shares WHERE org=%s AND project=%s
                AND revoked_at IS NULL AND expires_at>now() ORDER BY expires_at""",
                keys,
            ).fetchall()
            assets = conn.execute(
                "SELECT id,mime,bytes AS size,sha256,pages FROM assets WHERE org=%s AND project=%s ORDER BY created_at DESC",
                keys,
            ).fetchall()
            return Workspace(
                plans=tuple(PlanRevision.model_validate(r["body"]) for r in plans),
                furniture=tuple(FurnitureRevision.model_validate(r["body"]) for r in furniture),
                layouts=tuple(Record.model_validate(r) for r in layouts),
                comments=tuple(Comment.model_validate(r) for r in comments),
                shares=tuple(ShareInfo.model_validate(r) for r in shares),
                assets=tuple(Asset.model_validate(r) for r in assets),
            )

    def comment(self, scope: Scope, note: Note) -> str:
        with self.db.transaction() as conn:
            access(conn, scope, True)
            layout = snapshot(conn, scope.org, scope.project, note.layout_id)
            plan = layout.plan
            identifiers = (
                {o.id for o in plan.rooms}
                | {o.id for o in plan.windows}
                | {o.id for o in plan.obstacles}
                | {o.id for o in plan.doors}
                | {o.id for o in layout.furniture.items}
            )
            if note.object_id not in identifiers:
                raise BadInput("objectId", "Выберите объект этой версии")
            identifier = uid()
            conn.execute(
                """INSERT INTO comments(org,project,id,layout_id,object_id,body,actor)
                VALUES(%s,%s,%s,%s,%s,%s,%s)""",
                (
                    scope.org,
                    scope.project,
                    identifier,
                    note.layout_id,
                    note.object_id,
                    note.body,
                    scope.actor,
                ),
            )
            audit(conn, scope, "comment.add", identifier)
            return identifier

    def share(self, scope: Scope, token: str, layout_id: str, hours: int) -> tuple[str, datetime]:
        with self.db.transaction() as conn:
            access(conn, scope, True, lock=True)
            snapshot(conn, scope.org, scope.project, layout_id)
            project = conn.execute(
                "SELECT expires_at FROM projects WHERE org=%s AND id=%s",
                (scope.org, scope.project),
            ).fetchone()
            expiry = datetime.now(UTC) + timedelta(hours=hours)
            if project and project["expires_at"]:
                expiry = min(expiry, project["expires_at"])
            identifier = uid()
            conn.execute(
                "INSERT INTO shares(id,digest,org,project,layout_id,expires_at) VALUES(%s,%s,%s,%s,%s,%s)",
                (identifier, fingerprint(token), scope.org, scope.project, layout_id, expiry),
            )
            audit(conn, scope, "share.create", identifier)
            return identifier, expiry

    def shared(self, token: str) -> Snapshot:
        with self.db.transaction() as conn:
            row = conn.execute(
                """SELECT s.org,s.project,s.layout_id,s.unit_id FROM shares s
                JOIN projects p ON (p.org,p.id)=(s.org,s.project)
                JOIN organizations o ON o.id=s.org
                WHERE s.digest=%s AND s.revoked_at IS NULL AND s.expires_at>now()
                AND (p.expires_at IS NULL OR p.expires_at>now()) AND o.enabled""",
                (fingerprint(token),),
            ).fetchone()
            if not row:
                raise Missing("Ссылка отозвана или срок действия истёк")
            result = snapshot(conn, row["org"], row["project"], row["layout_id"])
            if row["unit_id"]:
                result = result.model_copy(
                    update={"units": tuple(u for u in result.units if u.id == row["unit_id"])}
                )
            return result.model_copy(
                update={"plan": result.plan.model_copy(update={"reviewed_by": "checked"})}
            )

    def revoke_share(self, scope: Scope, identifier: str) -> None:
        with self.db.transaction() as conn:
            access(conn, scope, True)
            row = conn.execute(
                "UPDATE shares SET revoked_at=now() WHERE org=%s AND project=%s AND id=%s RETURNING id",
                (scope.org, scope.project, identifier),
            ).fetchone()
            if not row:
                raise Missing("Ссылка не найдена")
            audit(conn, scope, "share.revoke", identifier)

    def export(self, scope: Scope, layout_id: str) -> str:
        with self.db.transaction() as conn:
            access(conn, scope)
            snapshot(conn, scope.org, scope.project, layout_id)
            identifier = enqueue(conn, scope, "export", {"layoutId": layout_id})
            audit(conn, scope, "export.start", identifier)
            return identifier

    def job(self, scope: Scope, identifier: str) -> JobInfo:
        with self.db.transaction() as conn:
            access(conn, scope)
            row = conn.execute(
                """SELECT id,kind,state,error_code AS error,output FROM jobs
                WHERE org=%s AND project=%s AND id=%s AND kind IN ('extract','export','import','resync')""",
                (scope.org, scope.project, identifier),
            ).fetchone()
            if not row:
                raise Missing("Задание недоступно")
            return JobInfo.model_validate(row)

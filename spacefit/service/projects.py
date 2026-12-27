from datetime import datetime
from secrets import token_urlsafe
from typing import Protocol

from pydantic import ValidationError

from spacefit.domain.collaboration import (
    Invitation,
    JobInfo,
    Note,
    PlanEdit,
    Shared,
    ShareRequest,
    Workspace,
)
from spacefit.domain.model import PlanRevision
from spacefit.domain.search import Scope
from spacefit.domain.views import SessionInfo, Snapshot, Started
from spacefit.service.access import Mailer
from spacefit.service.errors import BadInput, Forbidden, Missing, Unavailable
from spacefit.service.ports import BlobStore
from spacefit.service.search import RevisionWriter


class ProjectStore(Protocol):
    def create(self, org: str, actor: str, name: str, guest: bool) -> str: ...
    def history(self, scope: Scope) -> Workspace: ...
    def delete(self, scope: Scope) -> str: ...
    def comment(self, scope: Scope, note: Note) -> str: ...
    def invite(self, scope: Scope, invitation: Invitation) -> None: ...
    def share(
        self, scope: Scope, token: str, layout_id: str, hours: int
    ) -> tuple[str, datetime]: ...
    def shared(self, token: str) -> Snapshot: ...
    def revoke_share(self, scope: Scope, identifier: str) -> None: ...
    def export(self, scope: Scope, layout_id: str) -> str: ...
    def job(self, scope: Scope, identifier: str) -> JobInfo: ...


class ProjectService:
    def __init__(
        self,
        repo: ProjectStore,
        plans: RevisionWriter,
        origin: str,
        mail: Mailer,
        store: BlobStore | None,
    ):
        self.repo = repo
        self.plans = plans
        self.origin = origin
        self.mail = mail
        self.store = store

    def create(self, info: SessionInfo, name: str) -> Started:
        if info.widget_complex:
            raise Forbidden("Откройте полный сайт")
        return Started(id=self.repo.create(info.org, info.actor, name, not info.email))

    def invite(self, info: SessionInfo, scope: Scope, invitation: Invitation) -> None:
        if not info.email:
            raise Forbidden("Чтобы пригласить участника, войдите по почте")
        self.repo.invite(scope, invitation)
        brand = info.site.brand.title if info.site else "SpaceFit"
        self.mail.send(
            invitation.email,
            f"Приглашение в проект {brand}",
            f"Вас пригласили в проект {brand}. Войдите по этому адресу в течение 7 дней.\n\n{self.origin}/?org={info.org}",
        )

    def append(self, scope: Scope, edit: PlanEdit) -> Started:
        plan = edit.plan
        if plan.source != "manual" or edit.asset_id:
            raise BadInput("source", "Для исходника нужна проверка масштаба")
        try:
            revised = PlanRevision.model_validate(
                {
                    **plan.model_dump(),
                    "checked": edit.confirmed,
                    "reviewed_by": scope.actor if edit.confirmed else None,
                    "extractor": "manual",
                }
            )
        except ValidationError as error:
            raise BadInput("plan", "Проверьте контуры и привязку дверей к стенам") from error
        self.plans.append(scope, revised, edit.expected)
        return Started(id=plan.id)

    def share(self, scope: Scope, request: ShareRequest) -> Shared:
        token = token_urlsafe(32)
        key, expiry = self.repo.share(scope, token, request.layout_id, request.hours)
        return Shared(id=key, url=f"{self.origin}/#share={token}", expires_at=expiry)

    def export(self, scope: Scope, layout_id: str) -> Started:
        if self.store is None:
            raise Unavailable("Не подключено хранилище отчётов")
        return Started(id=self.repo.export(scope, layout_id))

    def download(self, scope: Scope, identifier: str) -> bytes:
        job = self.repo.job(scope, identifier)
        if self.store is None or job.kind != "export" or job.state != "complete":
            raise Missing("Отчёт ещё не готов")
        return self.store.read(scope, f"exports/{identifier}.pdf")

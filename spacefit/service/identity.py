from secrets import token_urlsafe
from typing import Protocol

from spacefit.domain.search import Scope
from spacefit.domain.views import SessionInfo
from spacefit.service.errors import Forbidden, Missing, Unauthenticated


class Identity(Protocol):
    def resolve(self, token: str) -> SessionInfo | None: ...
    def guest(self, org: str, token: str, complex_id: str | None = None) -> SessionInfo: ...
    def revoke(self, token: str) -> None: ...


def authorize(info: SessionInfo, project: str | None, *, write: bool = False) -> Scope:
    found = (
        next((p for p in info.projects if p.id == project), None)
        if project
        else next(iter(info.projects), None)
    )
    if found is None:
        raise Missing("Выберите доступный проект")
    if write and found.role == "viewer":
        raise Forbidden("Доступен только просмотр")
    return Scope(org=info.org, project=found.id, actor=info.actor)


def privileged(info: SessionInfo, *roles: str, second_factor: bool = True) -> Scope:
    if info.role not in roles or info.widget_complex:
        raise Forbidden("У вас нет прав на это действие")
    if second_factor and not info.elevated:
        raise Forbidden("Подтвердите действие вторым фактором")
    return Scope(org=info.org, project="catalog", actor=info.actor)


class IdentityService:
    def __init__(self, repo: Identity, tenant: str):
        self.repo = repo
        self.tenant = tenant

    def open(
        self, token: str | None, org: str | None = None, complex_id: str | None = None
    ) -> tuple[str, SessionInfo]:
        target = org or self.tenant
        if token:
            existing = self.repo.resolve(token)
            if (
                existing
                and existing.org == (org or existing.org)
                and existing.widget_complex == complex_id
            ):
                return token, existing
        token = token_urlsafe(32)
        return token, self.repo.guest(target, token, complex_id)

    def require(self, token: str | None) -> SessionInfo:
        info = self.repo.resolve(token) if token else None
        if not info:
            raise Unauthenticated("Сессия истекла. Откройте проект заново.")
        return info

    def sign_out(self, token: str | None) -> None:
        if token:
            self.repo.revoke(token)

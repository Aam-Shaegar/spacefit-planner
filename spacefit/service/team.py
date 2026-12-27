from secrets import token_urlsafe
from time import time
from typing import Protocol

from spacefit.domain.search import Scope
from spacefit.domain.team import Confirm, Enrollment, Issued, NewMember, TeamList, Ticket
from spacefit.domain.views import SessionInfo
from spacefit.service.errors import Forbidden, Unavailable


class StaffStore(Protocol):
    def pending(self, scope: Scope) -> tuple[Ticket, ...]: ...
    def invite(self, scope: Scope, body: NewMember, code: str) -> Ticket: ...
    def cancel(self, scope: Scope, key: str) -> None: ...
    def accept(self, info: SessionInfo, session: str, code: str) -> str: ...
    def prepare(
        self, info: SessionInfo, session: str, key: str, code: str, sealed: bytes
    ) -> None: ...
    def pending_key(self, info: SessionInfo, session: str, key: str) -> bytes: ...
    def finish(
        self, info: SessionInfo, session: str, key: str, sealed: bytes, tick: int
    ) -> None: ...


class Authenticator(Protocol):
    @property
    def enabled(self) -> bool: ...
    def setup(self, info: SessionInfo, key: str) -> tuple[Enrollment, bytes]: ...
    def verify(
        self, org: str, actor: str, code: str, now: int, sealed: bytes | None = None
    ) -> bool: ...


class TeamService:
    def __init__(self, repo: StaffStore, factor: Authenticator, email: bool):
        self.repo = repo
        self.factor = factor
        self.enabled = bool(email and factor.enabled)

    def require(self) -> None:
        if not self.enabled:
            raise Unavailable("Для приглашений подключите почту и ключ регистрации сотрудников")

    def listing(self, scope: Scope) -> TeamList:
        return TeamList(enabled=self.enabled, pending=self.repo.pending(scope))

    def issue(self, scope: Scope, body: NewMember) -> Issued:
        self.require()
        code = token_urlsafe(24)
        ticket = self.repo.invite(scope, body, code)
        return Issued(**ticket.model_dump(), code=code)

    def start(self, info: SessionInfo, session: str, code: str) -> Enrollment:
        self.require()
        if not info.email or info.role or not info.staff_invited:
            raise Forbidden("Войдите по адресу, на который выдано приглашение")
        key = self.repo.accept(info, session, code)
        output, sealed = self.factor.setup(info, key)
        self.repo.prepare(info, session, key, code, sealed)
        return output

    def complete(self, info: SessionInfo, session: str, body: Confirm) -> None:
        self.require()
        sealed = self.repo.pending_key(info, session, body.id)
        now = int(time())
        if not self.factor.verify(info.org, info.actor, body.code, now, sealed):
            raise Forbidden("Проверьте одноразовый код")
        self.repo.finish(info, session, body.id, sealed, now // 30)

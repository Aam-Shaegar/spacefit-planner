from secrets import token_urlsafe
from time import time
from typing import Protocol

from spacefit.domain.views import SessionInfo
from spacefit.service.errors import Forbidden, TooMany


class Mailer(Protocol):
    def send(self, email: str, subject: str, body: str) -> None: ...


class SecondFactor(Protocol):
    def verify(
        self, org: str, actor: str, code: str, now: int, sealed: bytes | None = None
    ) -> bool: ...


class AccountStore(Protocol):
    def issue(
        self, info: SessionInfo, token: str, email: str, keep_draft: bool = False
    ) -> None: ...
    def exchange(self, token: str, new_session: str) -> SessionInfo: ...
    def enrolled(self, org: str, actor: str) -> bytes | None: ...
    def elevate(self, token: str, tick: int, sealed: bytes | None = None) -> None: ...
    def allow(self, bucket: str, limit: int, seconds: int) -> bool: ...


class AccountService:
    def __init__(self, store: AccountStore, mail: Mailer, factor: SecondFactor, origin: str):
        self.store = store
        self.mail = mail
        self.factor = factor
        self.origin = origin

    def throttle(self, key: str, limit: int, seconds: int = 60) -> None:
        if not self.store.allow(key, limit, seconds):
            raise TooMany("Слишком много запросов. Повторите позже.")

    def request(self, info: SessionInfo, email: str, keep_draft: bool = False) -> None:
        if info.widget_complex:
            raise Forbidden("Откройте полную версию для входа")
        email = email.casefold()
        if info.email and info.email != email:
            raise Forbidden("Сначала выйдите из профиля")
        self.throttle(f"email/{email}", 3, 600)
        self.throttle(f"actor/{info.actor}", 4, 600)
        token = token_urlsafe(32)
        self.store.issue(info, token, email, keep_draft)
        self.mail.send(
            email,
            "Вход в " + (info.site.brand.title if info.site else "SpaceFit"),
            f"Откройте ссылку в течение 15 минут.\n\n{self.origin}/#login={token}\n\nЕсли вы не запрашивали вход, проигнорируйте это письмо.",
        )

    def verify(self, token: str) -> tuple[str, SessionInfo]:
        session = token_urlsafe(32)
        return session, self.store.exchange(token, session)

    def elevate(self, info: SessionInfo, session: str, code: str) -> None:
        self.throttle(f"factor/{info.actor}", 5, 300)
        now = int(time())
        sealed = self.store.enrolled(info.org, info.actor)
        if (
            not info.role
            or not info.email
            or not self.factor.verify(info.org, info.actor, code, now, sealed)
        ):
            raise Forbidden("Проверьте одноразовый код")
        self.store.elevate(session, now // 30, sealed)

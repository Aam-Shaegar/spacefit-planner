from hashlib import sha256
from secrets import token_urlsafe
from typing import Protocol

from spacefit.domain.catalog import valid_origin
from spacefit.domain.pilot import Analysis
from spacefit.domain.search import Scope, Unit
from spacefit.domain.views import SessionInfo
from spacefit.domain.widget import (
    Campaign,
    Choice,
    TrialBoard,
    TrialConfig,
    TrialCost,
    WidgetRequest,
    WidgetSession,
)
from spacefit.service.errors import BadInput, Forbidden


class WidgetStore(Protocol):
    def allowed(self, org: str, complex_id: str, parent: str) -> bool: ...
    def open(self, request: WidgetRequest, token: str, visitor: str | None) -> SessionInfo: ...
    def listings(self, scope: Scope, complex_id: str) -> tuple[Unit, ...]: ...
    def choose(self, scope: Scope, choice: Choice, info: SessionInfo) -> None: ...
    def dashboard(self, scope: Scope) -> TrialBoard: ...
    def analysis(self, scope: Scope, trial: str) -> Analysis: ...
    def start(self, scope: Scope, campaign: Campaign, config: TrialConfig) -> str: ...
    def stop(self, scope: Scope, trial: str) -> None: ...
    def costs(self, scope: Scope, trial: str, data: TrialCost) -> None: ...


class Widgets:
    def __init__(self, repo: WidgetStore):
        self.repo = repo

    def check(self, org: str, complex_id: str, parent: str) -> None:
        try:
            origin = valid_origin(parent)
        except ValueError as error:
            raise Forbidden("Требуется точный адрес разрешённого сайта") from error
        if not self.repo.allowed(org, complex_id, origin):
            raise Forbidden("Встраивание для этого сайта отключено")

    def connect(self, request: WidgetRequest) -> WidgetSession:
        self.check(request.org, request.complex_id, request.parent)
        token = token_urlsafe(32)
        visitor = (
            sha256(f"{request.org}/{request.complex_id}/{request.visitor}".encode()).hexdigest()
            if request.visitor
            else None
        )
        return WidgetSession(token=token, session=self.repo.open(request, token, visitor))

    def start(self, scope: Scope, campaign: Campaign) -> str:
        if not campaign.confirmed:
            raise BadInput("confirmed", "Подтвердите параметры эксперимента")
        return self.repo.start(scope, campaign, TrialConfig())

    def ordinary(self, scope: Scope, user: SessionInfo) -> tuple[Unit, ...]:
        if not user.widget_complex or user.variant != "standard":
            raise Forbidden("Обычный каталог доступен в контрольной группе")
        return self.repo.listings(scope, user.widget_complex)

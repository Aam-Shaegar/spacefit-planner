from collections.abc import Callable, Iterator
from typing import Protocol

from spacefit.domain.handoff import Activity, Handoff, HandoffRequest, Handoffs
from spacefit.domain.search import Scope
from spacefit.service.errors import BadInput, Conflict


class Permissions(Protocol):
    def list_handoffs(self, scope: Scope) -> Handoffs: ...
    def prepare_handoff(self, scope: Scope, request: HandoffRequest) -> Handoff: ...
    def revoke_handoff(self, scope: Scope, identifier: str) -> None: ...


class Custody(Protocol):
    def export(
        self,
        org: str,
        identifier: str,
        recipient_digest: str,
        seal: Callable[[Iterator[bytes]], str],
    ) -> str: ...
    def suspend(self, org: str, identifier: str) -> Activity: ...
    def resume(self, org: str, identifier: str) -> None: ...


def authorize(request: Handoff, command: HandoffRequest) -> None:
    if (
        request.state != "ready"
        or request.kind != command.kind
        or request.revision != command.revision
        or request.recipient_digest != command.recipient_digest
        or request.id != command.id
    ):
        raise Conflict(request.revision)


def ensure_quiet(activity: Activity) -> None:
    if activity.waiting:
        raise BadInput("activity", "Дождитесь фоновых задач и сверки заявок, встреч и заказов.")

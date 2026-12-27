from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from spacefit.service.access import Mailer
from spacefit.service.errors import Unavailable


@dataclass(frozen=True)
class Notice:
    id: str
    lease: str
    email: str | None = field(repr=False)
    company: str
    audience: str
    stage: str
    visit: datetime
    zone: str
    unit: str
    identifier: str

    def message(self) -> tuple[str, str]:
        stamp = self.visit.astimezone(ZoneInfo(self.zone)).strftime("%d.%m.%Y в %H:%M")
        if self.audience == "desk":
            title = (
                "Покупатель отменил просмотр"
                if self.stage == "cancelled"
                else "Новая заявка на просмотр"
            )
            action = "Проверьте запись в разделе «Продажи» в кабинете компании."
        else:
            title = "Просмотр подтверждён" if self.stage == "confirmed" else "Просмотр отменён"
            action = "Актуальный статус доступен на сайте компании в разделе «Мои просмотры». Там же можно отключить уведомления об этой заявке."
        return (
            self.company + " · " + title,
            f"{title}.\nКвартира {self.unit}. Заявка № {self.identifier[:10]}.\n"
            f"Время встречи — {stamp} ({self.zone}).\n\n{action}\n\n{self.company}",
        )


class NoticeStore(Protocol):
    def take(self) -> Notice | None: ...
    def finish(self, notice: Notice, state: str) -> None: ...


class NoticeDelivery:
    def __init__(self, store: NoticeStore, mail: Mailer):
        self.store = store
        self.mail = mail

    def once(self) -> bool:
        notice = self.store.take()
        if not notice:
            return False
        state = "skipped"
        if notice.email:
            try:
                self.mail.send(notice.email, *notice.message())
                state = "sent"
            except Unavailable:
                state = "pending"
        self.store.finish(notice, state)
        return True

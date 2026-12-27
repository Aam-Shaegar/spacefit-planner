import hmac
from hashlib import sha256
from secrets import randbelow
from typing import Protocol
from uuid import uuid4

from spacefit.domain.calendar import INBOX, Calendar, Slots
from spacefit.domain.search import Job, Scope
from spacefit.domain.views import SessionInfo, Snapshot, Started
from spacefit.domain.visits import (
    Assignment,
    ChannelStatus,
    ConnectionProfile,
    Contact,
    CrmMessage,
    Decision,
    Lead,
    Outcome,
    Pending,
    Proof,
    Receipt,
    Sale,
    SalesPage,
    SalesQuery,
    Submission,
    Withdrawal,
)
from spacefit.domain.widget import Choice
from spacefit.service.access import Mailer
from spacefit.service.errors import BadInput, Forbidden, Unavailable
from spacefit.service.partners import Profiles


class Crm(Protocol):
    def upsert_lead(
        self, profile: ConnectionProfile, message: CrmMessage | Withdrawal
    ) -> Receipt: ...


class LeadStore(Protocol):
    def calendar(self, org: str) -> Calendar: ...
    def slots(
        self, scope: Scope, info: SessionInfo, choice: Choice, channels: set[str]
    ) -> Slots: ...
    def challenge(self, scope: Scope, identifier: str, address: str, digest: str) -> None: ...
    def verify(self, scope: Scope, identifier: str, digest: str) -> Contact | None: ...
    def submit(
        self,
        scope: Scope,
        info: SessionInfo,
        body: Submission,
        key: str,
        fingerprint_hash: str,
        identifier: str,
        grant: str,
        channels: set[str],
    ) -> Lead: ...
    def silence(self, scope: Scope, identifier: str) -> Lead: ...
    def mine(self, scope: Scope) -> tuple[Lead, ...]: ...
    def board(self, scope: Scope) -> tuple[Sale, ...]: ...
    def query(self, scope: Scope, filters: SalesQuery) -> SalesPage: ...
    def assign(self, scope: Scope, identifier: str, body: Assignment) -> Sale: ...
    def layout(self, scope: Scope, identifier: str) -> Snapshot: ...
    def decide(
        self, scope: Scope, identifier: str, decision: Decision, buyer: bool = False
    ) -> Lead: ...
    def record(self, org: str, channel: str, outcome: Outcome) -> str: ...
    def retry(self, scope: Scope, identifier: str) -> str: ...
    def pending(self, job: Job, grant: str) -> Pending | None: ...
    def acknowledge(self, job: Job, receipt: Receipt) -> None: ...


class LeadService:
    def __init__(
        self, repo: LeadStore, profiles: Profiles, secret: str, mail: Mailer, email_ready: bool
    ):
        self.repo = repo
        self.profiles = profiles
        if profiles.entries and len(secret) < 32:
            raise ValueError("Нужен ключ подтверждения адреса и выдачи временных ссылок")
        self.secret = secret.encode()
        self.mail = mail
        self.email_ready = email_ready
        self.inbox_ready = email_ready and len(secret) >= 32

    def digest(self, value: str) -> str:
        return hmac.digest(self.secret, value.encode(), "sha256").hex()

    def channels(self, org: str) -> set[str]:
        channels = self.profiles.available(org)
        if self.inbox_ready:
            channels.add(INBOX)
        return channels

    def slots(self, scope: Scope, info: SessionInfo, choice: Choice) -> Slots:
        return self.repo.slots(scope, info, choice, self.channels(scope.org))

    def status(self, scope: Scope) -> ChannelStatus:
        channel = self.repo.calendar(scope.org).channel
        return ChannelStatus(
            enabled=channel in self.channels(scope.org),
            email_ready=self.email_ready,
            internal=channel == INBOX,
        )

    def send(self, scope: Scope, email: str) -> Started:
        calendar = self.repo.calendar(scope.org)
        if calendar.channel not in self.channels(scope.org) or not self.email_ready:
            raise Unavailable("Почта или приём заявок не подключены")
        identifier = uuid4().hex
        code = f"{randbelow(1000000):06d}"
        self.repo.challenge(
            scope, identifier, email.casefold(), self.digest("code/" + identifier + "/" + code)
        )
        self.mail.send(
            email,
            calendar.title + " · Подтверждение почты для просмотра",
            f"Код {code} действует 10 минут. Никому его не сообщайте. Если вы не запрашивали просмотр, проигнорируйте письмо.",
        )
        return Started(id=identifier)

    def verify(self, scope: Scope, body: Proof) -> Contact:
        result = self.repo.verify(
            scope, body.challenge, self.digest("code/" + body.challenge + "/" + body.code)
        )
        if not result:
            raise Forbidden("Код неверен, исчерпаны попытки или время истекло")
        return result

    def submit(self, scope: Scope, info: SessionInfo, body: Submission, key: str) -> Lead:
        if not body.consent:
            raise BadInput("consent", "Подтвердите передачу данных менеджеру")
        identifier = uuid4().hex
        grant = self.digest("lead/" + scope.org + "/" + identifier)
        omitted: set[str] = set()
        if body.settings_version is None:
            omitted.add("settings_version")
        if not body.updates:
            omitted.add("updates")
        original = body.model_dump_json(exclude=omitted)
        request_hash = sha256(original.encode()).hexdigest()
        return self.repo.submit(
            scope,
            info,
            body,
            key,
            request_hash,
            identifier,
            grant,
            self.channels(scope.org),
        )


class Delivery:
    def __init__(self, leads: LeadService, client: Crm, origin: str):
        self.leads = leads
        self.client = client
        self.origin = origin

    def run(self, job: Job) -> dict:
        identifier = job.payload["leadId"]
        grant = self.leads.digest("lead/" + job.scope.org + "/" + identifier)
        pending = self.leads.repo.pending(job, grant)
        if not pending:
            return {"alreadyHandled": True}
        profile = self.leads.profiles.resolve(job.scope.org, pending.profile)
        message = pending.message
        if isinstance(message, CrmMessage) and message.expires_at:
            message = message.model_copy(update={"layout_url": self.origin + "/#share=" + grant})
        receipt = self.client.upsert_lead(profile, message)
        if receipt.lead_id != identifier or receipt.event_id != message.event_id:
            raise Unavailable("Подтверждение для другой заявки")
        self.leads.repo.acknowledge(job, receipt)
        return {"delivered": True, "event": message.event_id}

from base64 import b64decode, b64encode
from binascii import Error
from hashlib import sha256
from typing import Protocol

from spacefit.domain.catalog import Organization
from spacefit.domain.company import Appearance, ChangeSettings, CompanyState, Configuration, Setup
from spacefit.domain.launch import LaunchChange, LaunchStatus
from spacefit.domain.search import Scope
from spacefit.service.errors import BadInput
from spacefit.service.partners import Profiles


class CompanyStore(Protocol):
    def launch(
        self, scope: Scope, environment: str, change: LaunchChange | None = None
    ) -> LaunchStatus: ...
    def state(self, scope: Scope) -> CompanyState: ...
    def previous(self, scope: Scope, version: int) -> Configuration: ...
    def save(self, scope: Scope, change: ChangeSettings, image: bytes | None) -> CompanyState: ...
    def logo(self, org: str, digest: str) -> bytes: ...


class LogoInspector(Protocol):
    def logo(self, data: bytes) -> bytes: ...


class CompanyService:
    def __init__(
        self,
        repo: CompanyStore,
        inspector: LogoInspector,
        crm: Profiles,
        payment: Profiles,
        *,
        storage: bool,
        email: bool,
        inbox_ready: bool,
        recognition: bool,
        environment: str,
        origin: str,
    ):
        self.repo = repo
        self.inspector = inspector
        self.crm = crm
        self.payment = payment
        self.storage = storage
        self.email = email
        self.inbox_ready = inbox_ready
        self.recognition = recognition
        self.environment = environment
        self.origin = origin

    def launch(self, scope: Scope, change: LaunchChange | None = None) -> LaunchStatus:
        return self.repo.launch(scope, self.environment, change)

    def report(self, scope: Scope, state: CompanyState | None = None) -> Setup:
        current = state or self.repo.state(scope)
        return Setup(
            **current.model_dump(),
            crm=tuple(sorted(self.crm.available(scope.org))),
            payment=tuple(sorted(self.payment.available(scope.org))),
            storage=self.storage,
            email=self.email,
            inbox_ready=self.inbox_ready,
            recognition=self.recognition,
            development=self.environment == "development",
        )

    def logo_bytes(self, value: str) -> bytes:
        try:
            data = b64decode(value, validate=True)
        except (ValueError, Error) as exc:
            raise BadInput("image", "Файл логотипа повреждён") from exc
        if len(data) > 1024**2:
            raise BadInput("image", "Логотип должен быть не больше 1 МиБ")
        return self.inspector.logo(data)

    def preview(self, style: Appearance) -> Appearance:
        if style.image is None:
            return style
        image = b64encode(self.logo_bytes(style.image)).decode("ascii")
        return style.model_copy(update={"image": image})

    def configure(self, scope: Scope, org: Organization) -> None:
        current = self.repo.state(scope)
        self.save(
            scope,
            ChangeSettings(
                profile=current.profile.model_copy(update={"organization": org}),
                expected_version=current.version,
            ),
        )

    def save(self, scope: Scope, change: ChangeSettings) -> Setup:
        profile = change.profile
        org = profile.organization
        if profile.experience.booking.internal:
            if org.channels.crm:
                raise BadInput("crm", "Для приёма только в кабинете отключите передачу в CRM")
            if not self.inbox_ready:
                raise BadInput(
                    "booking", "Для приёма заявок нужны SMTP и ключ подтверждения адреса"
                )
        if self.environment != "development" and any(
            not o.startswith("https://") for o in org.domains
        ):
            raise BadInput("domains", "В рабочем контуре виджет требует HTTPS")
        if self.origin in org.domains:
            raise BadInput("domains", "Выберите отдельный сайт для встраивания")
        for field, selected, profiles in (
            ("crm", org.channels.crm, self.crm),
            ("payment", org.channels.payment, self.payment),
        ):
            if selected and selected not in profiles.available(scope.org):
                raise BadInput(field, "Профиль не подключён к этой организации")
        image = None
        if change.image is not None:
            image = self.logo_bytes(change.image)
            brand = profile.experience.brand.model_copy(update={"logo": sha256(image).hexdigest()})
            experience = profile.experience.model_copy(update={"brand": brand})
            change = change.model_copy(
                update={"profile": profile.model_copy(update={"experience": experience})}
            )
        return self.report(scope, self.repo.save(scope, change, image))

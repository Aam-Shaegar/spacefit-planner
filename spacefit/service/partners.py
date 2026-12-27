import hmac
from time import time
from urllib.parse import urlsplit

from pydantic import TypeAdapter, ValidationError

from spacefit.domain.billing import PaymentProfile
from spacefit.domain.model import Value
from spacefit.domain.visits import ConnectionProfile
from spacefit.service.errors import BadInput, Unauthenticated, Unavailable


class Profiles:
    def __init__(self, configuration: str, local: bool, payment: bool = False):
        try:
            profiles: tuple[ConnectionProfile, ...] = (
                TypeAdapter(tuple[PaymentProfile, ...]).validate_json(configuration)
                if payment
                else TypeAdapter(tuple[ConnectionProfile, ...]).validate_json(configuration)
            )
        except ValidationError:
            raise ValueError("Неверная конфигурация интеграции") from None
        self.entries: dict[tuple[str, str], ConnectionProfile] = {}
        secrets = set()
        for profile in profiles:
            if (
                not local
                and isinstance(profile, PaymentProfile)
                and not profile.checkout_origin.startswith("https://")
            ):
                raise ValueError("Для страницы оплаты требуется HTTPS")
            parsed = urlsplit(profile.url)
            if (
                not parsed.hostname
                or parsed.query
                or parsed.fragment
                or parsed.username is not None
                or parsed.password is not None
                or parsed.port == 0
            ):
                raise ValueError("Проверьте адрес интеграции")
            if parsed.scheme != "https" and not (
                local and parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}
            ):
                raise ValueError("Для интеграции требуется HTTPS")
            key = profile.org, profile.id
            if key in self.entries:
                raise ValueError("Повтор профиля интеграции")
            for secret in (profile.key, profile.webhook):
                if secret.get_secret_value() in secrets:
                    raise ValueError("Используйте разные ключи")
                secrets.add(secret.get_secret_value())
            self.entries[key] = profile

    def available(self, org: str) -> set[str]:
        return {key for tenant, key in self.entries if tenant == org}

    def resolve(self, org: str, identifier: str) -> ConnectionProfile:
        profile = self.entries.get((org, identifier))
        if not profile:
            raise Unavailable("Профиль интеграции отключён")
        return profile

    def decode[T: Value](
        self, model: type[T], org: str, identifier: str, body: bytes, timestamp: str, signature: str
    ) -> T:
        profile = self.entries.get((org, identifier))
        if (
            not profile
            or len(timestamp) > 12
            or not timestamp.isascii()
            or not timestamp.isdecimal()
            or abs(int(time()) - int(timestamp)) > 300
        ):
            raise Unauthenticated("Истекло время подтверждения")
        signed = timestamp.encode() + b"." + body
        expected = hmac.digest(profile.webhook.get_secret_value().encode(), signed, "sha256").hex()
        if not hmac.compare_digest(signature.encode(), expected.encode()):
            raise Unauthenticated("Проверьте подпись события")
        try:
            return model.model_validate_json(body)
        except ValidationError as error:
            raise BadInput("event", "Неверный формат события") from error

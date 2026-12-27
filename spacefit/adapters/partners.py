import httpx
from pydantic import ValidationError

from spacefit.domain.billing import Checkout, PaymentLink, PaymentProfile
from spacefit.domain.model import Value
from spacefit.domain.visits import ConnectionProfile, CrmMessage, Receipt, Withdrawal
from spacefit.service.errors import BadInput, Unavailable


def exchange[T: Value](
    model: type[T], profile: ConnectionProfile, method: str, path: str, key: str, body: Value
) -> T:
    address = profile.url.rstrip("/") + path
    try:
        with httpx.stream(
            method,
            address,
            json=body.model_dump(mode="json", by_alias=True),
            headers={
                "Authorization": "Bearer " + profile.key.get_secret_value(),
                "Idempotency-Key": key,
            },
            timeout=httpx.Timeout(8, connect=3),
            follow_redirects=False,
            trust_env=False,
        ) as response:
            if response.status_code in {408, 429} or response.status_code >= 500:
                raise Unavailable("Партнёр временно недоступен")
            if response.status_code not in {200, 201}:
                raise BadInput("partner", "Получатель отклонил запрос")
            output = bytearray()
            for chunk in response.iter_bytes(chunk_size=8192):
                if len(output) + len(chunk) > 65536:
                    raise BadInput("partner", "Превышен размер ответа")
                output.extend(chunk)
            return model.model_validate_json(bytes(output))
    except (httpx.HTTPError, ValidationError) as error:
        raise Unavailable("Получатель не подтвердил операцию") from error


class CrmClient:
    def upsert_lead(self, profile: ConnectionProfile, message: CrmMessage | Withdrawal) -> Receipt:
        return exchange(
            Receipt, profile, "PUT", "/v1/leads/" + message.lead_id, message.event_id, message
        )


class PaymentClient:
    def checkout(self, profile: PaymentProfile, body: Checkout) -> PaymentLink:
        return exchange(PaymentLink, profile, "POST", "/v1/checkouts", body.order_id, body)

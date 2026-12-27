from typing import Protocol
from urllib.parse import urlsplit

from spacefit.domain.billing import (
    Availability,
    Balance,
    Billing,
    Checkout,
    Offer,
    Order,
    PaymentEvent,
    PaymentLink,
    PaymentProfile,
    Purchase,
    Quote,
    StatementInput,
)
from spacefit.domain.search import Scope, SearchQuery
from spacefit.service.errors import BadInput, Unavailable
from spacefit.service.partners import Profiles


class CheckoutGateway(Protocol):
    def checkout(self, profile: PaymentProfile, body: Checkout) -> PaymentLink: ...


class Orders(Protocol):
    def channel(self, org: str) -> str | None: ...
    def history(self, scope: Scope, offer: Offer | None) -> Balance: ...
    def create(self, scope: Scope, offer: Offer, key: str, channel: str) -> Order: ...
    def find(self, scope: Scope, identifier: str) -> Order: ...
    def attach(self, scope: Scope, link: PaymentLink) -> Order: ...
    def receive(self, org: str, channel: str, event: PaymentEvent) -> str: ...
    def quote(self, scope: Scope, body: SearchQuery) -> Quote: ...
    def change_complex(self, scope: Scope, identifier: str, body: Availability) -> str: ...
    def billing(self, scope: Scope) -> Billing: ...
    def record(self, scope: Scope, request: StatementInput) -> None: ...


class Payments:
    def __init__(self, repo: Orders, profiles: Profiles, client: CheckoutGateway, origin: str):
        self.repo = repo
        self.profiles = profiles
        self.client = client
        self.origin = origin

    def profile(self, scope: Scope) -> PaymentProfile | None:
        channel = self.repo.channel(scope.org)
        if not channel:
            return None
        entry = self.profiles.resolve(scope.org, channel)
        if not isinstance(entry, PaymentProfile):
            raise Unavailable("Проверьте подключение платёжного шлюза")
        return entry

    def balance(self, scope: Scope) -> Balance:
        profile = self.profile(scope)
        return self.repo.history(scope, profile.offer if profile else None)

    def start(self, scope: Scope, offer: Offer, key: str) -> Purchase:
        payment = self.profile(scope)
        if not payment:
            raise Unavailable("Покупка пакетов отключена")
        if offer != payment.offer:
            raise BadInput("offer", "Проверьте актуальную цену и размер пакета")
        return self.checkout(scope, self.repo.create(scope, offer, key, payment.id))

    def checkout(self, scope: Scope, order: Order) -> Purchase:
        if order.status != "pending":
            return Purchase(order=order)
        payment = self.profile(scope)
        if not payment or order.channel != payment.id:
            raise Unavailable("Канал оплаты изменился. Обратитесь в поддержку.")
        body = Checkout(
            order_id=order.id,
            sku=order.sku,
            quantity=order.quantity,
            amount=order.amount,
            currency=order.currency,
            return_url=self.origin + "/#payment=" + order.id,
        )
        link = self.client.checkout(payment, body)
        url = link.checkout_url
        try:
            address = urlsplit(url)
        except ValueError as error:
            raise Unavailable("Проверьте адрес платежа") from error
        if (
            link.order_id != order.id
            or link.amount != order.amount
            or link.currency != order.currency
            or not url.startswith(payment.checkout_origin + "/")
            or address.username is not None
            or "\\" in url
            or any(ord(c) < 33 for c in url)
        ):
            raise Unavailable("Платёжная страница не соответствует заказу")
        updated = self.repo.attach(scope, link)
        return Purchase(order=updated, checkout_url=url if updated.status == "pending" else None)

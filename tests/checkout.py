import json
from datetime import UTC, datetime
from html import escape
from http.server import BaseHTTPRequestHandler
from secrets import token_urlsafe
from threading import Lock


class CheckoutStand:
    def __init__(self):
        self.key = token_urlsafe(34)
        self.signing = token_urlsafe(34)
        self.offer = {"sku": "trial", "amount": 15990, "currency": "RUB", "quantity": 1}
        self.calls = []
        self.received = {}
        self.disconnect = False
        self.redirect = False
        self.lock = Lock()

    def profile(self, address):
        self.address = address
        return json.dumps(
            [
                {
                    "org": "north",
                    "id": "store",
                    "url": address,
                    "checkoutOrigin": address,
                    "offer": self.offer,
                    "key": self.key,
                    "webhook": self.signing,
                }
            ]
        )

    def event(self, order, **fields):
        checkout = self.received[order]
        return {
            "version": 1,
            "eventId": "first-" + order,
            "orderId": order,
            "providerId": "receipt-" + order,
            "amount": checkout["amount"],
            "currency": checkout["currency"],
            "status": "paid",
            "occurredAt": datetime.now(UTC).isoformat(),
            **fields,
        }

    def handler(self):
        stand = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                if (
                    self.path != "/v1/checkouts"
                    or self.headers.get("Authorization") != "Bearer " + stand.key
                ):
                    self.send_error(403)
                    return
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                order = body["orderId"]
                if self.headers.get("Idempotency-Key") != order:
                    self.send_error(400)
                    return
                with stand.lock:
                    stand.calls.append(body)
                    if stand.received.setdefault(order, body) != body:
                        self.send_error(409)
                        return
                    if stand.disconnect:
                        stand.disconnect = False
                        self.close_connection = True
                        return
                redirect = "https://example.invalid/" if stand.redirect else stand.address + "/"
                response = {
                    "orderId": order,
                    "providerId": "receipt-" + order,
                    "amount": body["amount"],
                    "currency": body["currency"],
                    "checkoutUrl": redirect + "pay/" + order,
                }
                content = json.dumps(response).encode()
                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def do_GET(self):
                order = self.path.removeprefix("/pay/")
                if order not in stand.received:
                    self.send_error(404)
                    return
                page = (
                    '<html lang="ru"><body><p>Учебная касса</p><a href="'
                    + escape(stand.received[order]["returnUrl"])
                    + '">Вернуться</a></body></html>'
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=UTF-8")
                self.end_headers()
                self.wfile.write(page.encode())

        return Handler

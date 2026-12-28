import hmac
import json
import re
import socket
from contextlib import contextmanager
from email import message_from_bytes, policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from secrets import token_urlsafe
from threading import Thread
from time import time

from aiosmtpd.controller import Controller


class CrmStand:
    def __init__(self):
        self.leads = {}
        self.calls = []
        self.receipts = {}
        self.connection_lost = False
        self.offline = False
        self.key = token_urlsafe(36)
        self.signing = token_urlsafe(36)

    def profile(self, address):
        return json.dumps(
            [
                {
                    "org": "north",
                    "id": "sales",
                    "url": address,
                    "key": self.key,
                    "webhook": self.signing,
                }
            ]
        )

    def handler(self):
        stand = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_PUT(self):
                if self.headers.get("Authorization") != "Bearer " + stand.key:
                    self.send_error(401)
                    return
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                body = json.loads(raw)
                identifier = body["leadId"]
                event = body["eventId"]
                if (
                    self.path != "/v1/leads/" + identifier
                    or self.headers.get("Idempotency-Key") != event
                ):
                    self.send_error(400)
                    return
                stand.calls.append(body)
                if stand.offline:
                    self.send_error(503)
                    return
                if (
                    identifier not in stand.leads
                    or stand.leads[identifier]["revision"] < body["revision"]
                ):
                    stand.leads[identifier] = body
                response = stand.receipts.setdefault(
                    event,
                    {
                        "leadId": identifier,
                        "eventId": event,
                        "appointmentId": "visit-" + identifier,
                    },
                )
                if stand.connection_lost:
                    stand.connection_lost = False
                    self.close_connection = True
                    return
                data = json.dumps(response).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return Handler


@contextmanager
def serve(stand):
    with ThreadingHTTPServer(("127.0.0.1", 0), stand.handler()) as server:
        thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join(3)


def hook(client, path, key, body, offset=0):
    data = json.dumps(body).encode()
    timestamp = str(int(time()) + offset)
    signature = hmac.digest(key.encode(), timestamp.encode() + b"." + data, "sha256").hex()
    return client.post(
        path,
        content=data,
        headers={
            "X-SpaceFit-Time": timestamp,
            "X-SpaceFit-Signature": signature,
            "Content-Type": "application/json",
        },
    )


class Mailbox:
    def __init__(self):
        self.messages = []
        self.subjects = []

    def login_token(self) -> str:
        assert self.messages, "Письмо для входа не пришло"
        match = re.search(r"#login=([\w-]+)", self.messages[-1])
        assert match is not None, "В письме нет ссылки для входа"
        return match[1]

    def contact_code(self) -> str:
        assert self.messages, "Письмо для подтверждения не пришло"
        match = re.search(r"Код ([0-9]{6})", self.messages[-1])
        assert match is not None, "В письме нет кода подтверждения"
        return match[1]

    async def handle_DATA(self, server, session, envelope):
        message = message_from_bytes(envelope.content, policy=policy.default)
        self.messages.append(message.get_content())
        self.subjects.append(str(message["Subject"]))
        return "250 OK"


@contextmanager
def mailbox_server():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    messages = Mailbox()
    smtp = Controller(messages, hostname="127.0.0.1", port=port)
    smtp.start()
    try:
        yield messages, port
    finally:
        smtp.stop()

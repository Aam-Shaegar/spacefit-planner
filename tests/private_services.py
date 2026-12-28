import json
import os
import re
import ssl
import sys
import time
from email import message_from_bytes, policy
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from secrets import compare_digest

import httpx
import pyotp
from aiosmtpd.controller import Controller

FIXTURES = Path("/fixture")
LETTER = Path("/tmp/letter")
ORIGIN = "https://plans.example.org:8443"


class Box:
    async def handle_DATA(self, server, session, envelope):
        if (
            not session.ssl
            or not session.authenticated
            or envelope.rcpt_tos != ["owner@example.org"]
        ):
            return "550 Invalid test session"
        LETTER.write_bytes(envelope.content)
        return "250 Stored locally"


class Gateway(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def forward(self):
        if self.headers.get("Host") != "plans.example.org:8443":
            self.send_error(400)
            return
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        connection = HTTPConnection("api", 8080, timeout=12)
        headers = {
            k: self.headers[k]
            for k in ("Host", "Origin", "Cookie", "Content-Type", "X-Project-Id", "Idempotency-Key")
            if k in self.headers
        }
        headers["X-Forwarded-Proto"] = "https"
        try:
            connection.request(self.command, self.path, body, headers)
            result = connection.getresponse()
            self.send_response(result.status)
            for name, value in result.getheaders():
                if name.lower() not in (
                    "connection",
                    "transfer-encoding",
                    "content-length",
                    "date",
                    "server",
                ):
                    self.send_header(name, value)
            payload = result.read()
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        finally:
            connection.close()

    do_GET = forward
    do_POST = forward
    do_PUT = forward


def serve():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(FIXTURES / "service.crt", FIXTURES / "service.key")
    credential = (FIXTURES / "smtp").read_bytes()
    mailbox = Controller(
        Box(),
        hostname="0.0.0.0",
        port=2525,
        tls_context=context,
        require_starttls=True,
        auth_required=True,
        auth_require_tls=True,
        auth_callback=lambda method, user, password: (
            user == b"staff" and compare_digest(password, credential)
        ),
    )
    mailbox.start()
    try:
        with ThreadingHTTPServer(("0.0.0.0", 8443), Gateway) as site:
            site.socket = context.wrap_socket(site.socket, server_side=True)
            site.serve_forever()
    finally:
        mailbox.stop()


def exercise():
    invitation = json.load(sys.stdin)
    tls = ssl.create_default_context(cafile=str(FIXTURES / "authority.pem"))
    with httpx.Client(
        base_url=ORIGIN + "/api/v1/",
        verify=tls,
        trust_env=False,
        headers={"Origin": ORIGIN},
        timeout=15,
    ) as session:
        assert not LETTER.exists()
        assert (
            session.get(ORIGIN + "/")
            .raise_for_status()
            .headers["content-type"]
            .startswith("text/html")
        )
        assert (
            session.post("session", headers={"Origin": "https://other.example.org"}).status_code
            == 403
        )
        schema = session.get(ORIGIN + "/openapi.json").raise_for_status().json()
        assert schema["components"]["securitySchemes"]["Browser"] == {
            "type": "apiKey",
            "in": "cookie",
            "name": "sf_session",
        }
        opened = session.post("session").raise_for_status()
        headers = opened.headers["set-cookie"].lower()
        assert "sf_session=" in headers and "secure" in headers and "httponly" in headers
        assert opened.json()["org"] == "river" and not opened.json()["role"]
        assert session.get("admin/setup").status_code == 403
        session.post("auth/email", json={"email": invitation["email"]}).raise_for_status()
        message = message_from_bytes(LETTER.read_bytes(), policy=policy.default)
        assert message["To"] == invitation["email"]
        link = re.search(re.escape(ORIGIN) + r"/#login=([\w-]+)", message.get_content())
        assert link
        token = {"token": link[1]}
        profile = session.post("auth/verify", json=token).raise_for_status().json()
        assert profile["staffInvited"] and profile["role"] is None
        registration = (
            session.post("auth/register", json={"code": invitation["code"]})
            .raise_for_status()
            .json()
        )
        if time.time() % 30 > 27:
            time.sleep(30.1 - time.time() % 30)
        otp = pyotp.TOTP(registration["seed"]).now()
        session.post(
            "auth/register/confirm", json={"id": registration["id"], "code": otp}
        ).raise_for_status()
        before = session.get("admin/setup").raise_for_status().json()
        assert not before["development"] and before["available"] == 0 and not before["recognition"]
        before["profile"]["experience"]["brand"]["title"] = "Квартиры у реки"
        saved = (
            session.put(
                "admin/setup",
                json={"expectedVersion": before["version"], "profile": before["profile"]},
            )
            .raise_for_status()
            .json()
        )
        assert saved["version"] == before["version"] + 1
        unit = dict(
            complexId="trees",
            buildingId="first",
            unitId="t1",
            typeId="green",
            complex="Сады",
            city="Казань",
            building="Корпус 1",
            price=3_500_000,
            rooms=1,
            floor=2,
            status="available",
        )
        assert session.post("admin/units", json=unit).status_code == 201
        assert session.post("admin/units", json=unit).status_code == 422
        card = session.get("admin").raise_for_status().json()
        assert len(card["units"]) == 1 and card["units"][0]["id"] == "t1"
        assert not card["types"][0]["publishedId"]
        Path("/tmp/administrator").write_text(session.cookies["sf_session"])
        with httpx.Client(
            base_url=ORIGIN + "/api/v1/", verify=tls, trust_env=False, timeout=10
        ) as guest:
            fresh = guest.post("session").raise_for_status().json()
            assert fresh["site"]["brand"]["title"] == "Квартиры у реки"
            assert guest.get("admin").status_code == 403
            assert guest.post("auth/verify", json=token).status_code == 401
        print(
            json.dumps(
                {
                    "https": True,
                    "secureCookie": True,
                    "foreignOriginRejected": True,
                    "starttls": True,
                    "mailDeliveredInsideStand": True,
                    "staffActivated": True,
                    "inventoryCreated": True,
                    "duplicateUnitRejected": True,
                    "linkConsumed": True,
                    "brandingPersisted": True,
                    "guestSeparated": True,
                }
            )
        )


def check_connectors(action: str):
    enabled = action != "restored"
    tls = ssl.create_default_context(cafile=str(FIXTURES / "authority.pem"))
    with httpx.Client(
        base_url=ORIGIN + "/api/v1/",
        verify=tls,
        trust_env=False,
        headers={"Origin": ORIGIN},
        timeout=15,
    ) as session:
        session.cookies.set("sf_session", Path("/tmp/administrator").read_text())
        response = session.get("admin/setup").raise_for_status().json()
        if action == "restored":
            assert session.post("session").raise_for_status().json()["recognitionEnabled"]
        assert response["crm"] == (["office"] if enabled else [])
        assert response["payment"] == (["billing"] if enabled else [])
        assert response["profile"]["experience"]["brand"]["title"] == "Квартиры у реки"
        channels = response["profile"]["organization"]["channels"]
        if action == "connected":
            assert not channels["crm"] and not channels["payment"]
            channels.update(crm="office", payment="billing")
        elif action == "disconnect":
            assert channels["crm"] == "office" and channels["payment"] == "billing"
            channels.update(crm=None, payment=None)
        else:
            assert not channels["crm"] and not channels["payment"]
        if enabled:
            result = (
                session.put(
                    "admin/setup",
                    json={"expectedVersion": response["version"], "profile": response["profile"]},
                )
                .raise_for_status()
                .json()
            )
            assert result["profile"]["organization"]["channels"] == channels
        print("checked")


if __name__ == "__main__":
    if os.getenv("SPACEFIT_ISOLATED") != "yes":
        raise SystemExit("Требуется закрытая тестовая сеть")
    if len(sys.argv) > 1 and sys.argv[1] == "check":
        exercise()
    elif len(sys.argv) > 1 and sys.argv[1] in ("connected", "disconnect", "restored"):
        check_connectors(sys.argv[1])
    else:
        serve()

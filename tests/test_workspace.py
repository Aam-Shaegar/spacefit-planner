import io
import os
import re
import socket
from email import message_from_bytes, policy

import httpx
import pyotp
import pytest
from aiosmtpd.controller import Controller
from PIL import Image

from spacefit.example import room_plan
from spacefit.repository.accounts import PgAccounts
from spacefit.repository.identity import PgIdentity
from spacefit.worker import Worker

pytestmark = pytest.mark.integration


def searched(live):
    client, db, settings = live
    client.post("/api/v1/session").raise_for_status()
    job = (
        client.post(
            "/api/v1/searches",
            headers={"Idempotency-Key": "one"},
            json={
                "catalogRevision": "north-42",
                "furnitureRevision": "home-7",
                "route": {"from": "entrance", "to": "balcony", "widthMm": 800},
            },
        )
        .raise_for_status()
        .json()
    )
    worker = Worker(db, settings)
    worker.once(("search",))
    result = client.get("/api/v1/searches/" + job["id"]).json()["results"][0]
    return result["layoutId"], worker


def test_guest_shared_snapshot_comment_and_delete(live):
    client, db, settings = live
    layout, _ = searched(live)
    note = {"layoutId": layout, "objectId": "sofa", "body": "Проверить глубину на просмотре"}
    assert client.post("/api/v1/comments", json=note).status_code == 201
    assert client.post("/api/v1/comments", json={**note, "objectId": "unknown"}).status_code == 422
    shared = (
        client.post("/api/v1/shares", json={"layoutId": layout, "hours": 48})
        .raise_for_status()
        .json()
    )
    history = client.get("/api/v1/workspace").raise_for_status().json()
    assert (
        history["comments"][0]["body"] == note["body"]
        and history["shares"][0]["id"] == shared["id"]
    )
    with httpx.Client(base_url=settings.origin, trust_env=False) as reader:
        data = {"token": shared["url"].split("=")[-1]}
        view = reader.post("/api/v1/shared", json=data).raise_for_status().json()
        assert view["id"] == layout and "comments" not in view
        assert client.delete("/api/v1/shares/" + shared["id"]).status_code == 204
        assert reader.post("/api/v1/shared", json=data).status_code == 404
        fresh = client.post("/api/v1/shares", json={"layoutId": layout}).json()
        assert client.delete("/api/v1/project").status_code == 202
        assert (
            reader.post("/api/v1/shared", json={"token": fresh["url"].split("=")[-1]}).status_code
            == 404
        )
    with db.transaction() as conn:
        for table in ("layouts", "searches", "shares", "comments"):
            assert conn.execute(f"SELECT count(*) n FROM {table}").fetchone()["n"] == 0


def test_private_plan_and_409(live):
    client, db, settings = live
    client.post("/api/v1/session")
    plan = (
        room_plan()
        .model_copy(update={"source": "manual", "checked": False, "reviewed_by": None})
        .model_dump(by_alias=True)
    )
    data = {"plan": plan, "confirmed": True}
    assert client.post("/api/v1/plans", json=data).status_code == 201
    conflict = client.post("/api/v1/plans", json=data)
    assert conflict.status_code == 409 and conflict.json()["current"] == plan["id"]
    query = {
        "catalogRevision": "north-42",
        "planRevisions": [plan["id"]],
        "furnitureRevision": "home-7",
        "route": {"from": "entrance", "to": "balcony", "widthMm": 800},
    }
    job = client.post("/api/v1/searches", headers={"Idempotency-Key": "mine"}, json=query).json()[
        "id"
    ]
    Worker(db, settings).once(("search",))
    card = client.get("/api/v1/searches/" + job).json()["results"][0]
    assert card["status"] == "verified" and not card["unitIds"]
    after = {"plan": {**plan, "id": "second"}, "confirmed": True, "expected": plan["id"]}
    assert client.post("/api/v1/plans", json=after).status_code == 201
    assert client.get("/api/v1/layouts/" + card["layoutId"]).json()["stale"]


def test_pdf_export_and_authorized_picture(live):
    if not os.getenv("SPACEFIT_S3_BUCKET", "").endswith("-test"):
        pytest.skip("Требуется отдельный S3")
    client, _, _ = live
    layout, worker = searched(live)
    buf = io.BytesIO()
    Image.new("RGB", (900, 680), "white").save(buf, "PNG")
    asset = client.post("/api/v1/assets", content=buf.getvalue()).raise_for_status().json()
    assert (
        client.get("/api/v1/assets/" + asset["id"] + "/0?thumb=1").headers["content-type"]
        == "image/png"
    )
    job = client.post(f"/api/v1/layouts/{layout}/exports").raise_for_status().json()["id"]
    assert client.get("/api/v1/exports/" + job).status_code == 404
    worker.once(("export",))
    assert client.get("/api/v1/jobs/" + job).json()["state"] == "complete"
    result = client.get("/api/v1/exports/" + job)
    assert result.content.startswith(b"%PDF-") and len(result.content) > 5000
    import pypdfium2 as pdf

    with pdf.PdfDocument(result.content) as doc:
        page = doc[0]
        text = page.get_textpage().get_text_bounded()
        assert "Диван" in text and "90 см" in text and "Студия у парка" in text
    assert client.delete("/api/v1/project").status_code == 202
    worker.once(("purge",))


class Mailbox:
    def __init__(self):
        self.messages = []

    async def handle_DATA(self, server, session, envelope):
        self.messages.append(
            message_from_bytes(envelope.content, policy=policy.default).get_content()
        )
        return "250 OK"


@pytest.fixture
def mailbox(monkeypatch):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    messages = Mailbox()
    smtp = Controller(messages, hostname="127.0.0.1", port=port)
    monkeypatch.setenv("SPACEFIT_SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("SPACEFIT_SMTP_PORT", str(port))
    monkeypatch.setenv("SPACEFIT_SMTP_TLS", "0")
    smtp.start()
    try:
        yield messages
    finally:
        smtp.stop()


def test_mail_login_and_viewer_role(mailbox, live):
    client, db, settings = live

    def login(browser, address):
        browser.post("/api/v1/session").raise_for_status()
        assert browser.post("/api/v1/auth/email", json={"email": address}).status_code == 202
        token = re.search(r"#login=([\w-]+)", mailbox.messages[-1])[1]
        response = (
            browser.post("/api/v1/auth/verify", json={"token": token}).raise_for_status().json()
        )
        assert browser.post("/api/v1/auth/verify", json={"token": token}).status_code == 401
        return response

    original = login(client, "first@example.com")
    assert original["projects"][0]["expiresAt"] is None
    invite = {"email": "second@example.com", "role": "viewer"}
    assert client.post("/api/v1/invitations", json=invite).status_code == 202
    with httpx.Client(base_url=settings.origin, trust_env=False) as viewer:
        invited = login(viewer, invite["email"])
        assert len(invited["projects"]) == 2
        viewer.headers["X-Project-Id"] = original["projects"][0]["id"]
        assert viewer.get("/api/v1/workspace").status_code == 200
        assert viewer.delete("/api/v1/project").status_code == 403
    store = PgAccounts(db)
    assert store.allow("actor", 1, 60) and not store.allow("actor", 1, 60)


def test_second_factor_single_use(db):
    from spacefit.adapters.mail import TotpVerifier
    from spacefit.service.errors import Forbidden

    identity = PgIdentity(db)
    account = PgAccounts(db)
    identity.guest("north", "session")
    with db.transaction() as conn:
        actor = conn.execute("SELECT actor FROM sessions").fetchone()["actor"]
        conn.execute("INSERT INTO org_roles(org,actor,role) VALUES('north',%s,'admin')", (actor,))
    secret = pyotp.random_base32()
    factor = TotpVerifier({"north/" + actor: secret})
    assert factor.verify("north", actor, pyotp.TOTP(secret).at(300), 300)
    account.elevate("session", 10)
    assert identity.resolve("session").elevated
    with pytest.raises(Forbidden):
        account.elevate("session", 10)

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from secrets import token_urlsafe
from time import time

import httpx
import pyotp
import pytest
from cryptography.fernet import Fernet

from tests.support import FACTOR_TIME
from tests.test_enrollment_code import decode

pytestmark = pytest.mark.integration
API = "/api/v1"
SESSION = API + "/session"
INVITES = API + "/admin/staff-invites"
START = API + "/auth/register"
CONFIRM = START + "/confirm"
FACTOR = API + "/auth/factor"
EMAIL = "staff@example.org"


@pytest.fixture
def team(request, monkeypatch, mailbox):
    monkeypatch.setenv("SPACEFIT_ENROLLMENT_KEY", Fernet.generate_key().decode())
    return (*request.getfixturevalue("operator"), mailbox)


@contextmanager
def login(settings, mailbox, email=EMAIL):
    with httpx.Client(base_url=settings.origin, trust_env=False) as user:
        user.post(SESSION).raise_for_status()
        user.post(API + "/auth/email", json={"email": email}).raise_for_status()
        token = mailbox.login_token()
        profile = user.post(API + "/auth/verify", json={"token": token}).raise_for_status().json()
        yield user, profile


def invite(admin, email=EMAIL, role="sales"):
    response = admin.post(INVITES, json={"email": email, "role": role}).raise_for_status()
    assert response.status_code == 201
    return response.json()


def enroll(user, ticket):
    response = user.post(START, json={"code": ticket["code"]}).raise_for_status()
    assert "no-store" in response.headers["cache-control"]
    setup = response.json()
    assert setup["id"] == ticket["id"]
    return setup


def proof(setup, timestamp=FACTOR_TIME):
    return {"id": setup["id"], "code": pyotp.TOTP(setup["seed"]).at(timestamp)}


def test_team_disabled_without_key(operator):
    admin, *_ = operator
    assert admin.get(INVITES).raise_for_status().json() == {"enabled": False, "pending": []}
    assert admin.post(INVITES, json={"email": EMAIL, "role": "sales"}).status_code == 503


def test_team_issue_verify_and_revoke(team, monkeypatch):
    admin, db, settings, mailbox = team
    ticket = invite(admin)
    listing = admin.get(INVITES).raise_for_status()
    assert listing.json()["pending"][0]["email"] == EMAIL
    assert ticket["code"] not in listing.text
    assert admin.post(INVITES, json={"email": EMAIL, "role": "editor"}).status_code == 409
    with login(settings, mailbox) as (user, profile):
        assert profile["staffInvited"] and profile["role"] is None
        assert user.get(INVITES).status_code == 403
        assert user.post(START, json={"code": token_urlsafe(24)}).status_code == 403
        setup = enroll(user, ticket)
        token = pyotp.parse_uri(decode(setup["qr"]))
        assert isinstance(token, pyotp.TOTP)
        assert token.name == EMAIL and token.secret == setup["seed"]
        assert user.post(SESSION).json()["role"] is None
        body = proof(setup)
        bad = str((int(body["code"]) + 1) % 1000000).zfill(6)
        assert user.post(CONFIRM, json={**body, "code": bad}).status_code == 403
        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = list(pool.map(lambda _: user.post(CONFIRM, json=body).status_code, range(2)))
        assert sorted(codes) == [204, 403]
        current = user.post(SESSION).json()
        assert current["role"] == "sales" and current["elevated"] and not current["staffInvited"]
        assert user.get(API + "/sales").status_code == 200
        assert user.get(API + "/admin").status_code == 403
        assert not admin.get(INVITES).json()["pending"]
        with db.transaction() as conn:
            saved = conn.execute(
                "SELECT factor_cipher,last_factor FROM org_roles WHERE actor=%s",
                (profile["actor"],),
            ).fetchone()
            assert setup["seed"].encode() not in saved["factor_cipher"]
            assert saved["last_factor"] == FACTOR_TIME // 30
        with login(settings, mailbox) as (again, info):
            assert not info["elevated"] and not info["staffInvited"]
            assert again.get(API + "/sales").status_code == 403
            assert again.post(FACTOR, json={"code": body["code"]}).status_code == 403
            later = FACTOR_TIME + 30
            monkeypatch.setattr("spacefit.service.access.time", lambda: later)
            otp = {"code": proof(setup, later)["code"]}
            assert again.post(FACTOR, json=otp).status_code == 204
            assert again.post(FACTOR, json=otp).status_code == 403
            admin.put(API + "/admin/access", json={"email": EMAIL, "role": None}).raise_for_status()
            assert again.get(API + "/sales").status_code == 403
            assert user.get(API + "/sales").status_code == 403
        assert user.post(START, json={"code": ticket["code"]}).status_code == 403


def test_invitation_belongs_to_mail_and_setup_session(team):
    admin, db, settings, mailbox = team
    ticket = invite(admin, role="admin")
    with login(settings, mailbox, "other@example.org") as (other, profile):
        assert not profile["staffInvited"]
        assert other.post(START, json={"code": ticket["code"]}).status_code == 403
    with login(settings, mailbox) as (user, _):
        setup = enroll(user, ticket)
        with login(settings, mailbox) as (again, _):
            assert again.post(CONFIRM, json=proof(setup)).status_code == 403
        with db.transaction() as conn:
            conn.execute("UPDATE staff_invites SET setup_until=now()")
        assert user.post(CONFIRM, json=proof(setup)).status_code == 403
        setup = enroll(user, ticket)
        assert admin.delete(INVITES + "/" + ticket["id"]).status_code == 204
        assert user.post(CONFIRM, json=proof(setup)).status_code == 403
        assert user.post(SESSION).json()["role"] is None


def test_first_invite_is_replaceable_until_first_admin(monkeypatch, request, mailbox, factor_clock):
    from spacefit.repository.team import PgTeam
    from spacefit.service.errors import Conflict

    monkeypatch.setenv("SPACEFIT_ENROLLMENT_KEY", Fernet.generate_key().decode())
    _, db, settings = request.getfixturevalue("live")
    store = PgTeam(db)
    code = token_urlsafe(24)
    store.first("north", "old@example.org", token_urlsafe(24))
    store.first("north", EMAIL, code)
    with login(settings, mailbox) as (user, profile):
        assert profile["staffInvited"] and not profile["role"]
        setup = user.post(START, json={"code": code}).raise_for_status().json()
        user.post(CONFIRM, json=proof(setup)).raise_for_status()
        assert user.get(API + "/admin/setup").status_code == 200
        with pytest.raises(Conflict):
            store.first("north", "new@example.org", token_urlsafe(24))
        assert user.post(INVITES, json={"email": EMAIL, "role": "editor"}).status_code == 422


def test_lost_device_only_for_same_sole_administrator(team):
    from spacefit.repository.team import PgTeam
    from spacefit.service.errors import Conflict

    admin, db, settings, mailbox = team
    store = PgTeam(db)
    email = "operator@example.com"
    ticket = invite(admin)
    with pytest.raises(Conflict):
        store.first("north", EMAIL, token_urlsafe(24), recover=True)
    assert admin.get(INVITES).raise_for_status().json()["pending"][0]["id"] == ticket["id"]
    code = token_urlsafe(24)
    store.first("north", email, code, recover=True)
    assert admin.get(INVITES).status_code == 401
    with login(settings, mailbox) as (_, profile):
        assert not profile["staffInvited"]
    with login(settings, mailbox, email) as (user, profile):
        assert profile["staffInvited"] and profile["role"] is None
        setup = user.post(START, json={"code": code}).raise_for_status().json()
        user.post(CONFIRM, json=proof(setup)).raise_for_status()
        assert user.get(INVITES).status_code == 200


def test_suspension_forgets_pending_invitations(team):
    from spacefit.repository.handoff import PgCustody
    from tests.test_handoff import STOP, approve

    admin, db, settings, mailbox = team
    ticket = invite(admin)
    approve(admin, STOP)
    office = PgCustody(db)
    office.suspend("north", "stop")
    office.resume("north", "stop")
    with login(settings, mailbox) as (user, profile):
        assert not profile["staffInvited"]
        assert user.post(START, json={"code": ticket["code"]}).status_code == 403


def test_expired_ticket_stale_session_and_actor_binding(team):
    from spacefit.adapters.mail import TotpVerifier
    from spacefit.domain.views import SessionInfo

    admin, db, settings, mailbox = team
    ticket = invite(admin)
    with login(settings, mailbox) as (user, profile):
        with db.transaction() as conn:
            conn.execute(
                "UPDATE sessions SET created_at=now()-interval '16 minutes' WHERE actor=%s",
                (profile["actor"],),
            )
        assert user.post(START, json={"code": ticket["code"]}).status_code == 403
        with db.transaction() as conn:
            conn.execute("UPDATE staff_invites SET expires_at=now()")
        assert not user.post(SESSION).json()["staffInvited"]
        assert invite(admin)["id"] != ticket["id"]
        auth = TotpVerifier({}, Fernet.generate_key().decode())
        current = SessionInfo.model_validate(profile)
        setup, sealed = auth.setup(current, ticket["id"])
        now = int(time())
        otp = pyotp.TOTP(setup.seed).at(now)
        assert auth.verify("north", current.actor, otp, now, sealed)
        assert not auth.verify("other", current.actor, otp, now, sealed)
        assert not auth.verify("north", "another", otp, now, sealed)
        assert not TotpVerifier({"north/" + current.actor: setup.seed}).verify(
            "north", current.actor, otp, now, sealed
        )

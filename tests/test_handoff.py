import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from secrets import token_urlsafe

import pytest

from spacefit.adapters.archive import digest
from spacefit.domain.search import Scope
from spacefit.handoff import recipient, transfer
from spacefit.repository.handoff import PgCustody
from spacefit.repository.identity import PgIdentity
from spacefit.repository.jobs import PgQueue, enqueue
from spacefit.repository.staff import grant, provision
from spacefit.service.errors import BadInput, Conflict, Forbidden, Missing
from tests.test_visits import KEY, LEADS, request_body

pytestmark = pytest.mark.integration
REQUESTS = "/api/v1/admin/handoffs"
STOP = {"id": "stop", "kind": "suspend", "revision": "north-42"}
EXPORT = {"id": "move", "kind": "export", "revision": "north-42", "recipientDigest": "1" * 64}
SCOPE = Scope(org="north", actor="operator", project="catalog")


def approve(client, data):
    return client.post(REQUESTS, json=data).raise_for_status().json()


def run(settings, action, *options, org="north"):
    return subprocess.run(
        [sys.executable, "-m", "spacefit.handoff", action, "--org", org, *options],
        env={
            "PATH": os.environ["PATH"],
            "SPACEFIT_ENV": "development",
            "SPACEFIT_DATABASE_URL": settings.dsn,
            "SPACEFIT_ORIGIN": settings.origin,
            "SPACEFIT_ORG": "north",
        },
        check=False,
        text=True,
        capture_output=True,
        timeout=12,
    )


def test_approval_scope_idempotence_and_right_to_revoke(operator):
    client, db, _ = operator
    assert client.get(REQUESTS).json()["requests"] == []
    for data in ({**STOP, "recipientDigest": "1" * 64}, {**EXPORT, "recipientDigest": None}):
        assert client.post(REQUESTS, json=data).status_code == 422
    assert client.post(REQUESTS, json={**STOP, "revision": "old"}).status_code == 409
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.map(lambda _: approve(client, EXPORT), range(2))
    assert a == b and a["state"] == "ready"
    assert client.post(REQUESTS, json={**EXPORT, "recipientDigest": "2" * 64}).status_code == 409
    assert client.delete(REQUESTS + "/foreign").status_code == 404
    for _ in range(2):
        assert client.delete(REQUESTS + "/move").status_code == 204
    assert approve(client, EXPORT)["state"] == "revoked"
    with db.transaction() as conn:
        audit = conn.execute("SELECT action FROM audit WHERE subject='move' ORDER BY id").fetchall()
        assert [x["action"] for x in audit] == ["handoff.allow.export", "handoff.revoke"]
        conn.execute("UPDATE sessions SET elevated_until=NULL")
    assert client.get(REQUESTS).status_code == 403
    assert client.post(REQUESTS, json=STOP).status_code == 403
    with pytest.raises(Conflict):
        PgCustody(db).export("north", "move", "1" * 64, lambda _: pytest.fail())


def test_changes_after_permission_and_wrong_tenant_fail_closed(operator):
    client, db, _ = operator
    office = PgCustody(db)
    approve(client, EXPORT)
    approve(client, STOP)
    provision(db, "other", "Другой каталог")
    with pytest.raises(Missing):
        office.suspend("other", "stop")
    with pytest.raises(Conflict):
        office.suspend("north", "move")
    with db.transaction() as conn:
        conn.execute("UPDATE handoffs SET expires_at=now() WHERE kind='export'")
    assert {row["state"] for row in client.get(REQUESTS).json()["requests"]} == {"expired", "ready"}
    with pytest.raises(Conflict):
        office.export("north", "move", "1" * 64, lambda _: pytest.fail())
    with db.transaction() as conn:
        conn.execute("UPDATE organizations SET catalog_revision='next' WHERE id='north'")
    with pytest.raises(Conflict):
        office.suspend("north", "stop")
    with db.transaction() as conn:
        conn.execute("UPDATE organizations SET catalog_revision='north-42' WHERE id='north'")
        conn.execute("DELETE FROM org_roles WHERE actor='operator'")
    with pytest.raises(Forbidden):
        office.suspend("north", "stop")
    assert client.get(REQUESTS).status_code == 403


def test_previous_permission_cannot_be_revived_by_granting_admin_again(operator):
    client, db, _ = operator
    approve(client, STOP)
    with db.transaction() as conn:
        for role in (None, "admin"):
            grant(conn, "north", "operator@example.com", role)
    with pytest.raises(Conflict):
        PgCustody(db).suspend("north", "stop")
    with db.transaction() as conn:
        assert conn.execute("SELECT revoked_at FROM handoffs").fetchone()["revoked_at"]


def test_suspension_waits_for_visits_crm_and_open_orders(crm):
    client, db, settings, _, _ = crm
    office = PgCustody(db)
    approve(client, STOP)
    worker, body = request_body(client, db, settings)
    client.post(LEADS, headers=KEY, json=body).raise_for_status()
    with db.transaction() as conn:
        conn.execute(
            """INSERT INTO orders(org,id,actor,channel,sku,amount,currency,quantity,request_key)
            VALUES('north','order','operator','pay','one',1000,'RUB',1,'new')"""
        )
    assert client.get(REQUESTS).json()["activity"] == {
        "running": 0,
        "deliveries": 1,
        "meetings": 1,
        "orders": 1,
    }
    assert client.post(REQUESTS, json={**STOP, "id": "another"}).status_code == 422
    with pytest.raises(BadInput):
        office.suspend("north", "stop")
    assert worker.once(("crm",))
    assert client.get(REQUESTS).json()["activity"]["deliveries"] == 0
    with pytest.raises(BadInput):
        office.suspend("north", "stop")


def test_only_approved_org_paused_and_reopened_with_no_old_grants(operator):
    client, db, settings = operator
    request_body(client, db, settings)
    share = client.post("/api/v1/shares", json={"layoutId": "l35"}).raise_for_status().json()
    token = {"token": share["url"].split("=")[-1]}
    assert client.post("/api/v1/shared", json=token).status_code == 200
    provision(db, "other", "Другой каталог")
    other_token = token_urlsafe(34)
    identity = PgIdentity(db)
    identity.guest("other", other_token)
    approve(client, EXPORT)
    approve(client, STOP)
    with db.transaction() as conn:
        enqueue(conn, SCOPE, "resync", {})
        enqueue(conn, SCOPE, "import", {})
        enqueue(conn, SCOPE, "purge", {})
        conn.execute(
            """INSERT INTO trials(org,id,complex_id,actor,target_per_arm,baseline,uplift,window_days)
            VALUES('north','pilot','birch','operator',8200,0.05,0.01,30)"""
        )
    queue = PgQueue(db)
    active = queue.claim(("import",))
    assert active
    with pytest.raises(BadInput):
        PgCustody(db).suspend("north", "stop")
    queue.complete(active)
    assert run(settings, "suspend", "--id", "stop", org="other").returncode
    suspended = run(settings, "suspend", "--id", "stop")
    assert suspended.returncode == 0, suspended.stderr
    assert client.get(REQUESTS).status_code == 401
    assert client.post("/api/v1/session").status_code == 404
    assert client.post("/api/v1/shared", json=token).status_code == 404
    other_session = identity.resolve(other_token)
    assert other_session is not None and other_session.org == "other"
    assert not queue.claim(("resync",))
    purge = queue.claim(("purge",))
    assert purge is not None and purge.scope == SCOPE
    assert run(settings, "resume", "--id", "move").returncode
    resumed = run(settings, "resume", "--id", "stop")
    assert resumed.returncode == 0, resumed.stderr
    assert run(settings, "resume", "--id", "stop").returncode
    assert client.post("/api/v1/shared", json=token).status_code == 404
    assert client.get(REQUESTS).status_code == 401
    assert client.post("/api/v1/session").json()["actor"] != "operator"
    resync = queue.claim(("resync",))
    assert resync is not None and resync.scope == SCOPE
    with db.transaction() as conn:
        assert conn.execute("SELECT stopped_at FROM trials").fetchone()["stopped_at"]
        assert conn.execute("SELECT revoked_at FROM handoffs WHERE id='move'").fetchone()[
            "revoked_at"
        ]
        assert conn.execute("SELECT resumed_at FROM handoffs WHERE id='stop'").fetchone()[
            "resumed_at"
        ]


def test_recipient_allows_one_public_address_only(tmp_path):
    path = tmp_path / "key.pub"
    sample = b"age1" + b"x" * 58 + b"\n"
    for content in (b"", b"# heading\n", sample * 2, sample + b" ", sample * 100):
        path.write_bytes(content)
        with pytest.raises(ValueError):
            recipient(path)
    path.write_bytes(sample)
    assert recipient(path) == (sample.decode().strip(), sha256(sample).hexdigest())


def test_archive_is_bound_to_single_key_organization_and_catalog(operator, tmp_path):
    if not all(map(shutil.which, ("age-keygen", "age"))):
        pytest.skip("Требуется age из scripts.lab prepare")
    client, db, settings = operator
    provision(db, "other", "Вторая организация")
    with db.transaction() as conn:
        conn.execute(
            """INSERT INTO plan_revisions(org,project,id,type_id,body,author)
            SELECT 'north',p.id,r.id,r.type_id,r.body||'{"title":"PRIVATE"}','operator'
            FROM projects p CROSS JOIN plan_revisions r WHERE p.kind='private'"""
        )
        conn.execute(
            """INSERT INTO complexes(org,id,name,city) VALUES('other','birch','NEIGHBOR','Санкт-Петербург')"""
        )
        conn.execute(
            "INSERT INTO buildings(org,id,name,complex_id) VALUES('other','b1','OTHER','birch')"
        )
        conn.execute(
            """INSERT INTO plan_revisions(org,project,id,type_id,body,author)
            SELECT 'other','catalog',id,type_id,body||'{"title":"NEIGHBOR"}','fixture'
            FROM plan_revisions WHERE org='north' AND project='catalog'"""
        )
        conn.execute("INSERT INTO plan_heads VALUES('other','catalog','p17','p17-4','p17-4')")
        conn.execute(
            """INSERT INTO units(org,id,building_id,type_id,rooms,floor,price,source,status,event_at)
            VALUES('other','a12','b1','p17',2,3,111,'NEIGHBOR','sold',now())"""
        )
    key, public, archive, decoded = [tmp_path / x for x in ("key", "pub", "data.age", "data.jsonl")]
    subprocess.run(["age-keygen", "-o", key], capture_output=True, check=True)
    subprocess.run(["age-keygen", "-y", "-o", public, key], capture_output=True, check=True)
    approve(client, {**EXPORT, "recipientDigest": digest(public)})
    office = PgCustody(db)
    with pytest.raises(Conflict):
        office.export("north", "move", "1" * 64, lambda _: pytest.fail())

    def disk_full(rows):
        next(rows)
        raise OSError("no space")

    with pytest.raises(OSError):
        office.export("north", "move", digest(public), disk_full)
    assert client.get(REQUESTS).json()["requests"][0]["state"] == "ready"
    options = ["--id", "move", "--recipient", public, "--output", archive]
    result = run(settings, "export", *options)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == digest(archive)
    assert archive.stat().st_mode & 0o077 == 0
    assert run(settings, "export", *options).returncode != 0
    with pytest.raises(Conflict):
        transfer(office, "north", "move", public, tmp_path / "second.age")
    status = client.get(REQUESTS).json()["requests"][0]
    assert status["state"] == "complete" and status["archiveDigest"] == digest(archive)
    assert client.delete(REQUESTS + "/move").status_code == 409
    subprocess.run(["age", "-d", "-i", key, "-o", decoded, archive], check=True)
    plain = decoded.read_text()
    for name in ("reviewedBy", "operator", "fixture", "PRIVATE", "NEIGHBOR", "OTHER", "@example"):
        assert name not in plain
    header, *rows, end = [json.loads(row) for row in plain.splitlines()]
    assert header["org"] == "north" and header["catalogRevision"] == "north-42"
    assert header["version"] == 1 and header["kind"] == "header"
    assert {r["key"] for r in rows if r["kind"] == "unit"} == {"a12", "a24"}
    assert end == {
        "kind": "end",
        "counts": {"building": 2, "complex": 2, "plan": 1, "type": 1, "unit": 2},
    }

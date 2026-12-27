from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import httpx
import pytest
from PIL import Image

from spacefit.domain.search import Scope
from spacefit.example import passage, room_plan
from spacefit.repository.management import PgManagement
from spacefit.repository.plans import PgPlanRepository
from spacefit.service.catalog import CatalogSync, parse_csv
from spacefit.service.drawings import members
from spacefit.service.errors import BadInput
from spacefit.worker import Worker

ADMIN = "/api/v1/admin"
EXAMPLE = Path("examples/stock.csv").read_text()


def read(client):
    return client.get(ADMIN).raise_for_status().json()


def start(client, revision="north-42", key="first"):
    query = {
        "catalogRevision": revision,
        "furnitureRevision": "home-7",
        "route": passage().model_dump(by_alias=True),
    }
    return (
        "/api/v1/searches/"
        + client.post("/api/v1/searches", json=query, headers={"Idempotency-Key": key})
        .raise_for_status()
        .json()["id"]
    )


def publish(client):
    plan = room_plan(4550, 3400, "p17-5").model_dump(by_alias=True)
    data = {"plan": plan, "confirmed": True, "expected": "p17-4"}
    assert client.post(ADMIN + "/plans", json=data).status_code == 201
    assert client.post(ADMIN + "/plans", json=data).status_code == 409
    publication = {
        "revision": "p17-5",
        "expectedPublished": "p17-4",
        "publishAllowed": True,
        "displayAllowed": True,
        "measurementsChecked": True,
        "source": "synthetic",
    }
    for field in ("publishAllowed", "displayAllowed"):
        assert (
            client.post(ADMIN + "/publications", json={**publication, field: False}).status_code
            == 403
        )
    assert read(client)["revision"] == "north-42"
    result = client.post(ADMIN + "/publications", json=publication).raise_for_status().json()
    assert client.post(ADMIN + "/publications", json=publication).status_code == 409
    return result


def zip_bytes(files):
    stream = BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
        for name, value in files.items():
            archive.writestr(name, value)
    return stream.getvalue()


@pytest.mark.parametrize(
    "entries",
    [
        {"../x.png": b"abc"},
        {"x.svg": b"abc"},
        {"x.png": b"abc", "x.jpg": b"a"},
        {"x.pdf": b"x" * 1000000},
        {},
    ],
)
def test_bad_archive(entries):
    with pytest.raises(BadInput):
        members(zip_bytes(entries))


@pytest.mark.parametrize(
    ("field", "bad", "suggestion"),
    [
        ("source", "Необычный источник", "латинские"),
        ("type_id", "=ID()", "латинские"),
        ("price", "12.75", "рубл"),
        ("event_at", "2026-03-04", "пояс"),
        ("status", "то ли продана", "reserved"),
        ("floor", "622", "300"),
        ("rooms", "-1", "студии"),
        ("building", "=A1", "название"),
    ],
)
def test_csv_diagnostic_describes_rule_without_repeating_data(field, bad, suggestion):
    header, row = EXAMPLE.splitlines()[:2]
    values = row.split(",")
    values[header.split(",").index(field)] = bad
    accepted, errors = parse_csv(header + "\n" + ",".join(values))
    assert not accepted and len(errors) == 1 and errors[0].row == 2
    assert errors[0].field == field and suggestion in errors[0].reason
    assert bad not in errors[0].reason


def test_csv_header_date_and_duplicates():
    rows, errors = parse_csv("\ufeff" + EXAMPLE + EXAMPLE.splitlines()[1] + "\n")
    assert len(rows) == 3 and errors[0].row == 5
    with pytest.raises(BadInput):
        parse_csv("id,name\n1,foo")
    assert parse_csv(EXAMPLE.replace("08:15:00Z", "08:15:00"))[1][0].field == "event_at"


@pytest.mark.integration
def test_sf07_sale_republish_replace_and_archive(operator):
    client, db, settings = operator
    worker = Worker(db, settings)
    old = start(client)
    assert worker.once(("search",))
    layout = client.get(old).json()["results"][0]["layoutId"]
    link = client.post("/api/v1/shares", json={"layoutId": layout}).raise_for_status().json()["url"]
    listing = next(u for u in read(client)["units"] if u["id"] == "a12")
    sale = {
        **listing,
        "unitId": listing.pop("id"),
        "eventAt": datetime.now(UTC).isoformat(),
        "status": "sold",
    }
    del sale["id"]

    def update(row):
        return client.post(ADMIN + "/changes", json={"rows": [row]}).raise_for_status().json()

    assert update(sale)["applied"] == 1
    assert update(sale)["ignored"] == 1
    assert update({**sale, "status": "available", "eventAt": listing["eventAt"]})["ignored"] == 1
    assert update({**sale, "source": "another"})["errors"][0]["field"] == "source"
    assert client.get(old).json()["results"][0]["unitIds"] == ["a24"]
    publication = publish(client)
    assert publication["recalculations"] == 1
    status = client.get(old).json()
    assert not status["results"] and status["replacementId"]
    assert worker.once(("search",))
    fresh = start(client, publication["revision"], "after")
    assert worker.once(("search",))
    for url in (fresh, "/api/v1/searches/" + status["replacementId"]):
        cards = client.get(url).raise_for_status().json()["results"]
        assert (
            len(cards) == 1
            and cards[0]["planRevision"] == "p17-5"
            and cards[0]["unitIds"] == ["a24"]
        )
    with httpx.Client(base_url=settings.origin, trust_env=False) as reader:
        saved = (
            reader.post("/api/v1/shared", json={"token": link.split("=")[-1]})
            .raise_for_status()
            .json()
        )
        assert saved["plan"]["id"] == "p17-4" and saved["stale"] and not saved["units"]
    assert read(client)["publications"][0]["oldId"] == "p17-4"


@pytest.mark.integration
def test_sf07_publication_while_computing(operator, monkeypatch):
    client, db, settings = operator
    worker = Worker(db, settings)
    old = start(client)
    repo = worker.search.repo
    save = repo.save_result

    def pause(*args, **kwargs):
        assert publish(client)["recalculations"] == 0
        save(*args, **kwargs)

    monkeypatch.setattr(repo, "save_result", pause)
    assert worker.once(("search",))
    state = client.get(old).json()
    assert state["checked"] == 1 and not state["results"] and state["replacementId"]
    with db.transaction() as conn:
        assert conn.execute("SELECT stale FROM layouts WHERE plan_id='p17-4'").fetchone()["stale"]
    assert Worker(db, settings).once(("search",))
    assert (
        client.get("/api/v1/searches/" + state["replacementId"]).json()["results"][0][
            "planRevision"
        ]
        == "p17-5"
    )


@pytest.mark.integration
def test_csv_job_inventory_and_issues(operator):
    client, db, settings = operator
    worker = Worker(db, settings)
    preview = (
        client.post(ADMIN + "/imports", json={"csv": EXAMPLE + "bad,row\n"})
        .raise_for_status()
        .json()
    )
    assert preview["accepted"] == 3 and preview["errors"][0]["row"] == 5
    assert len(read(client)["units"]) == 2 and not worker.once(("import",))
    confirm = ADMIN + "/imports/" + preview["id"] + "/confirm"
    job = client.post(confirm).raise_for_status().json()
    assert client.post(confirm).json() == job
    assert worker.once(("import",))
    report = read(client)
    assert len(report["units"]) == 5 and report["batches"][0]["result"]["applied"] == 3
    assert not next(item for item in report["types"] if item["typeId"] == "studio-g")["publishedId"]
    issue = report["issues"][0]["id"]
    assert client.put(ADMIN + "/issues/" + issue, json={"assignee": "foreign"}).status_code == 403
    assert (
        client.put(
            ADMIN + "/issues/" + issue, json={"assignee": "operator", "resolve": True}
        ).status_code
        == 204
    )
    data = {
        "source": "demo",
        "asOf": datetime.now(UTC).isoformat(),
        "available": ["g11", "unlisted"],
    }
    snapshot = client.post(ADMIN + "/inventory", json=data).raise_for_status().json()
    assert not worker.once(("resync",))
    assert client.post(ADMIN + "/inventory/" + snapshot["id"] + "/start").status_code == 204
    assert worker.once(("resync",))
    outcome = read(client)
    assert outcome["openIssues"] == 2
    assert next(item for item in outcome["units"] if item["id"] == "g12")["status"] == "missing"
    assert outcome["batches"][0]["result"] == {"missing": 1, "unconfirmed": 1, "available": 1}


@pytest.mark.integration
def test_zip_storage_and_catalog_isolation(operator, s3):
    client, db, settings = operator
    stream = BytesIO()
    Image.new("RGB", (460, 300), "white").save(stream, format="PNG")
    archive = zip_bytes({"p17.png": stream.getvalue(), "other.pdf": b"not a drawing"})
    assert client.post(ADMIN + "/drawings", content=b"invalid").status_code == 422
    job = client.post(ADMIN + "/drawings", content=archive).raise_for_status().json()
    assert Worker(db, settings).once(("import",))
    board = read(client)
    assert (
        board["batches"][0]["job"] == job["id"] and board["batches"][0]["result"]["accepted"] == 1
    )
    assert board["issues"][0]["rowNo"] == 2
    asset = board["drawings"][0]["asset"]["id"]
    url = f"/api/v1/assets/{asset}/0"
    assert client.get(url).status_code == 404
    assert client.get(url, headers={"X-Project-Id": "catalog"}).content.startswith(b"\x89PNG")
    assert client.get("/api/v1/workspace", headers={"X-Project-Id": "catalog"}).status_code == 404
    s3.delete(Scope(org="north", project="catalog", actor="operator"), "assets/" + asset)
    s3.delete(
        Scope(org="north", project="catalog", actor="operator"), "previews/" + asset + "/0-full"
    )


@pytest.mark.integration
def test_domains_roles_and_cross_org(operator):
    client, db, settings = operator
    profile = read(client)["organization"]
    assert (
        client.put(
            ADMIN + "/access", json={"email": "operator@example.com", "role": None}
        ).status_code
        == 403
    )
    for domain in [
        "https://*.example.com",
        "http://example.com",
        "https://example.com/x",
        "https://me@example.com",
        "https://a.com b.com",
        "https://a.com:443",
    ]:
        assert (
            client.put(ADMIN + "/organization", json={**profile, "domains": [domain]}).status_code
            == 422
        )
    profile["domains"] = ["https://partner.example.com"]
    profile["tariff"]["planLimit"] = 350
    assert client.put(ADMIN + "/organization", json=profile).status_code == 204
    assert read(client)["organization"] == profile
    assert client.get(ADMIN + "/annotations").status_code == 403


@pytest.mark.integration
def test_independent_external_ids(db):
    sync = CatalogSync(PgManagement(db), PgPlanRepository(db))
    for index, (org, actor) in enumerate((("north", "alice"), ("other", "bob"))):
        with db.transaction() as conn:
            conn.execute(
                "UPDATE people SET email=%s,verified_at=now() WHERE id=%s",
                (actor + "@example.com", actor),
            )
            conn.execute(
                "INSERT INTO org_roles(org,actor,role) VALUES(%s,%s,'editor')", (org, actor)
            )
        scope = Scope(org=org, project="catalog", actor=actor)
        row = parse_csv(EXAMPLE)[0][0][1].model_copy(update={"price": 7000000 + index})
        assert sync.apply(scope, [(2, row)]).applied == 1
    assert (
        sync.repo.board(Scope(org="north", project="catalog", actor="alice")).units[0].price
        == 7000000
    )
    assert sync.repo.board(scope).units[0].price == 7000001
    assert sync.repo.board(scope).organization is None


@pytest.mark.integration
def test_machine_feed_time_and_source_scope(request, monkeypatch):
    import json
    from secrets import token_urlsafe

    key = token_urlsafe(36)
    config = [{"org": "north", "actor": "operator", "source": "demo", "key": key}]
    monkeypatch.setenv("SPACEFIT_STOCK_FEEDS", json.dumps(config))
    client, db, settings = request.getfixturevalue("operator")
    event = parse_csv(EXAMPLE)[0][0][1].model_dump(mode="json", by_alias=True)
    with httpx.Client(base_url=settings.origin, trust_env=False) as service:
        assert service.post("/api/v1/sync/changes", json={"rows": [event]}).status_code == 401
        service.headers["Authorization"] = "Bearer " + key
        assert (
            service.post(
                "/api/v1/sync/changes", json={"rows": [{**event, "source": "alien"}]}
            ).status_code
            == 403
        )
        assert service.get(ADMIN).status_code == 401
        assert service.post("/api/v1/sync/changes", json={"rows": [event]}).json()["applied"] == 1
        new = {**event, "eventAt": datetime.now(UTC).isoformat(), "status": "sold"}
        assert service.post("/api/v1/sync/changes", json={"rows": [new]}).json()["applied"] == 1
        snapshot = {"source": "demo", "available": ["g11"], "asOf": datetime.now(UTC).isoformat()}
        path = "/api/v1/sync/snapshots"
        first = service.post(path, json=snapshot).raise_for_status().json()
        assert service.post(path, json=snapshot).json() == first
        assert service.post(path, json={**snapshot, "available": ["g12"]}).status_code == 409
    manual = {**event, "eventAt": datetime.now(UTC).isoformat(), "price": 50}
    assert (
        client.post(
            ADMIN + "/changes", json={"previousAt": event["eventAt"], "rows": [manual]}
        ).status_code
        == 409
    )
    assert next(item for item in read(client)["units"] if item["id"] == "g11")["status"] == "sold"

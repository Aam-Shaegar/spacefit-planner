from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from io import BytesIO

import httpx
import pytest
from PIL import Image, PngImagePlugin

from spacefit.repository.staff import provision

SETUP = "/api/v1/admin/setup"
SESSION = "/api/v1/session"
pytestmark = pytest.mark.integration


def picture() -> str:
    out = BytesIO()
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("Company", "PRIVATE_METADATA")
    Image.new("RGBA", (312, 156), (20, 97, 143, 175)).save(out, "PNG", pnginfo=metadata)
    return b64encode(out.getvalue()).decode()


def request_from(report):
    return {"expectedVersion": report["version"], "profile": deepcopy(report["profile"])}


def test_brand_on_fresh_tenant_and_projects(operator):
    client, db, settings = operator
    provision(db, "garden", "Сады")
    with httpx.Client(base_url=settings.origin, trust_env=False) as guest:
        data = guest.post(SESSION + "?organization=garden").raise_for_status().json()
        assert data["site"]["brand"]["title"] == "Сады"
        assert guest.get(SETUP).status_code == 403
        assert guest.get(SETUP + "/0").status_code == 403
        assert guest.put(SETUP, json={}).status_code == 403
    original = client.get(SETUP).raise_for_status().json()
    assert original["version"] == 0
    assert original["crm"] == [] and original["payment"] == []
    change = request_from(original)
    org = change["profile"]["organization"]
    org["theme"]["primary"] = "#105566"
    org["name"] = "Дом на Неве"
    experience = change["profile"]["experience"]
    experience["brand"].update(
        title="Невские дома",
        subtitle="Подберите квартиру в Петербурге",
        phone="+7 (000) 000-00-00",
        website="https://example.org/homes",
        supportEmail="support@example.org",
        timeZone="Europe/Moscow",
    )
    experience["defaults"].update(
        city="Санкт-Петербург",
        widthMm=900,
        items=[{"kind": "bed", "name": "Кровать", "widthMm": 1600, "depthMm": 2000}],
    )
    change["image"] = picture()
    saved = client.put(SETUP, json=change).raise_for_status().json()
    assert saved["version"] == 1
    assert saved["history"][0]["version"] == 0
    assert saved["profile"]["experience"]["brand"]["logo"]
    assert client.put(SETUP, json=change).status_code == 409
    assert client.get(SETUP + "/0").json()["profile"] == original["profile"]
    with httpx.Client(base_url=settings.origin, trust_env=False) as guest:
        user = guest.post(SESSION).raise_for_status().json()
        assert user["name"] == "Дом на Неве"
        assert user["site"]["brand"]["title"] == "Невские дома"
        assert user["site"]["primary"] == "#105566"
        assert user["site"]["city"] == "Санкт-Петербург"
        assert user["site"]["widthMm"] == 900
        assert "channels" not in user["site"] and "tariff" not in user["site"]
        furniture = guest.get("/api/v1/workspace").json()["furniture"][0]
        assert [x["kind"] for x in furniture["items"]] == ["bed"]
        logo = user["site"]["brand"]["logo"]
        path = "/api/v1/brand/north/" + logo
        response = guest.get(path).raise_for_status()
        assert response.headers["content-type"] == "image/png"
        assert b"PRIVATE_METADATA" not in response.content
        with Image.open(BytesIO(response.content)) as png:
            assert max(png.size) <= 256 and png.mode == "RGBA"
        assert guest.get(path.replace("north", "garden")).status_code == 404
        assert client.get("/api/v1/workspace").json()["furniture"][0]["id"] == "home-7"
        restored = (
            client.put(SETUP, json={"expectedVersion": 1, "profile": original["profile"]})
            .raise_for_status()
            .json()
        )
        assert restored["version"] == 2
        assert guest.get(path).status_code == 404
        assert guest.get("/api/v1/workspace").json()["furniture"][0] == furniture
    past = client.get(SETUP + "/1").raise_for_status().json()
    assert past["image"] and past["profile"] == saved["profile"]
    with db.transaction() as conn:
        assert (
            conn.execute("SELECT count(*) AS n FROM company_history WHERE org='north'").fetchone()[
                "n"
            ]
            == 2
        )
        assert not conn.execute("SELECT org FROM company_history WHERE org='garden'").fetchone()


def test_company_rejects_bad_inputs_and_unavailable_profiles(operator):
    client, _, _ = operator
    initial = client.get(SETUP).raise_for_status().json()
    for key, value in [
        ("title", "\t  "),
        ("title", "Имя\nBcc: other@example.org"),
        ("phone", "javascript:alert(1)"),
        ("timeZone", "Europe/Absent"),
        ("privacyUrl", "javascript:alert(1)"),
        ("website", "https://user@example.com/a"),
        ("termsUrl", "http://example.org"),
        ("website", "https://example.org/\\back"),
        ("logo", "a" * 64),
        ("supportEmail", "bad"),
    ]:
        body = request_from(initial)
        body["profile"]["experience"]["brand"][key] = value
        assert client.put(SETUP, json=body).status_code == 422, (key, value)
    for key, invalid in [("items", []), ("widthMm", 0), ("widthMm", True)]:
        body = request_from(initial)
        body["profile"]["experience"]["defaults"][key] = invalid
        assert client.put(SETUP, json=body).status_code == 422
    for channel in ("payment", "crm"):
        body = request_from(initial)
        body["profile"]["organization"]["channels"][channel] = "other-company"
        assert (
            client.put(
                "/api/v1/admin/organization", json=body["profile"]["organization"]
            ).status_code
            == 422
        )
        assert client.put(SETUP, json=body).status_code == 422
    for data in ("not-base64", b64encode(b"<svg></svg>").decode(), b64encode(b"%PDF-").decode()):
        assert client.put(SETUP, json={**request_from(initial), "image": data}).status_code == 422
    assert client.get(SETUP).json()["version"] == 0
    assert client.get(SETUP + "/99").status_code == 404


def test_company_concurrent_admin_and_legacy_settings(operator):
    client, _, _ = operator
    initial = client.get(SETUP).raise_for_status().json()

    def update(title):
        body = request_from(initial)
        body["profile"]["experience"]["brand"]["title"] = title
        return client.put(SETUP, json=body).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(update, ["Север", "Юг"])) == [200, 409]
    latest = client.get(SETUP).raise_for_status().json()
    assert latest["version"] == 1
    previous = latest["profile"]["organization"]
    previous["domains"] = ["https://catalog.example.org"]
    client.put("/api/v1/admin/organization", json=previous).raise_for_status()
    assert client.put(SETUP, json=request_from(latest)).status_code == 409
    actual = client.get(SETUP).raise_for_status().json()
    assert actual["version"] == 2
    assert actual["profile"]["experience"] == latest["profile"]["experience"]
    assert actual["profile"]["organization"]["domains"] == previous["domains"]


def test_first_manual_unit_keeps_other_cards_and_counts_drafts(operator):
    client, _, _ = operator
    initial = client.get(SETUP).json()
    path = "/api/v1/admin/units"
    body = dict(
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
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: client.post(path, json=body).status_code, range(2))) == [
            201,
            422,
        ]
    summary = client.get(SETUP).json()
    assert summary["complexes"] == initial["complexes"] + 1
    assert summary["available"] == initial["available"]
    assert summary["published"] == initial["published"]
    assert (
        client.post(path, json={**body, "unitId": "t2", "building": "Корпус 2"}).status_code == 422
    )
    assert client.post(path, json={**body, "unitId": "t2", "city": "Самара"}).status_code == 422
    assert client.post(path, json={**body, "unitId": "t2", "price": 0}).status_code == 422
    assert (
        client.post(path, json={**body, "unitId": "t2", "rooms": 0, "floor": 300}).status_code
        == 201
    )
    data = client.get("/api/v1/admin").json()
    cards = [u for u in data["units"] if u["complexId"] == "trees"]
    assert len(cards) == 2 and all(
        u["building"] == "Корпус 1" and u["city"] == "Казань" for u in cards
    )
    assert any(p["typeId"] == "green" and p["publishedId"] is None for p in data["types"])


def test_preview_style_validates_without_applying_or_sharing(operator):
    client, _, _ = operator
    initial = client.get(SETUP).json()
    path = "/api/v1/admin/appearance"
    body = dict(
        version=1,
        brand={"title": "Окна"},
        theme={"primary": "#287361"},
        defaults={"widthMm": 900},
        image=picture(),
    )
    result = client.post(path, json=body).raise_for_status().json()
    assert result["brand"]["title"] == "Окна" and result["brand"]["logo"] is None
    assert result["image"] and result["image"] != body["image"]
    assert client.get(SETUP).json() == initial
    invalid_fields: tuple[dict[str, object], ...] = (
        {"version": 2},
        {"channels": {}},
        {"image": "invalid-data"},
        {"brand": {"logo": "a" * 64}},
    )
    for extra in invalid_fields:
        assert client.post(path, json={**body, **extra}).status_code == 422


def test_brand_reaches_pdf_and_login_mail(mailbox, operator, s3, tmp_path):
    import pypdfium2 as pdf

    from tests.test_workspace import searched

    client, _, settings = operator
    change = request_from(client.get(SETUP).json())
    change["image"] = picture()
    change["profile"]["organization"]["theme"]["primary"] = "#116c73"
    change["profile"]["experience"]["brand"].update(
        title="Тихий берег",
        timeZone="Europe/Moscow",
        supportEmail="office@example.org",
        website="https://example.org/homes",
    )
    client.put(SETUP, json=change).raise_for_status()
    layout, worker = searched(operator)
    task = client.post(f"/api/v1/layouts/{layout}/exports").raise_for_status().json()["id"]
    worker.once(("export",))
    result = client.get("/api/v1/exports/" + task).raise_for_status()
    output = tmp_path / "SpaceFit.pdf"
    output.write_bytes(result.content)
    with pdf.PdfDocument(output) as doc:
        assert doc.get_metadata_dict()["Author"] == "Тихий берег"
        page = doc[0]
        text = page.get_textpage().get_text_bounded()
        assert "Тихий берег" in text and "office@example.org" in text and "+0300" in text
        assert "SpaceFit" not in text and "ПЛАН РАССТАНОВКИ" in text
        assert any(obj.type == pdf.raw.FPDF_PAGEOBJ_IMAGE for obj in page.get_objects())
    with httpx.Client(base_url=settings.origin, trust_env=False) as guest:
        guest.post(SESSION).raise_for_status()
        guest.post("/api/v1/auth/email", json={"email": "visitor@example.org"}).raise_for_status()
    assert mailbox.subjects[-1] == "Вход в Тихий берег"

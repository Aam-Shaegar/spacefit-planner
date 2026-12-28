import argparse
import json
import math
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO

from PIL import Image, ImageDraw

from spacefit.config import Settings
from spacefit.domain.calendar import Booking
from spacefit.domain.catalog import Organization, StockRow, Tariff, Theme
from spacefit.domain.company import (
    Brand,
    CompanyProfile,
    Configuration,
    Experience,
    SearchDefaults,
    StarterItem,
)
from spacefit.domain.model import PlanRevision
from spacefit.domain.search import Scope
from spacefit.example import room_plan
from spacefit.repository.company import update_settings
from spacefit.repository.db import Connection, Database, audit, json_value, uid
from spacefit.repository.launch import catalog_counts
from spacefit.repository.stock import revise_stock, upsert
from spacefit.runtime import read_secrets

STUDIOS = (
    ("light", "Светлая студия", "Дом «Волна»", 4800, 3600, 6100000),
    ("bay", "Студия с нишей", "Дом «Сосны»", 5100, 4000, 7400000),
    ("loft", "Панорамная студия", "Дом «Маяк»", 5700, 4300, 8900000),
)


def emblem() -> bytes:
    image = Image.new("RGBA", (512, 512))
    canvas = ImageDraw.Draw(image)
    canvas.rounded_rectangle((0, 0, 511, 511), radius=142, fill="#0b615b")
    canvas.ellipse((143, 99, 369, 325), fill="#ffcf88")
    canvas.rectangle((100, 256, 415, 350), fill="#0b615b")
    for i, fill in enumerate(("#fffcdf", "#95d5bb", "#6ab2a6")):
        points = [
            (x, round(252 + 57 * i + 18 * math.sin(2 * math.pi * (x - 70) / 370)))
            for x in range(77 + i * 26, 436 - i * 26)
        ]
        canvas.line(points, fill=fill, width=24, joint="curve")
        for x, y in (points[0], points[-1]):
            canvas.ellipse((x - 12, y - 12, x + 12, y + 12), fill)
    image.thumbnail((256, 256), Image.Resampling.LANCZOS)
    out = BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def appearance(conn: Connection, scope: Scope, current: Configuration) -> None:
    data = emblem()
    digest = sha256(data).hexdigest()
    conn.execute(
        "INSERT INTO company_images(org,digest,png) VALUES(%s,%s,%s)", (scope.org, digest, data)
    )
    name = current.profile.organization.name
    target = CompanyProfile(
        organization=Organization(
            name=name, theme=Theme(primary="#0b655e"), tariff=Tariff(name="Демонстрация")
        ),
        experience=Experience(
            brand=Brand(
                title=name,
                subtitle="Подбор квартиры на набережной",
                logo=digest,
                support_email="office@example.org",
                time_zone="Europe/Moscow",
            ),
            booking=Booking(
                internal=True, opens=600, closes=1140, notice_minutes=120, days_ahead=21
            ),
            defaults=SearchDefaults(
                city="Казань",
                width_mm=850,
                items=(
                    StarterItem(name="Диван", kind="sofa", width_mm=2150, depth_mm=920),
                    StarterItem(
                        name="Рабочий стол", kind="desk", width_mm=1200, depth_mm=650, front_mm=700
                    ),
                    StarterItem(
                        name="Шкаф", kind="closet", width_mm=1150, depth_mm=550, front_mm=550
                    ),
                ),
            ),
        ),
    )
    update_settings(conn, scope, current, target)


def studio(code: str, title: str, width: int, height: int) -> PlanRevision:
    plan = room_plan(width, height, code + "1", code).model_dump(mode="json")
    plan["title"] = title
    if code == "bay":
        plan["rooms"][0]["outline"] = [
            [0, 0],
            [width - 1150, 0],
            [width - 1150, 620],
            [width, 620],
            [width, height],
            [0, height],
            [0, 0],
        ]
    if code == "loft":
        plan["obstacles"] = [
            {
                "id": "pillar",
                "kind": "column",
                "outline": [[550, 3470], [950, 3470], [950, 3870], [550, 3870], [550, 3470]],
            }
        ]
        plan["windows"].append({"id": "east", "start": [width, 2620], "end": [width, 3970]})
    return PlanRevision.model_validate(plan)


def catalog(conn: Connection, scope: Scope) -> None:
    now = datetime.now(UTC)
    for i, (code, title, building, width, height, price) in enumerate(STUDIOS, 1):
        plan = studio(code, title, width, height)
        conn.execute(
            """INSERT INTO plan_revisions(org,project,id,type_id,body,author,published_at)
            VALUES(%s,'catalog',%s,%s,%s,%s,now())""",
            (scope.org, plan.id, code, json_value(plan), scope.actor),
        )
        conn.execute(
            """INSERT INTO plan_heads(org,project,type_id,current_id,published_id,source)
            VALUES(%s,'catalog',%s,%s,%s,'manual')""",
            (scope.org, code, plan.id, plan.id),
        )
        for j in range(4):
            item = StockRow(
                complex_id="river",
                building_id="house" + str(i),
                complex="Квартал у воды",
                building=building,
                city="Казань",
                unit_id=str(i * 100 + j + 1),
                type_id=code,
                rooms=0,
                floor=1 + 2 * j + i,
                price=price + j * 145000,
                status="reserved" if j == 3 else "available",
                source="manual",
                event_at=now,
            )
            if upsert(conn, scope.org, item, None) != "applied":
                raise ValueError("Квартира уже существует")
    conn.execute("UPDATE organizations SET catalog_revision=%s WHERE id=%s", (uid(), scope.org))


def prepare(conn: Connection, scope: Scope, row: dict) -> str:
    org = scope.org
    version = row.pop("stock_version")
    previous = conn.execute(
        """SELECT subject FROM audit WHERE org=%s AND project='catalog'
        AND action='demo.stock' AND actor=%s ORDER BY id DESC LIMIT 1""",
        (org, scope.actor),
    ).fetchone()
    if previous:
        if previous["subject"] != str(version):
            return "edited"
        units = conn.execute(
            """SELECT id,source,event_at<now()-interval '12 hours' AS aging
           FROM units WHERE org=%s FOR UPDATE""",
            (org,),
        ).fetchall()
        expected = {str(100 * block + number) for block in (1, 2, 3) for number in (1, 2, 3, 4)}
        if {unit["id"] for unit in units} != expected or any(
            unit["source"] != "manual" for unit in units
        ):
            return "edited"
        if not any(unit["aging"] for unit in units):
            return "ready"
        conn.execute("UPDATE units SET event_at=now(),received_at=now() WHERE org=%s", (org,))
        result = "renewed"
    else:
        if (
            version
            or row.pop("settings_version")
            or conn.execute(
                """SELECT 1 FROM org_roles WHERE org=%s
            UNION ALL SELECT 1 FROM complexes WHERE org=%s
            UNION ALL SELECT 1 FROM plan_revisions WHERE org=%s AND project='catalog' LIMIT 1""",
                (org, org, org),
            ).fetchone()
        ):
            raise ValueError("Выберите пустой демонстрационный каталог")
        experience = Experience.model_validate(row.pop("experience"))
        current = Configuration(
            profile=CompanyProfile(
                organization=Organization.model_validate(row), experience=experience
            ),
            version=0,
        )
        appearance(conn, scope, current)
        catalog(conn, scope)
        result = "created"
    revise_stock(conn, org)
    audit(conn, scope, "demo.stock", str(version + 1))
    return result


def populate(db: Database, settings: Settings, instance: str) -> dict:
    if settings.environment != "development" or not settings.origin.startswith("http://127.0.0.1:"):
        raise ValueError("Показ доступен только на локальном компьютере")
    org = settings.tenant
    with db.transaction() as conn:
        row = conn.execute(
            """SELECT p.owner_id,o.name,o.domains,o.theme,o.tariff,o.channels,
            o.experience,o.settings_version,o.stock_version
            FROM organizations o JOIN spacefit_installation i ON i.org=o.id
            JOIN projects p ON p.org=o.id AND p.id='catalog'
            WHERE o.id=%s AND o.enabled AND i.instance=%s FOR UPDATE OF o""",
            (org, instance),
        ).fetchone()
        if not row:
            raise ValueError("Проверьте назначение базы")
        scope = Scope(org=org, project="catalog", actor=row.pop("owner_id"))
        return {"status": prepare(conn, scope, row), **catalog_counts(conn, org)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--instance", required=True)
    args = parser.parse_args()
    read_secrets("manage")
    settings = Settings.load()
    if settings.environment != "development":
        raise ValueError("Нужна локальная демонстрация")
    with closing(Database(settings.dsn)) as db:
        print(json.dumps(populate(db, settings, args.instance)))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit(
            "Не удалось подготовить пример. Проверьте профиль и базу. " + type(error).__name__
        ) from None

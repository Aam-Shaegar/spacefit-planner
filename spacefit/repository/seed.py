from spacefit.domain.search import Scope
from spacefit.example import room_plan
from spacefit.repository.db import Database, audit, json_value


def seed(db: Database, count: int = 4) -> None:
    if not 1 <= count <= 500:
        raise ValueError("Разрешено 1–500 синтетических типов")
    scope = Scope(org="north", project="catalog", actor="fixture")
    with db.transaction() as conn:
        conn.execute("INSERT INTO people(id) VALUES ('fixture') ON CONFLICT DO NOTHING")
        tenant = conn.execute(
            """INSERT INTO organizations(id,name,catalog_revision)
            VALUES('north','Северный квартал','north-42') ON CONFLICT DO NOTHING RETURNING id"""
        ).fetchone()
        if not tenant:
            return
        conn.execute(
            "INSERT INTO projects(org,id,name,kind,owner_id) VALUES('north','catalog','Каталог','catalog','fixture')"
        )
        conn.execute("INSERT INTO project_access VALUES('north','catalog','fixture','owner')")
        conn.execute(
            """INSERT INTO complexes(org,id,name,city) VALUES
            ('north','birch','ЖК «Берёзовый парк»','Москва'),
            ('north','river','ЖК «Речной берег»','Москва')"""
        )
        conn.execute(
            """INSERT INTO buildings(org,id,complex_id,name) VALUES
            ('north','b1','birch','Корпус 1'),('north','b2','river','Корпус 2')"""
        )
        designs = [
            (4500, 3400, "Студия у парка"),
            (5100, 3800, "Светлая студия"),
            (4400, 3300, "Квартира с лоджией"),
            (3850, 3020, "Компактная студия"),
        ]
        for n in range(count):
            w, h, title = (
                designs[n]
                if n < len(designs)
                else (4520 + n * 4, 3460 + n * 3, f"Планировка {n + 1}")
            )
            key = f"p{17 + n}"
            plan = room_plan(w, h, f"{key}-4", key).model_copy(update={"title": title})
            conn.execute(
                """INSERT INTO plan_revisions(org,project,id,type_id,body,author,published_at)
                VALUES('north','catalog',%s,%s,%s,'fixture',now())""",
                (plan.id, key, json_value(plan)),
            )
            conn.execute(
                "INSERT INTO plan_heads VALUES('north','catalog',%s,%s,%s)", (key, plan.id, plan.id)
            )
            for j in range(2):
                apartment = ("a12", "a24")[j] if n == 0 else f"u{n}-{j}"
                conn.execute(
                    """INSERT INTO units(org,id,building_id,type_id,rooms,floor,price,source,status,event_at)
                    VALUES('north',%s,%s,%s,%s,%s,%s,'synthetic','available',now())""",
                    (
                        apartment,
                        "b1" if n % 2 == 0 else "b2",
                        key,
                        1 if n == 2 else 0,
                        5 + 7 * j + n % 5,
                        7_960_000 + n * 315_000 + j * 240_000,
                    ),
                )
            audit(conn, scope, "catalog.seed", plan.id)

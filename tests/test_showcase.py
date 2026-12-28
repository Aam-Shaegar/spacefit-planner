import json
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO

import pytest
from PIL import Image

from scripts import company, sample_site, startup
from scripts.install_config import create, read_profile
from spacefit.config import Settings
from spacefit.domain.company import Experience
from spacefit.domain.model import PlanRevision
from spacefit.repository.db import Database, migrate
from spacefit.repository.launch import catalog_counts
from spacefit.repository.staff import provision
from spacefit.repository.stock import revise_stock

INSTANCE = "spacefit_0011223344556677"


def test_showcase_never_changes_regular_demo_or_invites_a_guest(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(startup, "engine", lambda: "ok")
    demo = create(tmp_path, "river", "Река", 54001)
    args = ["company", "--home", str(tmp_path), "showcase"]
    monkeypatch.setattr(sys, "argv", [*args, "river", "--no-open"])
    monkeypatch.setattr(company, "deploy", lambda *a, **k: pytest.fail("Запуск чужого профиля"))
    with pytest.raises(ValueError, match="новый код"):
        company.main()
    assert demo == read_profile(tmp_path, "river")
    monkeypatch.setattr(company, "deploy", lambda *a, **k: {})
    monkeypatch.setattr(company, "open_demo", lambda *a: pytest.fail("Вход сотрудника"))
    calls = []
    monkeypatch.setattr(
        company.Stack,
        "showcase",
        lambda stack: (
            calls.append(stack.app.project) or {"status": "created", "published": 3, "available": 9}
        ),
    )
    monkeypatch.setattr(company.webbrowser, "open", lambda address: calls.append(address))
    monkeypatch.setattr(sys, "argv", [*args, "--no-open"])
    company.main()
    site = read_profile(tmp_path, "coast")
    monkeypatch.setattr(sys, "argv", args)
    company.main()
    assert calls == [site.project, site.project, site.origin]
    assert site.mode == "development" and site.name == "Тихий берег"
    assert "#login=" not in capsys.readouterr().out
    marker = tmp_path / "coast" / "showcase.json"
    marker.write_text(json.dumps({"project": demo.project}))
    with pytest.raises(ValueError, match="новый код"):
        company.main()


@pytest.fixture
def example(schema):
    migrate(schema)
    with closing(Database(schema)) as db:
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO spacefit_installation(org,instance) VALUES('river',%s)", (INSTANCE,)
            )
        provision(db, "river", "На реке")
        yield db


def populate(db, *, instance=INSTANCE, mode="development"):
    return sample_site.populate(db, Settings("", "http://127.0.0.1:54000", "river", mode), instance)


@pytest.mark.integration
def test_showcase_repeat_concurrency_and_human_edits(example):
    db = example
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(populate, [db, db]))
    assert sorted(result["status"] for result in results) == ["created", "ready"]
    with db.transaction() as conn:
        assert catalog_counts(conn, "river") == {
            "available": 9,
            "published": 3,
            "complexes": 1,
            "stale": 0,
        }
        assert not conn.execute("SELECT actor FROM org_roles").fetchall()
        row = conn.execute("SELECT experience,settings_version FROM organizations").fetchone()
        experience = Experience.model_validate(row["experience"])
        assert row["settings_version"] == 1 and experience.brand.title == "На реке"
        assert experience.defaults.width_mm == 850 and experience.booking.internal
        assert experience.brand.logo and not experience.brand.privacy_url
        png = conn.execute(
            "SELECT png FROM company_images WHERE digest=%s", (experience.brand.logo,)
        ).fetchone()
        with Image.open(BytesIO(png["png"])) as symbol:
            assert symbol.size == (256, 256) and symbol.mode == "RGBA"
        records = conn.execute(
            "SELECT body FROM plan_revisions WHERE published_at IS NOT NULL"
        ).fetchall()
        plans = [PlanRevision.model_validate(row["body"]) for row in records]
        assert len(plans) == 3 and all(p.source == "synthetic" and p.checked for p in plans)
        conn.execute("UPDATE units SET event_at=now()-interval '2 days'")
    assert populate(db)["status"] == "renewed"
    with db.transaction() as conn:
        assert catalog_counts(conn, "river")["stale"] == 0
        conn.execute(
            "UPDATE units SET event_at=now()-interval '2 days',price=51,status='sold' WHERE id='101'"
        )
        revise_stock(conn, "river")
    status = populate(db)
    assert status["status"] == "edited" and status["available"] == 8
    with db.transaction() as conn:
        assert conn.execute(
            "SELECT price FROM units WHERE id='101' AND status='sold' AND event_at<now()-interval '1 day'"
        ).fetchone() == {"price": 51}


@pytest.mark.integration
def test_showcase_checks_environment_instance_and_empty_database(example):
    db = example
    for changes in ({"mode": "production"}, {"mode": "staging"}, {"instance": "different"}):
        with pytest.raises(ValueError):
            populate(db, **changes)
    with db.transaction() as conn:
        conn.execute("UPDATE organizations SET settings_version=1")
    with pytest.raises(ValueError):
        populate(db)
    with db.transaction() as conn:
        assert not conn.execute("SELECT id FROM units").fetchall()


@pytest.mark.integration
def test_showcase_rolls_back_after_inventory_error(example, monkeypatch):
    def fail(*args):
        raise ValueError("Нет места")

    monkeypatch.setattr(sample_site, "upsert", fail)
    with pytest.raises(ValueError, match="места"):
        populate(example)
    with example.transaction() as conn:
        assert not conn.execute("SELECT id FROM plan_revisions").fetchall()
        assert not conn.execute("SELECT digest FROM company_images").fetchall()
        assert conn.execute("SELECT settings_version FROM organizations").fetchone() == {
            "settings_version": 0
        }

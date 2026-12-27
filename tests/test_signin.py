import re
from secrets import token_urlsafe

import pytest

from spacefit.domain.search import Scope, SearchQuery
from spacefit.repository.accounts import PgAccounts
from spacefit.repository.collaboration import PgCollaboration
from spacefit.repository.identity import PgIdentity
from spacefit.repository.jobs import PgQueue
from spacefit.repository.search import PgSearchRepository, recalculate
from spacefit.service.errors import Conflict
from spacefit.worker import Worker

pytestmark = pytest.mark.integration
EMAIL = "returning@example.org"


def verify(db, info):
    accounts = PgAccounts(db)
    link = token_urlsafe(34)
    accounts.issue(info, link, EMAIL)
    return accounts.exchange(link, token_urlsafe(34))


def existing(db):
    identity = PgIdentity(db)
    owner = verify(db, identity.guest("north", token_urlsafe(34)))
    session = token_urlsafe(34)
    guest = identity.guest("north", session)
    return owner, guest, session


def submit(db, guest, key):
    scope = Scope(org=guest.org, actor=guest.actor, project=guest.projects[0].id)
    query = SearchQuery.model_validate(
        {
            "catalogRevision": guest.catalog_revision,
            "furnitureRevision": "home-7",
            "route": {"from": "entrance", "to": "balcony", "widthMm": 800},
        }
    )
    return scope, query, PgSearchRepository(db).enqueue(scope, query, key)


@pytest.mark.parametrize("welcome", [False, True])
def test_existing_profile_does_not_accumulate_unmodified_starters(live, welcome):
    _, db, settings = live
    owner, guest, session = existing(db)
    if welcome:
        submit(db, guest, "welcome-" + token_urlsafe(16))
        assert Worker(db, settings).once(("search",))
    attached = verify(db, guest)
    assert attached.actor == owner.actor and attached.projects == owner.projects
    assert not PgIdentity(db).resolve(session)
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT owner_id,expires_at FROM projects WHERE org=%s AND id=%s",
            (guest.org, guest.projects[0].id),
        ).fetchone()
        assert row["owner_id"] == guest.actor and row["expires_at"]


def test_open_search_reclaimed_by_verified_owner_without_new_operation(live):
    _, db, settings = live
    owner, guest, session = existing(db)
    scope, query, identifier = submit(db, guest, "manual")
    queue = PgQueue(db)
    old = queue.claim(("search",))
    assert old.scope == scope
    account = verify(db, guest)
    assert {p.id for p in account.projects} == {owner.projects[0].id, scope.project}
    assert all(p.expires_at is None for p in account.projects)
    assert not PgIdentity(db).resolve(session)
    new = scope.model_copy(update={"actor": account.actor})
    repository = PgSearchRepository(db)
    assert repository.enqueue(new, query, "manual") == identifier
    with pytest.raises(Conflict):
        queue.complete(old)
    assert Worker(db, settings).once(("search",))
    progress = repository.progress(new, identifier)
    assert progress.state == "complete" and progress.results[0].status == "verified"
    with db.transaction() as conn:
        refreshed = recalculate(
            conn, new.org, new.project, identifier, new_revision := "revision-2"
        )
        assert refreshed
        result = conn.execute(
            "SELECT actor,query FROM searches WHERE id=%s", (refreshed,)
        ).fetchone()
        assert (
            result["actor"] == account.actor and result["query"]["catalogRevision"] == new_revision
        )
        assert (
            conn.execute(
                "SELECT actor FROM audit WHERE subject=%s AND action='search.start'", (identifier,)
            ).fetchone()["actor"]
            == guest.actor
        )


def test_first_project_in_another_tenant_and_explicit_empty_project_survive(live):
    _, db, _ = live
    owner, guest, _ = existing(db)
    project = PgCollaboration(db).create("north", guest.actor, "Мой проект", True)
    attached = verify(db, guest)
    assert {p.id for p in attached.projects} == {owner.projects[0].id, project}
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO organizations(id,name,catalog_revision) VALUES('west','Запад','west-1')"
        )
    second = PgIdentity(db).guest("west", token_urlsafe(34))
    west = verify(db, second)
    assert west.actor == owner.actor and len(west.projects) == 1
    assert west.projects[0].id == second.projects[0].id


def test_local_draft_keeps_guest_project_but_does_not_upload_contents(mailbox, live):
    client, db, _ = live
    owner = verify(db, PgIdentity(db).guest("north", token_urlsafe(34)))
    guest = client.post("/api/v1/session").raise_for_status().json()
    response = client.post("/api/v1/auth/email", json={"email": EMAIL, "keepDraft": True})
    assert response.status_code == 202
    link = re.search(r"#login=([\w-]+)", mailbox.messages[-1])[1]
    result = client.post("/api/v1/auth/verify", json={"token": link}).raise_for_status().json()
    assert {p["id"] for p in result["projects"]} == {
        owner.projects[0].id,
        guest["projects"][0]["id"],
    }
    assert result["actor"] == owner.actor

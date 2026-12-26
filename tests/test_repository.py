from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from spacefit.domain.search import Scope
from spacefit.example import home, room_plan
from spacefit.repository.plans import PgPlanRepository
from spacefit.service.errors import Conflict, Forbidden, Missing

pytestmark = pytest.mark.integration


def test_parallel_edits_keep_history(db, scope):
    repo = PgPlanRepository(db)
    repo.append(scope, room_plan(), None)
    sync = Barrier(2)

    def edit(name):
        sync.wait(timeout=3)
        try:
            repo.append(scope, room_plan(revision=name), "p17-4")
            return "created", name
        except Conflict as err:
            return "conflict", err.current

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(edit, ["p17-a", "p17-b"]))
    assert sorted(state for state, _ in results) == ["conflict", "created"]
    assert results[0][1] == results[1][1]
    assert repo.get_revision(scope, results[0][1]).id == results[0][1]
    assert repo.get_revision(scope, "p17-4") == room_plan()
    with db.transaction() as conn:
        assert conn.execute("SELECT count(*) n FROM audit").fetchone()["n"] == 2


def test_tenant_and_viewer(db, scope):
    repo = PgPlanRepository(db)
    repo.append(scope, room_plan(), None)
    other = Scope(org="other", project="same", actor="bob")
    viewer = Scope(org="north", project="same", actor="viewer")
    with pytest.raises(Missing):
        repo.get_revision(other, "p17-4")
    with pytest.raises(Missing):
        repo.get_revision(Scope(org="north", project="same", actor="bob"), "p17-4")
    with pytest.raises(Forbidden):
        repo.append(viewer, room_plan(revision="p17-b"), "p17-4")
    assert repo.get_revision(viewer, "p17-4") == room_plan()
    repo.append(other, room_plan(5000), None)
    assert repo.get_revision(scope, "p17-4") != repo.get_revision(other, "p17-4")


def test_furniture_write_is_idempotent_and_immutable(db, scope):
    repo = PgPlanRepository(db)
    repo.save_furniture(scope, home())
    repo.save_furniture(scope, home())
    with pytest.raises(Conflict):
        repo.save_furniture(scope, home(True))
    with pytest.raises(Missing):
        repo.save_furniture(scope, home().model_copy(update={"id": "new", "parent_id": "missing"}))
    with db.transaction() as conn:
        assert conn.execute("SELECT count(*) n FROM furniture").fetchone()["n"] == 1

import pytest

from spacefit.domain.search import Scope
from spacefit.repository.db import access
from spacefit.repository.jobs import PgQueue, enqueue
from spacefit.repository.projects import PgProjects
from spacefit.service.errors import Conflict, Forbidden, Missing

pytestmark = pytest.mark.integration


def test_reclaim_expired_lease(db, scope):
    queue = PgQueue(db)
    with db.transaction() as conn:
        key = enqueue(conn, scope, "extract", {"page": 1})
    original = queue.claim(("extract",), 0)
    restored = queue.claim(("extract",))
    assert original is not None and restored is not None
    assert original.id == restored.id == key
    assert restored.attempt == 2 and original.lease != restored.lease
    assert queue.claim(("extract",)) is None
    with pytest.raises(Conflict):
        queue.complete(original)
    queue.extend(restored)
    queue.complete(restored, {"read": True})
    assert queue.claim(("extract",)) is None


def test_expiry_revokes_access_and_queues_purge(db, scope):
    project = PgProjects(db)
    with pytest.raises(Forbidden):
        project.delete(Scope(org=scope.org, project=scope.project, actor="viewer"))
    with db.transaction() as conn:
        conn.execute("UPDATE projects SET expires_at=now() WHERE org='north' AND id='same'")
        enqueue(conn, scope, "extract", {})
    assert project.expire() == 1
    assert project.expire() == 0
    queue = PgQueue(db)
    assert queue.claim(("extract",)) is None
    purge = queue.claim(("purge",))
    assert purge is not None and purge.scope == scope
    with db.transaction() as conn, pytest.raises(Missing):
        access(conn, scope)
    queue.fail(purge, "S3Unavailable", False)
    with db.transaction() as conn:
        assert (
            conn.execute("SELECT payload FROM events WHERE type='job.failed'").fetchone()[
                "payload"
            ]["job"]
            == purge.id
        )


def test_late_files_cannot_survive_deletion_or_overwrite_winner(db, scope):
    from spacefit.repository.vision import PgVision

    queue = PgQueue(db)
    with db.transaction() as conn:
        enqueue(conn, scope, "export", {"layoutId": "work"})
        enqueue(conn, scope, "extract", {})
    stale = queue.claim(("export",), 0)
    active = queue.claim(("export",))
    assert stale is not None and active is not None
    output = []
    with pytest.raises(Conflict):
        queue.complete(stale, {"bytes": 1}, publish=lambda: output.append("stale"))

    def interrupted():
        raise OSError("no space")

    with pytest.raises(OSError):
        queue.complete(active, {"bytes": 5}, publish=interrupted)
    queue.complete(active, {"bytes": 5}, publish=lambda: output.append("current"))
    with db.transaction() as conn:
        enqueue(conn, scope, "export", {"layoutId": "later"})
    pdf = queue.claim(("export",))
    scan = queue.claim(("extract",))
    assert pdf is not None and scan is not None
    PgProjects(db).delete(scope)
    with pytest.raises(Missing):
        queue.complete(pdf, {"bytes": 6}, publish=lambda: output.append("deleted"))
    with pytest.raises(Missing):
        PgVision(db).finish(scan, "d" * 64, 18, {}, lambda: output.append("orphan"))
    assert output == ["current"]
